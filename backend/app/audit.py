"""Hash-chained audit log, one chain per stream.

Streams: ``patient:<id>`` for everything about a patient, ``user:<id>`` for
authentication events, ``system`` otherwise. A transaction-scoped advisory lock
on the stream keeps each chain linear under concurrent writers, without a
global bottleneck.
"""

from __future__ import annotations

import hashlib
from contextvars import ContextVar
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog

GENESIS = "GENESIS"
request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def stream_for(patient_id: int | None, actor_user_id: int | None) -> str:
    if patient_id is not None:
        return f"patient:{patient_id}"
    if actor_user_id is not None:
        return f"user:{actor_user_id}"
    return "system"


def compute_hash(
    prev: str,
    ts: str,
    stream: str,
    seq: int,
    actor: int | None,
    role: str,
    action: str,
    entity: str,
    entity_id: int | None,
    patient_id: int | None,
    details: str,
) -> str:
    raw = "|".join(
        str(x)
        for x in (
            prev,
            ts,
            stream,
            seq,
            actor if actor is not None else "",
            role,
            action,
            entity,
            entity_id if entity_id is not None else "",
            patient_id if patient_id is not None else "",
            details,
        )
    )
    return hashlib.sha256(raw.encode()).hexdigest()


async def write_audit(
    db: AsyncSession,
    *,
    actor_user_id: int | None,
    actor_role: str,
    action: str,
    entity: str,
    entity_id: int | None = None,
    patient_id: int | None = None,
    details: str = "",
) -> None:
    """Never put names, phone numbers or free text in `details`; ids and codes only."""
    stream = stream_for(patient_id, actor_user_id)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:s))"), {"s": stream})
    row = (
        await db.execute(
            select(AuditLog.seq, AuditLog.hash).where(AuditLog.stream == stream).order_by(AuditLog.seq.desc()).limit(1)
        )
    ).first()
    seq = 1 if row is None else row.seq + 1
    prev = GENESIS if row is None else row.hash
    ts = datetime.now(UTC)
    ts_s = ts.isoformat()
    h = compute_hash(prev, ts_s, stream, seq, actor_user_id, actor_role, action, entity, entity_id, patient_id, details)
    db.add(
        AuditLog(
            stream=stream,
            seq=seq,
            ts=ts,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action=action,
            entity=entity,
            entity_id=entity_id,
            patient_id=patient_id,
            request_id=request_id_var.get(),
            details=details[:2000],
            prev_hash=prev,
            hash=h,
        )
    )
    await db.flush()


async def verify_stream(db: AsyncSession, stream: str) -> int | None:
    """Return the id of the first broken entry in a stream, or None if intact."""
    rows = (await db.execute(select(AuditLog).where(AuditLog.stream == stream).order_by(AuditLog.seq))).scalars()
    prev = GENESIS
    expected_seq = 1
    for e in rows:
        h = compute_hash(
            prev,
            e.ts.astimezone(UTC).isoformat(),
            e.stream,
            e.seq,
            e.actor_user_id,
            e.actor_role,
            e.action,
            e.entity,
            e.entity_id,
            e.patient_id,
            e.details,
        )
        if e.seq != expected_seq or e.prev_hash != prev or e.hash != h:
            return e.id
        prev = e.hash
        expected_seq += 1
    return None


async def verify_all(db: AsyncSession) -> dict[str, int]:
    """Verify every stream. Returns {stream: first_broken_id} for broken streams."""
    streams = (await db.execute(select(AuditLog.stream).distinct())).scalars().all()
    broken = {}
    for s in streams:
        bad = await verify_stream(db, s)
        if bad is not None:
            broken[s] = bad
    return broken
