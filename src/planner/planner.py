"""Elimination and reintroduction planner (spec 6.4)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from ..engine import windows as W
from ..engine.diary import load
from ..engine.diary_log import _recompute, log_meal
from ..engine.queries import _intake, best_symptom_for, iso, jsonable
from ..engine.scoring import hours, is_suspect, long_term
from ..graph.store import Store

DEFAULT_CUT_DAYS = 14
STAGES = [  # staged re-challenge: small portion, then normal portion, spaced days apart
    {"stage": 1, "portion": "small", "offset_days": 0},
    {"stage": 2, "portion": "normal", "offset_days": 3},
]
VERDICTS = ("reaction returned on re-challenge", "no reaction on re-challenge", "inconclusive — plan was broken")


def _dt(v):
    return v if isinstance(v, datetime) or v is None else datetime.fromisoformat(v)


def suggest(store: Store, person: str | None = None) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    busy = {p["symptom"] for p in d.active_plans(pid)}
    out = []
    for s in d.person_symptoms(pid):
        lt = long_term(d, pid, s)
        if lt["insufficient"] or not lt["top"]:
            continue
        top = lt["top"][0]
        if not is_suspect(top, 1):
            continue
        out.append({"symptom": s, "ingredient": top["item"], "confidence": top["confidence"],
                    "co_occurrences": top["co_occurrences"], "quiet": top["quiet"],
                    "suggested_cut_days": DEFAULT_CUT_DAYS, "blocked": s in busy,
                    "why": (f"#1 suspect for {s} ({top['co_occurrences']} co-occurrences, {top['quiet']} quiet, "
                            f"{top['confidence']} confidence). A {DEFAULT_CUT_DAYS}-day cut is a suggestion, "
                            "not a prescription.")})
    return {"person": pid, "suggestions": out}


def create_plan(store: Store, ingredient: str, person: str | None = None, symptom: str | None = None,
                start=None, cut_days: int = DEFAULT_CUT_DAYS) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    symptom = symptom or best_symptom_for(d, pid, ingredient)
    if not symptom:
        raise ValueError(f"{ingredient} is not a ranked suspect for any symptom yet")
    if any(p["symptom"] == symptom for p in d.active_plans(pid)):
        raise ValueError(f"there is already an active cut for {symptom} (one per symptom)")
    start = _dt(start) or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=cut_days)
    stages = [{**s, "due": iso(end + timedelta(days=s["offset_days"]))} for s in STAGES]
    pid_plan = f"plan-{uuid.uuid4().hex[:8]}"
    store.write(
        "MERGE (i:Ingredient {name: $ing}) "
        "CREATE (x:EliminationPlan {id: $id, person: $pid, ingredient: $ing, symptom: $sym, phase: 'cutting', "
        "status: 'active', started_at: $start, cut_days: $days, stages: $stages, breaks: '[]', verdict: null}) "
        "CREATE (x)-[:TARGETS]->(i)",
        {"ing": ingredient, "id": pid_plan, "pid": pid, "sym": symptom, "start": start, "days": cut_days,
         "stages": json.dumps(stages)})
    return plan_status(store, plan_id=pid_plan)["plans"][0]


def _food_for(d, ingredient: str) -> str:
    for f, ings in sorted(d.foods.items()):
        if ings == [ingredient]:
            return f
    return ingredient


def log_stage(store: Store, plan_id: str, stage: int, at=None, foods=None) -> dict:
    d = load(store)
    plan = next((p for p in d.plans if p["id"] == plan_id), None)
    if not plan:
        raise KeyError(plan_id)
    st = next((s for s in plan["stages"] if s["stage"] == stage), None)
    if not st:
        raise KeyError(f"stage {stage}")
    at = _dt(at) or _dt(st["due"]).replace(hour=12)
    foods = foods or [{"food": _food_for(d, plan["ingredient"]), "amount": st["portion"],
                       "ingredients": [plan["ingredient"]]}]
    res = log_meal(store, [plan["person"]], foods, at, note=f"re-challenge stage {stage}: {plan['ingredient']}",
                   plan_id=plan_id, plan_stage=stage)
    return {**res, "plan": plan_status(store, plan_id=plan_id)["plans"][0]}


def _evaluate(store: Store, d, plan: dict, now: datetime) -> dict:
    start = plan["started_at"]
    cut_end = start + timedelta(days=plan["cut_days"])
    pid, ing = plan["person"], plan["ingredient"]
    intake = _intake(store, pid, ing, start, until=cut_end, exclude_plan=plan["id"])
    breaks = {b["meal_id"]: b for b in plan.get("breaks", [])}
    for i in intake:
        breaks.setdefault(i["meal_id"], {"meal_id": i["meal_id"], "at": iso(i["at"]), "ingredient": ing,
                                         "food": i["food"]})
    stage_meals = {m.plan_stage: m for m in d.meals if m.plan_id == plan["id"] and pid in m.eaters}
    stages = []
    for s in plan["stages"]:
        m = stage_meals.get(s["stage"])
        attached = []
        if m:
            attached = [{"episode_id": e.id, "symptom": e.symptom, "lag_h": round(hours(m.at, e.at), 1)}
                        for e in d.person_episodes(pid) if m.at < e.at <= m.at + timedelta(hours=W.CAP_HOURS)]
        stages.append({**s, "logged_meal": m.id if m else None, "logged_at": iso(m.at) if m else None,
                       "attached_episodes": attached,
                       "reaction": any(a["symptom"] == plan["symptom"] for a in attached)})
    if plan["status"] == "closed":
        phase = "closed"
    elif now < cut_end:
        phase = "cutting"
    else:
        phase = "reintroducing"
    nxt = next((s for s in stages if not s["logged_meal"]), None)
    return {**plan, "phase": phase, "cut_ends": iso(cut_end), "breaks": sorted(breaks.values(), key=lambda b: b["at"]),
            "stages": stages, "next_stage": nxt, "days_left_in_cut": max(0, (cut_end - now).days)}


def plan_status(store: Store, person: str | None = None, plan_id: str | None = None) -> dict:
    d = load(store)
    now = max(d.end, datetime.now())
    plans = d.plans
    if plan_id:
        plans = [p for p in plans if p["id"] == plan_id]
    elif person:
        pid = d.resolve_person(person)
        plans = [p for p in plans if p["person"] == pid]
    return jsonable({"plans": [_evaluate(store, d, p, now) for p in plans]})


def close_plan(store: Store, plan_id: str) -> dict:
    d = load(store)
    plan = next((p for p in d.plans if p["id"] == plan_id), None)
    if not plan:
        raise KeyError(plan_id)
    ev = _evaluate(store, d, plan, max(d.end, datetime.now()))
    if ev["breaks"]:
        verdict = VERDICTS[2]
    elif any(s["reaction"] for s in ev["stages"]):
        verdict = VERDICTS[0]
    elif all(s["logged_meal"] for s in ev["stages"]):
        verdict = VERDICTS[1]
    else:
        raise ValueError("re-challenge not finished: log every stage (or a reaction) before closing")
    store.write("MATCH (x:EliminationPlan {id: $id}) SET x.status = 'closed', x.phase = 'closed', "
                "x.verdict = $v, x.closed_at = $at", {"id": plan_id, "v": verdict, "at": datetime.now()})
    _recompute(store)  # ranking recomputes with the new evidence
    return plan_status(store, plan_id=plan_id)["plans"][0]
