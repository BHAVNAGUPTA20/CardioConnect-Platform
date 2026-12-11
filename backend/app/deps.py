"""Request dependencies: authentication, patient-level authorisation, idempotency."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import db as dbmod
from .audit import write_audit
from .db import get_db
from .models import CaregiverLink, CareTeam, Consent, IdempotencyKey, Patient, RefreshToken, User
from .security import decode_access_token

bearer = HTTPBearer(auto_error=False)

STAFF_ROLES = {"clinician", "admin"}


@dataclass
class Actor:
    user: User
    family: str
    caregiver_patient_ids: list[int] = field(default_factory=list)

    @property
    def id(self) -> int:
        return self.user.id

    @property
    def role(self) -> str:
        return self.user.role

    @property
    def name(self) -> str:
        return self.user.display_name


def _unauth(msg: str = "Not authenticated") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, msg, headers={"WWW-Authenticate": "Bearer"})


async def current_actor(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> Actor:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauth()
    try:
        claims = decode_access_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        raise _unauth("Token expired") from None
    except jwt.PyJWTError:
        raise _unauth("Invalid token") from None
    user = await db.get(User, claims.user_id)
    if user is None or not user.is_active or user.role != claims.role:
        raise _unauth()
    # The session family must still be live (logout / theft detection revoke it).
    live = await db.scalar(
        select(
            exists().where(
                and_(
                    RefreshToken.family_id == claims.family,
                    RefreshToken.revoked_at.is_(None),
                    RefreshToken.expires_at > datetime.now(UTC),
                )
            )
        )
    )
    if not live:
        raise _unauth("Session ended")
    actor = Actor(user=user, family=claims.family)
    if user.role == "caregiver":
        actor.caregiver_patient_ids = list(
            (
                await db.execute(
                    select(CaregiverLink.patient_id).where(
                        CaregiverLink.caregiver_user_id == user.id, CaregiverLink.revoked_at.is_(None)
                    )
                )
            ).scalars()
        )
    request.state.actor_role = user.role
    return actor


def require_roles(*roles: str):
    async def dep(actor: Actor = Depends(current_actor)) -> Actor:
        if actor.role not in roles:
            await audit_denial(actor, None, f"role {actor.role} not permitted")
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted for your role")
        return actor

    return dep


async def audit_denial(actor: Actor, patient_id: int | None, reason: str) -> None:
    """Denials are written in their own transaction so a rollback cannot erase them."""
    async with dbmod.sessionmaker()() as s:
        await write_audit(
            s,
            actor_user_id=actor.id,
            actor_role=actor.role,
            action="access_denied",
            entity="patient" if patient_id else "endpoint",
            entity_id=patient_id,
            patient_id=patient_id,
            details=reason[:200],
        )
        await s.commit()


async def latest_consent(db: AsyncSession, patient_id: int, purpose: str) -> bool:
    row = await db.scalar(
        select(Consent.granted)
        .where(Consent.patient_id == patient_id, Consent.purpose == purpose)
        .order_by(Consent.id.desc())
        .limit(1)
    )
    return bool(row)


async def caregiver_may_access(db: AsyncSession, caregiver_id: int, patient_id: int) -> bool:
    link = await db.scalar(
        select(CaregiverLink).where(
            CaregiverLink.caregiver_user_id == caregiver_id,
            CaregiverLink.patient_id == patient_id,
            CaregiverLink.revoked_at.is_(None),
        )
    )
    if link is None or not link.authorised_by_patient:
        return False
    return await latest_consent(db, patient_id, "caregiverAccess")


async def on_care_team(db: AsyncSession, user_id: int, patient_id: int) -> bool:
    return bool(
        await db.scalar(
            select(
                exists().where(
                    CareTeam.user_id == user_id, CareTeam.patient_id == patient_id, CareTeam.active.is_(True)
                )
            )
        )
    )


async def authorize_patient(
    db: AsyncSession, actor: Actor, patient_id: int, *, write: bool = False, staff_only: bool = False
) -> Patient:
    """Single enforcement point for patient-level access.

    Unauthorised access returns 404 (not 403) so patient existence is not revealed.
    """
    patient = await db.get(Patient, patient_id)
    allowed = False
    reason = ""
    if patient is None or patient.erased_at is not None:
        reason = "no such patient"
    elif actor.role == "clinician":
        allowed = await on_care_team(db, actor.id, patient_id)
        reason = "clinician not on care team"
    elif staff_only:
        reason = "staff-only resource"
    elif actor.role == "patient":
        allowed = actor.user.patient_id == patient_id
        reason = "patient may only access own record"
    elif actor.role == "caregiver":
        allowed = await caregiver_may_access(db, actor.id, patient_id)
        reason = "caregiver not authorised"
    else:  # admin: no clinical access unless on the care team
        allowed = await on_care_team(db, actor.id, patient_id)
        reason = "admin has no clinical access"
    if not allowed:
        await audit_denial(actor, patient_id if patient else None, reason)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    if write and actor.role in ("patient", "caregiver"):
        if not await latest_consent(db, patient_id, "coreCare"):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail={"code": "consent_required", "message": "Core-care consent is not active"},
            )
    return patient


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

_KEY_RE = re.compile(r"^[A-Za-z0-9_\-:.]{8,80}$")


def idempotency_key(idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> str | None:
    if idempotency_key is None:
        return None
    if not _KEY_RE.match(idempotency_key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Idempotency-Key")
    return idempotency_key


async def idem_lookup(db: AsyncSession, actor: Actor, key: str | None, endpoint: str) -> dict | None:
    if key is None:
        return None
    row = await db.get(IdempotencyKey, (actor.id, key))
    if row is None:
        return None
    if row.endpoint != endpoint:
        raise HTTPException(status.HTTP_409_CONFLICT, "Idempotency-Key reused for a different request")
    return row.response


async def idem_store(
    db: AsyncSession, actor: Actor, key: str | None, endpoint: str, response: dict, status_code: int = 201
) -> None:
    if key is None:
        return
    db.add(IdempotencyKey(user_id=actor.id, key=key, endpoint=endpoint, status_code=status_code, response=response))
    await db.flush()


def page_params(limit: int = 50, offset: int = 0) -> tuple[int, int]:
    if limit < 1 or limit > 200 or offset < 0:
        raise HTTPException(422, "limit must be 1-200 and offset >= 0")
    return limit, offset
