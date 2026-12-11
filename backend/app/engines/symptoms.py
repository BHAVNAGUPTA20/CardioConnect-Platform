"""Deterministic symptom triage. Exact port of lib/domain/symptom_engine.dart.

DRAFT ruleset: requires sign-off by the treating cardiac team before clinical use.
"""

from __future__ import annotations

from dataclasses import dataclass

RULESET = "SYM-RULES-0.1.0-DRAFT"

SYMPTOMS = [
    "chestPain",
    "breathless",
    "palpitations",
    "dizziness",
    "fainted",
    "legSwelling",
    "fever",
    "woundProblem",
    "bleeding",
    "blackStoolOrBloodUrine",
    "neuro",
]
LEVELS = ["emergency", "sameDay", "soon", "none"]  # most to least urgent


def _p(a, s):
    return bool(a.get(s, {}).get("present"))


def _f(a, s):
    return _p(a, s) and bool(a.get(s, {}).get("followUp"))


_RULES = [
    ("E1", "emergency", "sym.rule.severeChestPain", lambda a: _f(a, "chestPain")),
    ("E2", "emergency", "sym.rule.severeBreathless", lambda a: _f(a, "breathless")),
    ("E3", "emergency", "sym.rule.fainted", lambda a: _p(a, "fainted")),
    ("E4", "emergency", "sym.rule.neuro", lambda a: _p(a, "neuro")),
    ("E5", "emergency", "sym.rule.heavyBleeding", lambda a: _f(a, "bleeding")),
    (
        "E6",
        "emergency",
        "sym.rule.palpitationsWithWarning",
        lambda a: _p(a, "palpitations") and (_p(a, "dizziness") or _p(a, "chestPain")),
    ),
    (
        "E7",
        "emergency",
        "sym.rule.blackStoolWithDizziness",
        lambda a: _p(a, "blackStoolOrBloodUrine") and _p(a, "dizziness"),
    ),
    ("S1", "sameDay", "sym.rule.chestPain", lambda a: _p(a, "chestPain")),
    ("S2", "sameDay", "sym.rule.breathless", lambda a: _p(a, "breathless")),
    ("S3", "sameDay", "sym.rule.palpitations", lambda a: _p(a, "palpitations")),
    ("S4", "sameDay", "sym.rule.dizziness", lambda a: _p(a, "dizziness")),
    ("S5", "sameDay", "sym.rule.minorBleeding", lambda a: _p(a, "bleeding")),
    ("S6", "sameDay", "sym.rule.blackStool", lambda a: _p(a, "blackStoolOrBloodUrine")),
    ("S7", "sameDay", "sym.rule.fever", lambda a: _p(a, "fever")),
    ("S8", "sameDay", "sym.rule.wound", lambda a: _p(a, "woundProblem")),
    ("S9", "sameDay", "sym.rule.oneLegSwelling", lambda a: _f(a, "legSwelling")),
    ("N1", "soon", "sym.rule.legSwelling", lambda a: _p(a, "legSwelling")),
]

_GROUPS = {
    "E1": "chest",
    "S1": "chest",
    "E2": "breath",
    "S2": "breath",
    "E5": "bleed",
    "S5": "bleed",
    "E6": "palp",
    "S3": "palp",
    "E7": "stool",
    "S6": "stool",
    "S9": "leg",
    "N1": "leg",
}


@dataclass
class Assessment:
    level: str
    rules: list[tuple[str, str, str]]  # (id, level, message_key)

    @property
    def message_keys(self) -> list[str]:
        keys = [f"sym.level.{self.level}"]
        for _, _, k in self.rules:
            if k not in keys:
                keys.append(k)
        if self.level == "emergency":
            keys += ["sym.callAmbulance", "sym.doNotWaitForApp"]
        elif self.level == "sameDay":
            keys += ["sym.ifCannotReach", "sym.doNotWaitForApp"]
        return keys


def assess(answers: dict) -> Assessment:
    fired = [r for r in _RULES if r[3](answers)]
    if not fired:
        return Assessment("none", [])
    top = min(LEVELS.index(r[1]) for r in fired)
    shown = []
    for r in fired:
        lvl = LEVELS.index(r[1])
        same_higher = any(
            LEVELS.index(o[1]) < lvl and _GROUPS.get(o[0]) is not None and _GROUPS.get(o[0]) == _GROUPS.get(r[0])
            for o in fired
        )
        if lvl == top or not same_higher:
            shown.append((r[0], r[1], r[2]))
    return Assessment(LEVELS[top], shown)
