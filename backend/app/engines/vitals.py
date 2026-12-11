"""Deterministic home-monitoring classification.

There are NO built-in clinical thresholds. A reading is judged only against
the patient's clinician-approved monitoring plan. Without a plan, or for a
parameter the plan does not cover, the reading is stored and queued for
clinician review with no interpretation.

The plausibility ranges below catch typing errors only (e.g. SpO2 of 990).
They are not clinical limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

RULESET = "VITALS-RULES-1.0.0"

# parameter -> (unit, components)
PARAMETERS: dict[str, tuple[str, list[str]]] = {
    "blood_pressure": ("mmHg", ["bp_systolic", "bp_diastolic"]),
    "heart_rate": ("bpm", ["heart_rate"]),
    "spo2": ("%", ["spo2"]),
    "temperature": ("°C", ["temperature"]),
    "weight": ("kg", ["weight", "weight_gain"]),
    "respiratory_rate": ("/min", ["respiratory_rate"]),
    "blood_glucose": ("mg/dL", ["blood_glucose"]),
}

THRESHOLD_PARAMETERS = [c for _, comps in PARAMETERS.values() for c in comps]

PLAUSIBLE: dict[str, tuple[float, float]] = {
    "bp_systolic": (50, 260),
    "bp_diastolic": (20, 160),
    "heart_rate": (20, 250),
    "spo2": (50, 100),
    "temperature": (30, 43),
    "weight": (20, 250),
    "respiratory_rate": (4, 60),
    "blood_glucose": (20, 600),
}

SOURCES = {"patient_manual", "caregiver_manual", "clinic", "device"}
GLUCOSE_CONTEXTS = {"", "fasting", "before_meal", "after_meal", "random", "bedtime"}


@dataclass
class Threshold:
    parameter: str
    alert_low: float | None = None
    alert_high: float | None = None
    urgent_low: float | None = None
    urgent_high: float | None = None
    window_days: int | None = None

    def problems(self) -> list[str]:
        p = []
        if self.parameter not in THRESHOLD_PARAMETERS:
            p.append(f"Unknown parameter {self.parameter}.")
        if all(v is None for v in (self.alert_low, self.alert_high, self.urgent_low, self.urgent_high)):
            p.append(f"{self.parameter}: at least one limit is required.")
        if self.alert_low is not None and self.alert_high is not None and self.alert_low >= self.alert_high:
            p.append(f"{self.parameter}: alert low must be below alert high.")
        if self.urgent_low is not None and self.alert_low is not None and self.urgent_low > self.alert_low:
            p.append(f"{self.parameter}: urgent low must not be above alert low.")
        if self.urgent_high is not None and self.alert_high is not None and self.urgent_high < self.alert_high:
            p.append(f"{self.parameter}: urgent high must not be below alert high.")
        if self.parameter == "weight_gain":
            if not self.window_days or self.window_days < 1 or self.window_days > 30:
                p.append("weight_gain: window_days (1-30) is required.")
            if self.alert_low is not None or self.urgent_low is not None:
                p.append("weight_gain: only upper limits apply.")
        return p


@dataclass
class VitalEvaluation:
    classification: str  # within | attention | urgent | noPlan | notMonitored
    alert: str  # ok | contactToday | urgent | info
    flags: list[str] = field(default_factory=list)
    message_keys: list[str] = field(default_factory=list)


def to_canonical(parameter: str, value: float, unit: str | None) -> float:
    if parameter == "temperature" and unit in ("F", "°F", "degF"):
        return round((value - 32) * 5 / 9, 2)
    if parameter == "weight" and unit in ("lb", "lbs"):
        return round(value * 0.45359237, 2)
    if parameter == "blood_glucose" and unit in ("mmol/L", "mmol"):
        return round(value * 18.0, 1)
    return value


def entry_problems(
    parameter: str,
    value: float,
    value2: float | None,
    source: str,
    measured_at: datetime,
    now: datetime,
    context: str = "",
) -> list[str]:
    p = []
    if parameter not in PARAMETERS:
        return [f"Unknown parameter {parameter}."]
    if source not in SOURCES:
        p.append("Unknown source.")
    if measured_at > now + timedelta(minutes=5):
        p.append("Measurement time cannot be in the future.")
    if measured_at < now - timedelta(days=60):
        p.append("Measurement is more than 60 days old.")
    if parameter == "blood_pressure":
        if value2 is None:
            p.append("Diastolic pressure is required.")
        else:
            lo, hi = PLAUSIBLE["bp_systolic"]
            if not lo <= value <= hi:
                p.append("Systolic value is not plausible; please check.")
            lo, hi = PLAUSIBLE["bp_diastolic"]
            if not lo <= value2 <= hi:
                p.append("Diastolic value is not plausible; please check.")
            if value2 >= value:
                p.append("Diastolic must be lower than systolic.")
    else:
        lo, hi = PLAUSIBLE[PARAMETERS[parameter][1][0]]
        if not lo <= value <= hi:
            p.append("Value is not plausible; please check.")
    if parameter == "blood_glucose" and context not in GLUCOSE_CONTEXTS:
        p.append("Unknown glucose context.")
    return p


def _check(component: str, v: float, t: Threshold) -> str | None:
    if t.urgent_high is not None and v >= t.urgent_high:
        return f"{component}:urgent_high"
    if t.urgent_low is not None and v <= t.urgent_low:
        return f"{component}:urgent_low"
    if t.alert_high is not None and v > t.alert_high:
        return f"{component}:high"
    if t.alert_low is not None and v < t.alert_low:
        return f"{component}:low"
    return None


def evaluate(
    parameter: str,
    value: float,
    value2: float | None,
    thresholds: dict[str, Threshold] | None,
    measured_at: datetime | None = None,
    previous_weights: list[tuple[datetime, float]] | None = None,
) -> VitalEvaluation:
    if thresholds is None:
        return VitalEvaluation("noPlan", "info", [], ["vit.msg.noPlan"])
    comps = PARAMETERS[parameter][1]
    values: dict[str, float] = {}
    if parameter == "blood_pressure":
        values = {"bp_systolic": value, "bp_diastolic": value2 if value2 is not None else value}
    elif parameter == "weight":
        values["weight"] = value
        t = thresholds.get("weight_gain")
        if t and t.window_days and previous_weights and measured_at is not None:
            start = measured_at - timedelta(days=t.window_days)
            window = [w for ts, w in previous_weights if start <= ts < measured_at]
            if window:
                values["weight_gain"] = round(value - min(window), 2)
    else:
        values[comps[0]] = value

    monitored = [c for c in comps if c in thresholds]
    if not monitored:
        return VitalEvaluation("notMonitored", "info", [], ["vit.msg.notMonitored"])

    flags = []
    for c in monitored:
        if c in values:
            f = _check(c, values[c], thresholds[c])
            if f:
                flags.append(f)
    if any(f.endswith(("urgent_high", "urgent_low")) for f in flags):
        return VitalEvaluation(
            "urgent", "urgent", flags, ["vit.msg.urgent", "vit.msg.contactNow", "vit.msg.emergencySigns"]
        )
    if flags:
        return VitalEvaluation(
            "attention", "contactToday", flags, ["vit.msg.attention", "vit.msg.followPlan", "vit.msg.emergencySigns"]
        )
    return VitalEvaluation("within", "ok", [], ["vit.msg.within"])
