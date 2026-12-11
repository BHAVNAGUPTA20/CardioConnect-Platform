"""Small shared helpers for routers."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import write_audit
from .deps import Actor
from .models import Alert


def utcnow() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    # Clinical "today" for the Indian deployment.
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


async def audit(
    db: AsyncSession,
    actor: Actor,
    action: str,
    entity: str,
    *,
    entity_id: int | None = None,
    patient_id: int | None = None,
    details: str = "",
) -> None:
    await write_audit(
        db,
        actor_user_id=actor.id,
        actor_role=actor.role,
        action=action,
        entity=entity,
        entity_id=entity_id,
        patient_id=patient_id,
        details=details,
    )


async def audit_read(db: AsyncSession, actor: Actor, patient_id: int, entity: str) -> None:
    """Record access to clinical records (who looked at what, when)."""
    await audit(db, actor, "read", entity, patient_id=patient_id)


async def count(db: AsyncSession, stmt) -> int:
    return int(await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)


async def create_alert(
    db: AsyncSession, actor: Actor, *, patient_id: int, source_type: str, source_id: int, severity: str, summary: str
) -> Alert:
    a = Alert(
        patient_id=patient_id, source_type=source_type, source_id=source_id, severity=severity, summary=summary[:300]
    )
    db.add(a)
    await db.flush()
    await audit(
        db,
        actor,
        "alert_created",
        "alert",
        entity_id=a.id,
        patient_id=patient_id,
        details=f"{source_type}:{source_id} {severity}",
    )
    return a
