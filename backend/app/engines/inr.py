"""Deterministic INR rules. Exact port of lib/domain/inr_engine.dart.

Parity with the Dart engine is enforced by shared/test_vectors/inr_cases.json,
which both test suites execute.

Safety contract: never prescribes or adjusts doses; never invents a target; critical
thresholds come only from the clinician-approved plan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

RULESET = "INR-RULES-1.0.0"
ENTRY_MIN, ENTRY_MAX = 0.5, 20.0  # data-entry plausibility only
CONFIRM_BELOW, CONFIRM_ABOVE = 0.8, 8.0  # ask the user to re-confirm the typed value

_DEVA = "०१२३४५६७८९"


@dataclass
class PlanView:
    target: float
    lower: float
    upper: float
    critical_low: float | None
    critical_high: float | None
    approved_by: str
    approval_date: date | None
    guideline_ref: str
    protocol_version: str
    repeat_instructions: str
    anticoagulant: str
    is_active: bool = True
    plan_id: int | None = None

    def problems(self) -> list[str]:
        p = []
        if not self.anticoagulant.strip():
            p.append("Anticoagulant drug is required.")
        if self.lower <= 0 or self.upper <= 0 or self.target <= 0:
            p.append("INR values must be positive.")
        if self.lower >= self.upper:
            p.append("Lower limit must be below upper limit.")
        if self.target < self.lower or self.target > self.upper:
            p.append("Target INR must lie within the therapeutic range.")
        if self.critical_low is not None and self.critical_low >= self.lower:
            p.append("Critical low threshold must be below the lower limit.")
        if self.critical_high is not None and self.critical_high <= self.upper:
            p.append("Critical high threshold must be above the upper limit.")
        if not self.approved_by.strip():
            p.append("Approving clinician is required.")
        if self.approval_date is None:
            p.append("Approval date is required.")
        if not self.guideline_ref.strip():
            p.append("Guideline reference is required.")
        if not self.protocol_version.strip():
            p.append("Protocol version is required.")
        if not self.repeat_instructions.strip():
            p.append("Repeat-testing instructions are required.")
        return p

    @property
    def usable(self) -> bool:
        return self.is_active and not self.problems()


@dataclass
class Evaluation:
    classification: str
    alert: str  # ok | contactToday | urgent | info
    message_keys: list[str] = field(default_factory=list)
    plan_id: int | None = None
    lower: float | None = None
    upper: float | None = None


def normalise(raw: str) -> str:
    out = []
    for ch in raw.strip():
        i = _DEVA.find(ch)
        if i >= 0:
            out.append(str(i))
        elif ch in (",", "٫"):
            out.append(".")
        else:
            out.append(ch)
    return "".join(out)


_NUM = re.compile(r"^\+?(\d+(\.\d*)?|\.\d+)$")


def parse_value(raw: str) -> float | None:
    """Plain decimal numbers only (no exponents, underscores, NaN or infinity)."""
    s = normalise(raw)
    if not _NUM.match(s):
        return None
    return float(s)


def check_entry(raw: str, sample: date, today: date, existing: list[tuple[date, float]]):
    """Returns (value, error, needs_confirmation)."""
    v = parse_value(raw)
    if v is None:
        return None, "notANumber", False
    if v < ENTRY_MIN or v > ENTRY_MAX:
        return v, "outOfEntryRange", False
    if sample > today:
        return v, "futureDate", False
    if sample < date(2000, 1, 1):
        return v, "dateTooEarly", False
    if any(d == sample and abs(val - v) < 0.05 for d, val in existing):
        return v, "duplicate", False
    return v, None, (v < CONFIRM_BELOW or v > CONFIRM_ABOVE)


def evaluate(value: float, plan: PlanView | None) -> Evaluation:
    if plan is None or not plan.usable:
        return Evaluation(
            "noApprovedPlan", "info", ["inr.msg.noPlan", "inr.msg.noDoseChange", "inr.msg.emergencySigns"]
        )
    if plan.critical_high is not None and value >= plan.critical_high:
        c = "criticalHigh"
    elif plan.critical_low is not None and value <= plan.critical_low:
        c = "criticalLow"
    elif value < plan.lower:
        c = "belowRange"
    elif value > plan.upper:
        c = "aboveRange"
    else:
        c = "withinRange"
    table = {
        "withinRange": ("ok", ["inr.msg.within", "inr.msg.continueAsPrescribed"]),
        "belowRange": ("contactToday", ["inr.msg.below", "inr.msg.contactToday", "inr.msg.noDoubleDose"]),
        "aboveRange": (
            "contactToday",
            ["inr.msg.above", "inr.msg.contactToday", "inr.msg.noDoseChange", "inr.msg.emergencySigns"],
        ),
        "criticalHigh": (
            "urgent",
            ["inr.msg.criticalHigh", "inr.msg.contactNow", "inr.msg.askAboutTodaysDose", "inr.msg.emergencySigns"],
        ),
        "criticalLow": (
            "urgent",
            ["inr.msg.criticalLow", "inr.msg.contactNow", "inr.msg.noDoubleDose", "inr.msg.strokeSigns"],
        ),
    }
    alert, keys = table[c]
    return Evaluation(c, alert, list(keys), plan.plan_id, plan.lower, plan.upper)


def initial_review_status(role: str) -> str:
    return "verified" if role == "clinician" else "pending"
