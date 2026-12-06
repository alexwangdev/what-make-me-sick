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


OVERLAP_QUERY = """
MATCH (r:InteractionRule)
MATCH (p:Person {id: $pid})-[a:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT]->(i:Ingredient)
WHERE i.name IN r.ingredients AND NOT f.name IN coalesce(a.skip, [])
MATCH (p)-[t:TOOK]->(med:Medication)
WHERE (toLower(coalesce(med.category, '')) IN [c IN coalesce(r.med_categories, []) | toLower(c)]
       OR toLower(coalesce(med.active_ingredient, '')) IN [x IN coalesce(r.med_ingredients, []) | toLower(x)]
       OR toLower(med.name) IN [x IN coalesce(r.med_ingredients, []) | toLower(x)])
  AND t.at >= m.at - duration({hours: r.window_hours})
  AND t.at <= m.at + duration({hours: r.window_hours})
RETURN r.id AS rule_id, r.severity AS severity, r.note AS note, r.source AS source,
       r.window_hours AS window_hours, i.name AS ingredient, collect(DISTINCT f.name) AS via,
       m.id AS meal_id, m.at AS meal_at, med.name AS medication, t.at AS dose_at, t.dose AS dose,
       duration.inSeconds(m.at, t.at).seconds AS gap_s
"""


def graph_overlaps(store, pid: str, start: datetime | None = None, end: datetime | None = None) -> list[dict]:
    """Same answer as `overlaps`, found by one graph traversal:
    Person-ATE-Meal-INCLUDES-FoodItem-HAS_INGREDIENT-Ingredient matched against InteractionRule
    and Person-TOOK-Medication inside the rule window. Keeps the nearest dose per (meal, rule)."""
    best: dict[tuple, dict] = {}
    for r in store.run(OVERLAP_QUERY, {"pid": pid}):
        if start and (r["meal_at"] < start or r["dose_at"] < start):
            continue
        if end and (r["meal_at"] > end or r["dose_at"] > end):
            continue
        key = (r["meal_id"], r["rule_id"])
        cur = best.get(key)
        if cur is None or abs(r["gap_s"]) < abs(cur["gap_s"]):
            best[key] = {"dose_at": r["dose_at"], "gap_s": r["gap_s"], "medication": r["medication"],
                         "dose": r["dose"], "rows": {}}
        if best[key]["dose_at"] == r["dose_at"]:
            best[key]["rows"][r["ingredient"]] = r
    out = []
    for (mid, rid), b in best.items():
        for ing in sorted(b["rows"]):
            r = b["rows"][ing]
            out.append({"rule_id": rid, "severity": r["severity"], "note": r["note"], "source": r["source"],
                        "window_hours": float(r["window_hours"] or 24), "ingredient": ing,
                        "via": sorted(r["via"]), "meal_id": mid, "meal_at": r["meal_at"],
                        "medication": b["medication"], "dose_at": b["dose_at"], "dose": b["dose"],
                        "gap_hours": round(b["gap_s"] / 3600, 1)})
    sev = {"major": 0, "moderate": 1, "minor": 2}
    out.sort(key=lambda r: (sev.get(r["severity"], 3), r["meal_at"]))
    return out
