"""Drug-food interaction overlaps (spec 3.4, 5.7). Rules are data (InteractionRule nodes)."""
from __future__ import annotations

from datetime import datetime

from .diary import Diary
from .scoring import hours


def med_matches(rule: dict, category: str | None, active: str | None, name: str | None = None) -> bool:
    cats = {c.lower() for c in rule.get("med_categories") or []}
    ais = {a.lower() for a in rule.get("med_ingredients") or []}
    return ((category or "").lower() in cats or (active or "").lower() in ais
            or (name or "").lower() in ais)


def overlaps(d: Diary, pid: str, start: datetime | None = None, end: datetime | None = None) -> list[dict]:
    """Every rule pair where both sides appear in the person's diary within the rule window.

    One row per (meal, rule, ingredient), paired with the nearest matching dose.
    If start/end are given, both the meal and the dose must fall inside [start, end].
    """
    out = []
    doses = d.person_doses(pid)
    for rule in d.rules:
        rings = set(rule.get("ingredients") or [])
        wnd = float(rule.get("window_hours") or 24)
        mdoses = [x for x in doses if med_matches(rule, x.category, x.active_ingredient, x.medication)]
        if not mdoses:
            continue
        for x in d.exposures(pid):
            hit = sorted(rings & set(x.items))
            if not hit:
                continue
            if start and x.at < start or end and x.at > end:
                continue
            cands = [ds for ds in mdoses if abs(hours(x.at, ds.at)) <= wnd
                     and (not start or ds.at >= start) and (not end or ds.at <= end)]
            if not cands:
                continue
            ds = min(cands, key=lambda z: abs(hours(x.at, z.at)))
            for ing in hit:
                out.append({
                    "rule_id": rule["id"], "severity": rule.get("severity"), "note": rule.get("note"),
                    "source": rule.get("source"), "window_hours": wnd,
                    "ingredient": ing, "via": x.items[ing], "meal_id": x.meal.id, "meal_at": x.at,
                    "medication": ds.medication, "dose_at": ds.at, "dose": ds.dose,
                    "gap_hours": round(hours(x.at, ds.at), 1),
                })
    sev = {"major": 0, "moderate": 1, "minor": 2}
    out.sort(key=lambda r: (sev.get(r["severity"], 3), r["meal_at"]))
    return out


def rules_for_ingredient(d: Diary, ingredient: str) -> list[dict]:
    return [r for r in d.rules if ingredient in (r.get("ingredients") or [])]
