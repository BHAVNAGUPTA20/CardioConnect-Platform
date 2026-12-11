"""Authentication: login, activation, refresh rotation, logout, secret change, staff admin."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from .. import serialize as ser
from ..audit import write_audit
from ..config import get_settings
from ..db import get_db
from ..deps import STAFF_ROLES, Actor, current_actor, on_care_team, require_roles
from ..models import ActivationCode, CaregiverLink, Patient, RefreshToken, User
from ..security import (
    decrypt_small,
    encrypt_small,
    hash_password,
    issue_access_token,
    new_activation_code,
    new_token,
    new_totp_secret,
    normalise_code,
    pin_problems,
    staff_password_problems,
    token_digest,
    totp_uri,
    verify_password,
    verify_totp,
)

router = APIRouter(prefix="/auth", tags=["auth"])
staff_router = APIRouter(prefix="/staff", tags=["staff"])


class LoginIn(BaseModel):
    role: str = Field(pattern="^(patient|caregiver|clinician|admin)$")
    identifier: str = Field(min_length=3, max_length=64)
    secret: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, max_length=8)


class ActivateIn(BaseModel):
    role: str = Field(pattern="^(patient|caregiver|clinician|admin)$")
    identifier: str = Field(min_length=3, max_length=64)
    activation_code: str = Field(min_length=6, max_length=20)
    new_secret: str = Field(min_length=6, max_length=128)
    totp_code: str | None = Field(default=None, max_length=8)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class ChangeSecretIn(BaseModel):
    old_secret: str = Field(min_length=1, max_length=128)
    new_secret: str = Field(min_length=6, max_length=128)


def now() -> datetime:
    return datetime.now(UTC)


def secret_problems(role: str, secret: str) -> list[str]:
    return staff_password_problems(secret) if role in STAFF_ROLES else pin_problems(secret)


async def find_user(db: AsyncSession, role: str, identifier: str) -> User | None:
    ident = identifier.strip()
    if role in ("patient",) and re.fullmatch(r"[6-9]\d{9}", ident):
        rows = (
            (
                await db.execute(
                    select(User)
                    .join(Patient, Patient.id == User.patient_id)
                    .where(User.role == "patient", Patient.mobile == ident, Patient.erased_at.is_(None))
                )
            )
            .scalars()
            .all()
        )
        if len(rows) > 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "code": "ambiguous_mobile",
                    "message": "Several patients share this mobile; use your CardioConnect ID.",
                },
            )
        return rows[0] if rows else None
    if role == "caregiver" and re.fullmatch(r"[6-9]\d{9}", ident):
        rows = (await db.execute(select(User).where(User.role == "caregiver", User.phone == ident))).scalars().all()
        if len(rows) > 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail={"code": "ambiguous_mobile", "message": "Use your caregiver ID."}
            )
        return rows[0] if rows else None
    lid = ident.upper() if ident.upper().startswith(("CC-", "CG-")) else ident
    u = await db.scalar(select(User).where(User.login_id == lid))
    return u if u is not None and u.role == role else None


async def issue_session(
    db: AsyncSession, user: User, family: str | None = None, expires_at: datetime | None = None
) -> dict:
    s = get_settings()
    fam = family or secrets.token_hex(16)
    if expires_at is None:
        expires_at = now() + (
            timedelta(hours=s.staff_refresh_hours)
            if user.role in STAFF_ROLES
            else timedelta(days=s.patient_refresh_days)
        )
    raw = new_token()
    db.add(RefreshToken(user_id=user.id, token_hash=token_digest(raw), family_id=fam, expires_at=expires_at))
    await db.flush()
    access, ttl = issue_access_token(user.id, user.role, fam)
    return {
        "access_token": access,
        "token_type": "bearer",  # nosec B105 - token type label, not a secret
        "expires_in": ttl,
        "refresh_token": raw,
        "refresh_expires_at": expires_at.isoformat(),
        "user": ser.user(user),
    }


async def session_context(db: AsyncSession, user: User) -> dict:
    ctx: dict = {"patient_ids": []}
    if user.role == "patient" and user.patient_id:
        ctx["patient_ids"] = [user.patient_id]
    elif user.role == "caregiver":
        ctx["patient_ids"] = list(
            (
                await db.execute(
                    select(CaregiverLink.patient_id).where(
                        CaregiverLink.caregiver_user_id == user.id,
                        CaregiverLink.revoked_at.is_(None),
                        CaregiverLink.authorised_by_patient.is_(True),
                    )
                )
            ).scalars()
        )
    return ctx


@router.post("/login")
async def login(body: LoginIn, db: AsyncSession = Depends(get_db)):
    s = get_settings()
    user = await find_user(db, body.role, body.identifier)
    if user is None:
        await run_in_threadpool(verify_password, None, body.secret)  # equalise timing
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unknown_or_wrong"})
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "inactive"})
    if not user.is_activated:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "not_activated"})
    if user.locked_until and user.locked_until > now():
        raise HTTPException(
            status.HTTP_423_LOCKED, detail={"code": "locked", "locked_until": user.locked_until.isoformat()}
        )
    # Release the pooled DB connection during the deliberately slow Argon2 check.
    await db.commit()
    ok = await run_in_threadpool(verify_password, user.password_hash, body.secret)
    totp_ok = True
    if ok and user.role in STAFF_ROLES and s.require_staff_totp:
        totp_ok = bool(user.totp_secret_enc) and verify_totp(decrypt_small(user.totp_secret_enc), body.totp_code or "")
    if not (ok and totp_ok):
        user.failed_attempts += 1
        locked = user.failed_attempts >= s.max_failed_logins
        if locked:
            user.locked_until = now() + timedelta(minutes=s.lockout_minutes)
            user.failed_attempts = 0
        await write_audit(
            db,
            actor_user_id=user.id,
            actor_role=user.role,
            action="account_locked" if locked else ("totp_failed" if ok else "login_failed"),
            entity="user",
            entity_id=user.id,
        )
        await db.commit()
        if locked:
            raise HTTPException(
                status.HTTP_423_LOCKED, detail={"code": "locked", "locked_until": user.locked_until.isoformat()}
            )
        code = "totp_required" if ok else "unknown_or_wrong"
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail={"code": code, "remaining": s.max_failed_logins - user.failed_attempts}
        )
    if user.role == "caregiver" and not (await session_context(db, user))["patient_ids"]:
        await write_audit(
            db,
            actor_user_id=user.id,
            actor_role="caregiver",
            action="login_denied",
            entity="user",
            entity_id=user.id,
            details="no authorised patient link",
        )
        await db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "caregiver_not_authorised"})
    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now()
    out = await issue_session(db, user)
    out["context"] = await session_context(db, user)
    await write_audit(db, actor_user_id=user.id, actor_role=user.role, action="login", entity="user", entity_id=user.id)
    await db.commit()
    return out


@router.post("/activate")
async def activate(body: ActivateIn, db: AsyncSession = Depends(get_db)):
    """One-time activation. Staff: call once without totp_code to receive a TOTP secret,
    then again with a valid totp_code to complete activation."""
    s = get_settings()
    user = await find_user(db, body.role, body.identifier)
    if user is None or user.is_activated or not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"code": "invalid_activation"})
    codes = (
        (
            await db.execute(
                select(ActivationCode).where(
                    ActivationCode.user_id == user.id,
                    ActivationCode.used_at.is_(None),
                    ActivationCode.expires_at > now(),
                )
            )
        )
        .scalars()
        .all()
    )
    await db.commit()  # release the DB connection during Argon2 verification
    supplied = normalise_code(body.activation_code)
    match = None
    for c in codes:
        if await run_in_threadpool(verify_password, c.code_hash, supplied):
            match = c
            break
    if match is None:
        user.failed_attempts += 1
        if user.failed_attempts >= s.max_failed_logins:
            # Burn outstanding codes after repeated guessing; clinic must re-issue.
            for c in codes:
                c.used_at = now()
            user.failed_attempts = 0
        await write_audit(
            db,
            actor_user_id=user.id,
            actor_role=user.role,
            action="activation_failed",
            entity="user",
            entity_id=user.id,
        )
        await db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"code": "invalid_activation"})
    problems = secret_problems(user.role, body.new_secret)
    if problems:
        raise HTTPException(422, detail={"code": "weak_secret", "problems": problems})
    if user.role in STAFF_ROLES and s.require_staff_totp:
        if not body.totp_code:
            secret = new_totp_secret()
            user.totp_secret_enc = encrypt_small(secret)
            await db.commit()
            return {"totp_required": True, "totp_secret": secret, "otpauth_uri": totp_uri(secret, user.login_id)}
        if not user.totp_secret_enc or not verify_totp(decrypt_small(user.totp_secret_enc), body.totp_code):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"code": "totp_invalid"})
        user.totp_enabled = True
    user.password_hash = await run_in_threadpool(hash_password, body.new_secret)
    user.is_activated = True
    user.failed_attempts = 0
    match.used_at = now()
    out = await issue_session(db, user)
    out["context"] = await session_context(db, user)
    await write_audit(
        db,
        actor_user_id=user.id,
        actor_role=user.role,
        action="account_activated",
        entity="user",
        entity_id=user.id,
        patient_id=user.patient_id,
    )
    await db.commit()
    return out


@router.post("/refresh")
async def refresh(body: RefreshIn, db: AsyncSession = Depends(get_db)):
    s = get_settings()
    tok = await db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_digest(body.refresh_token)).with_for_update()
    )
    if tok is None or tok.revoked_at is not None or tok.expires_at <= now():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "invalid_refresh"})
    user = await db.get(User, tok.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "invalid_refresh"})
    if tok.rotated_at is not None:
        # A rotated token was presented again: likely theft. Kill the whole family.
        await db.execute(update(RefreshToken).where(RefreshToken.family_id == tok.family_id).values(revoked_at=now()))
        await write_audit(
            db,
            actor_user_id=user.id,
            actor_role=user.role,
            action="refresh_reuse_detected",
            entity="session",
            details=f"family={tok.family_id[:8]}",
        )
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "session_revoked"})
    if user.role in STAFF_ROLES and now() - tok.last_used_at > timedelta(minutes=s.staff_idle_minutes):
        await db.execute(update(RefreshToken).where(RefreshToken.family_id == tok.family_id).values(revoked_at=now()))
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "idle_timeout"})
    tok.rotated_at = now()
    tok.last_used_at = now()
    expires = tok.expires_at if user.role in STAFF_ROLES else None  # staff: absolute; patients: sliding
    out = await issue_session(db, user, family=tok.family_id, expires_at=expires)
    out["context"] = await session_context(db, user)
    await db.commit()
    return out


@router.post("/logout", status_code=204)
async def logout(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    await db.execute(update(RefreshToken).where(RefreshToken.family_id == actor.family).values(revoked_at=now()))
    await write_audit(
        db, actor_user_id=actor.id, actor_role=actor.role, action="logout", entity="user", entity_id=actor.id
    )
    await db.commit()


@router.get("/me")
async def me(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    return {"user": ser.user(actor.user), "context": await session_context(db, actor.user)}


@router.post("/change-secret", status_code=204)
async def change_secret(
    body: ChangeSecretIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    if not await run_in_threadpool(verify_password, actor.user.password_hash, body.old_secret):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"code": "wrong_secret"})
    problems = secret_problems(actor.role, body.new_secret)
    if problems:
        raise HTTPException(422, detail={"code": "weak_secret", "problems": problems})
    actor.user.password_hash = await run_in_threadpool(hash_password, body.new_secret)
    # Sign out every other session.
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == actor.id, RefreshToken.family_id != actor.family)
        .values(revoked_at=now())
    )
    await write_audit(
        db, actor_user_id=actor.id, actor_role=actor.role, action="secret_changed", entity="user", entity_id=actor.id
    )
    await db.commit()


# ---------------------------------------------------------------------------
# Activation codes (issued by clinic) and staff accounts (admin)
# ---------------------------------------------------------------------------


async def issue_activation_code(db: AsyncSession, user: User, issued_by: int) -> str:
    s = get_settings()
    code = new_activation_code()
    # Invalidate previous outstanding codes.
    await db.execute(
        update(ActivationCode)
        .where(ActivationCode.user_id == user.id, ActivationCode.used_at.is_(None))
        .values(used_at=now())
    )
    db.add(
        ActivationCode(
            user_id=user.id,
            code_hash=await run_in_threadpool(hash_password, normalise_code(code)),
            expires_at=now() + timedelta(hours=s.activation_code_hours),
            created_by=issued_by,
        )
    )
    await db.flush()
    return code


class StaffIn(BaseModel):
    login_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.\-]+$")
    display_name: str = Field(min_length=2, max_length=200)
    role: str = Field(pattern="^(clinician|admin)$")
    phone: str | None = Field(default=None, pattern=r"^[6-9]\d{9}$")


@staff_router.post("", status_code=201)
async def create_staff(
    body: StaffIn, actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)
):
    if await db.scalar(select(User).where(User.login_id == body.login_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "login_id already exists")
    u = User(
        role=body.role, login_id=body.login_id, display_name=body.display_name, phone=body.phone, is_activated=False
    )
    db.add(u)
    await db.flush()
    code = await issue_activation_code(db, u, actor.id)
    await write_audit(
        db,
        actor_user_id=actor.id,
        actor_role=actor.role,
        action="create_staff",
        entity="user",
        entity_id=u.id,
        details=f"role={body.role}",
    )
    await db.commit()
    return {"user": ser.user(u), "activation_code": code}


@staff_router.get("")
async def list_staff(actor: Actor = Depends(require_roles("admin", "clinician")), db: AsyncSession = Depends(get_db)):
    rows = (
        (await db.execute(select(User).where(User.role.in_(["clinician", "admin"])).order_by(User.display_name)))
        .scalars()
        .all()
    )
    return [
        {"id": u.id, "display_name": u.display_name, "role": u.role, "login_id": u.login_id, "is_active": u.is_active}
        for u in rows
    ]


@staff_router.post("/users/{user_id}/reset", status_code=201)
async def reset_user(
    user_id: int, actor: Actor = Depends(require_roles("admin", "clinician")), db: AsyncSession = Depends(get_db)
):
    """Issue a new activation code (forgotten PIN / lost phone). Clinicians may reset
    patients and caregivers of patients on their care team; admins may reset staff."""
    u = await db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    if actor.role == "admin":
        allowed = u.role in STAFF_ROLES
    else:
        pid = u.patient_id
        if u.role == "caregiver":
            pid = await db.scalar(select(CaregiverLink.patient_id).where(CaregiverLink.caregiver_user_id == u.id))
        allowed = u.role in ("patient", "caregiver") and pid is not None and await on_care_team(db, actor.id, pid)
    if not allowed:
        raise HTTPException(404, "User not found")
    u.is_activated = False
    u.password_hash = None
    u.totp_enabled = False
    u.totp_secret_enc = None
    u.locked_until = None
    await db.execute(update(RefreshToken).where(RefreshToken.user_id == u.id).values(revoked_at=now()))
    code = await issue_activation_code(db, u, actor.id)
    await write_audit(
        db,
        actor_user_id=actor.id,
        actor_role=actor.role,
        action="reset_credentials",
        entity="user",
        entity_id=u.id,
        patient_id=u.patient_id,
    )
    await db.commit()
    return {"user_id": u.id, "login_id": u.login_id, "activation_code": code}
