"""v2.1 forward-looking answers: safe substitutes (5.10) and the Tomorrow risk forecast.

Both are computed views over the person's own diary. Nothing here is stored as fact, nothing is
pooled across people, and neither ever says "safe" or predicts a diagnosis.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import windows as W
from .diary import load
from .interactions import graph_overlaps, med_matches, rules_for_ingredient
from .queries import DISCLAIMER, _meal_label, evidence_line, iso, jsonable, safe_history
from .scoring import is_suspect, item_row, long_term
from ..graph.store import Store

SUBSTITUTES_QUERY = """
MATCH (i:Ingredient {name: $ingredient})-[s:SUBSTITUTES]->(sub:Ingredient)
RETURN sub.name AS substitute, s.note AS note, s.source AS source
ORDER BY substitute
"""

TODAY_QUERY = """
MATCH (p:Person {id: $pid})-[a:ATE]->(m:Meal)-[inc:INCLUDES]->(f:FoodItem)
WHERE m.at >= $day AND m.at < $next AND NOT f.name IN coalesce(a.skip, [])
RETURN m.id AS meal, m.at AS at, collect(f.name + ':' + coalesce(inc.amount, 'normal')) AS foods
ORDER BY at
"""

FORECAST_NOTE = "From your own diary history — not a medical prediction."
LEVELS = ["high", "medium", "low"]


def _suspect_hits(d, pid: str, item: str, top_n: int = 5) -> list[dict]:
    out = []
    for s in d.person_symptoms(pid):
        r = item_row(d, pid, s, item)
        if not long_term(d, pid, s)["insufficient"] and is_suspect(r, top_n):
            out.append({"symptom": s, "rank": r["rank"], "confidence": r["confidence"],
                        "co_occurrences": r["co_occurrences"], "quiet": r["quiet"]})
    return sorted(out, key=lambda h: h["rank"])


def _live_interactions(d, pid: str, ingredient: str) -> list[dict]:
    meds = {ds.medication: ds for ds in d.person_doses(pid)}
    out = []
    for rule in rules_for_ingredient(d, ingredient):
        for ds in meds.values():
            if med_matches(rule, ds.category, ds.active_ingredient, ds.medication):
                out.append({"rule_id": rule["id"], "medication": ds.medication, "severity": rule.get("severity")})
    return out


# ---------------------------------------------------------------- 5.10 safe substitutes
def safe_substitutes(store: Store, ingredient: str, person: str | None = None) -> dict:
    """Swap ideas for a suspect, each checked against this person's own history with the swap."""
    d = load(store)
    pid = d.resolve_person(person)
    why = _suspect_hits(d, pid, ingredient)
    # the reaction we are trying to avoid: the symptoms the original is suspected for
    targets = [h["symptom"] for h in why] or d.person_symptoms(pid)
    recommended, other, excluded = [], [], []
    for c in store.run(SUBSTITUTES_QUERY, {"ingredient": ingredient}):
        sub = c["substitute"]
        h = safe_history(store, sub, pid)
        before = [f for r in h["rows"] for f in r["followed_by"]
                  if f["symptom"] in targets and f["lag_h"] <= W.attribution_lag(f["symptom"])]
        meals_before = sorted({r["meal_id"] for r in h["rows"] for f in r["followed_by"] if f in before})
        quiet = h["appearances"] - len(meals_before) - sum(1 for r in h["rows"] if r["status"] == "window still open")
        row = {"substitute": sub, "note": c["note"], "source": c["source"], "eaten": h["appearances"],
               "quiet_for_target": max(quiet, 0), "before_target": len(meals_before), "targets": targets}
        plans = [p for p in d.active_plans(pid) if p["ingredient"] == sub]
        inter = _live_interactions(d, pid, sub)
        sus = _suspect_hits(d, pid, sub)
        if plans or inter:
            reason = (f"breaks your active {sub} elimination plan" if plans else
                      f"interaction rule {inter[0]['rule_id']} with {inter[0]['medication']}")
            excluded.append({**row, "class": "breaks a plan / interacts", "reason": reason})
        elif sus:
            s0 = sus[0]
            excluded.append({**row, "class": "also a suspect", "suspect_for": sus,
                             "reason": f"your #{s0['rank']} {s0['symptom']} suspect ({s0['confidence']}, "
                                       f"{s0['co_occurrences']} co-occurrences)"})
        elif h["appearances"] == 0:
            other.append({**row, "class": "no personal history", "reason": "you have never logged it"})
        elif meals_before:
            other.append({**row, "class": "mixed history",
                          "reason": f"came before {', '.join(sorted({f['symptom'] for f in before}))} "
                                    f"{len(meals_before)} of {h['appearances']} time(s)"})
        elif h["appearances"] < 2:
            other.append({**row, "class": "too little history", "reason": "eaten once, nothing followed"})
        else:
            recommended.append({**row, "class": "clean history",
                                "reason": f"eaten {h['appearances']} times, never followed by "
                                          f"{' or '.join(targets)}; not on any suspect list"})
    recommended.sort(key=lambda r: -r["eaten"])
    return jsonable({"query": "safe_substitutes", "person": pid, "person_name": d.name(pid),
                     "ingredient": ingredient, "suspected_for": why, "checked_against": targets,
                     "recommended": recommended, "other": other, "excluded": excluded,
                     "note": "Each swap is checked against your own history before it is suggested. "
                             "Suggestions are ideas, not dietary advice.",
                     "disclaimer": DISCLAIMER})


