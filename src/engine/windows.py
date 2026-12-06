"""Time windows, per-symptom preferences and confounder knowledge (spec 4.1, 3.3, 4.3).

Configuration tables in code, deliberately not user-editable in v2.0.
"""

CAP_HOURS = 72

# name, start (h, inclusive), end (h, inclusive), base weight
WINDOWS = [
    ("immediate", 0, 4, 1.0),
    ("main", 4, 24, 0.8),
    ("delayed", 24, 72, 0.5),
]

# Which windows each symptom prefers. The long-term attribution lag for a symptom is the
# end of its last preferred window; in a single trace a non-preferred window keeps 60 % of
# its base weight.
SYMPTOM_WINDOWS = {
    "rash": ["immediate", "main"],
    "bloating": ["immediate", "main"],
    "stomach pain": ["immediate", "main"],
    "diarrhea": ["immediate", "main"],
    "nausea": ["immediate", "main"],
    "reflux": ["immediate"],
    "headache": ["immediate", "main", "delayed"],
    "fatigue": ["main", "delayed"],
}
DEFAULT_WINDOWS = ["immediate", "main"]
NON_PREFERRED_FACTOR = 0.6

MIN_EPISODES = 3  # fewer than this -> "insufficient data" (spec 4.4)

# Dose-response (v2.1 spec 4): INCLUDES.amount, falling back to the HAS_INGREDIENT amount tier
# when the meal amount is normal / unset.
DOSE = {"taste": 0.5, "small": 0.5, "normal": 1.0, "large": 1.5}
DOSE_TAG = {0.5: "S", 1.0: "·", 1.5: "L"}


def dose_factor(meal_amount: str | None, tier: str | None = None) -> float:
    if meal_amount and meal_amount != "normal" and meal_amount in DOSE:
        return DOSE[meal_amount]
    return DOSE.get(tier or "normal", 1.0)


def preferred(symptom: str) -> list[str]:
    return SYMPTOM_WINDOWS.get(symptom, DEFAULT_WINDOWS)


def attribution_lag(symptom: str) -> float:
    names = preferred(symptom)
    return max(end for name, _, end, _ in WINDOWS if name in names)


def window_of(lag_h: float) -> str | None:
    for name, start, end, _ in WINDOWS:
        if start <= lag_h <= end:
            return name
    return None


def time_score(lag_h: float, symptom: str | None = None) -> float:
    """Single-episode score (spec 4.2): base weight x (1 - lag / cap x 0.3)."""
    w = window_of(lag_h)
    if w is None:
        return 0.0
    base = next(b for name, _, _, b in WINDOWS if name == w)
    if symptom and w not in preferred(symptom):
        base *= NON_PREFERRED_FACTOR
    return round(base * (1 - lag_h / CAP_HOURS * 0.3), 4)


# ------------------------------------------------------------------ confounders
CONFOUNDER_WINDOW_HOURS = 24  # discount / confounder-heavy look-back

# Confounder kinds known to matter for each symptom; for 'activity' the listed sub-kinds.
KNOWN_CONFOUNDERS = {
    "headache": {"sleep": None, "stress": None, "weather": None, "menstrual": None,
                 "activity": {"alcohol", "late night"}},
    "bloating": {"menstrual": None, "stress": None},
    "stomach pain": {"stress": None, "activity": {"illness exposure", "travel"}},
    "diarrhea": {"stress": None, "activity": {"illness exposure", "travel"}},
    "reflux": {"stress": None, "activity": {"alcohol", "late night"}},
    "rash": {"weather": None, "exercise": None},
    "nausea": {"menstrual": None, "activity": {"illness exposure", "travel", "alcohol"}},
    "fatigue": {"sleep": None, "stress": None, "exercise": None},
}


def high_intensity(c: dict) -> bool:
    k = c["kind"]
    if k == "sleep":
        return (c.get("hours") or 99) < 5.5 or c.get("quality") == "poor"
    if k == "stress":
        return (c.get("level") or 0) >= 4
    if k == "weather":
        return (c.get("swing_c") or 0) >= 8 or (c.get("temp_c") or 0) >= 30
    if k == "exercise":
        return c.get("intensity") == "high"
    if k == "menstrual":
        return (c.get("cycle_day") or 99) <= 3 or c.get("phase") == "menstrual"
    if k == "activity":
        return True
    return False


def known_for(c: dict, symptom: str) -> bool:
    kinds = KNOWN_CONFOUNDERS.get(symptom, {})
    if c["kind"] not in kinds:
        return False
    sub = kinds[c["kind"]]
    return sub is None or c.get("activity") in sub


CONFOUNDER_DISCOUNT = 0.7