def add_substitute(store: Store, src: str, dst: str, note: str = "") -> dict:
    from ..graph.importer import upsert_substitutes
    upsert_substitutes(store, [{"from": src, "to": dst, "note": note, "source": "user"}])
    return {"saved": True, "from": src, "to": dst}


# ---------------------------------------------------------------- Tomorrow risk forecast
def _level(r: dict, dose: float) -> str:
    if r["confidence"] == "high" and r["rank"] <= 3:
        return "high" if dose >= 1.0 else "medium"
    if r["confidence"] in ("high", "medium") and r["rank"] <= 5:
        return "medium"
    return "low"


def tomorrow_risk(store: Store, person: str | None = None, day: str | datetime | None = None) -> dict:
    """Today's meals against the personal ranking: a per-symptom heads-up for the next day."""
    d = load(store)
    pid = d.resolve_person(person)
    if day is None:
        mine = [x.at for x in d.exposures(pid)]
        day = max(mine) if mine else d.end
    day = datetime.fromisoformat(day) if isinstance(day, str) else day
    d0 = day.replace(hour=0, minute=0, second=0, microsecond=0)
    meals = store.run(TODAY_QUERY, {"pid": pid, "day": d0, "next": d0 + timedelta(days=1)})
    today = [x for x in d.exposures(pid) if d0 <= x.at < d0 + timedelta(days=1)]
    rows = []
    for s in d.person_symptoms(pid):
        lt = long_term(d, pid, s)
        if lt["insufficient"]:
            rows.append({"symptom": s, "level": None, "label": "not enough history to forecast",
                         "detail": f"only {lt['episodes']} {s} episode(s); a forecast needs {W.MIN_EPISODES}"})
            continue
        best = None
        for x in today:
            for item in x.items:
                r = item_row(d, pid, s, item)
                if not r or not r.get("rank"):
                    continue
                dose = x.dose.get(item, 1.0)
                lv = _level(r, dose)
                key = (LEVELS.index(lv), r["rank"])
                if best is None or key < best["key"]:
                    best = {"key": key, "level": lv, "item": item, "rank": r["rank"], "dose": dose,
                            "confidence": r["confidence"], "meal_id": x.meal.id, "meal": _meal_label(x.meal),
                            "at": x.at, "co_occurrences": r["co_occurrences"], "quiet": r["quiet"]}
        if best is None or best["level"] == "low":
            rows.append({"symptom": s, "level": "low", "label": "low",
                         "detail": f"nothing eaten today is on your {s} suspect list above low confidence"})
            continue
        best.pop("key")
        dose_txt = {0.5: " (small portion)", 1.5: " (large portion)"}.get(best["dose"], "")
        rows.append({"symptom": s, **best, "label": best["level"],
                     "detail": f"{best['item']} at {best['meal'].lower()}{dose_txt} is your #{best['rank']} {s} "
                               f"suspect ({best['co_occurrences']} co-occurrences, {best['quiet']} quiet)",
                     "evidence": evidence_line(d, pid, s, best["item"])})
    order = {"high": 0, "medium": 1, "low": 2, None: 3}
    rows.sort(key=lambda r: (order[r["level"]], r["symptom"]))
    inter = [i for i in graph_overlaps(store, pid) if d0 <= i["meal_at"] < d0 + timedelta(days=1)]
    return jsonable({"query": "tomorrow_risk", "person": pid, "person_name": d.name(pid), "day": iso(d0)[:10],
                     "meals_today": [{"meal_id": m["meal"], "at": m["at"],
                                      "foods": [f.split(":")[0] for f in m["foods"]]} for m in meals],
                     "symptoms": rows, "interactions": inter, "note": FORECAST_NOTE,
                     "stored": False, "disclaimer": DISCLAIMER})
