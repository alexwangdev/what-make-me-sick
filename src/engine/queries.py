"""The nine core queries (spec section 5). Every function returns JSON-ready dicts.

All functions take the Store; the diary snapshot is loaded (and cached) from the graph.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import windows as W
from .diary import Diary, load
from .interactions import graph_overlaps, med_matches, rules_for_ingredient
from .scoring import episode_confounders, hours, is_suspect, item_row, long_term
from ..graph.store import Store

DISCLAIMER = ("Correlation is not causation. This does not replace a medical diagnosis; "
              "severe or recurring symptoms need a clinician.")
PANEL_NOTE = "may also be relevant — not counted in the food ranking"
INTERACTION_NOTE = "check the rule note, consider telling your doctor"

DATA = Path(__file__).resolve().parents[2] / "data"

TRACE_QUERY = """
MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode {id: $episodeId})-[:OF_TYPE]->(s:Symptom)
MATCH (p)-[:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT*0..1]->(i)
WHERE m.at <= e.started_at
  AND m.at >= e.started_at - duration({hours: 72})
RETURN m.id AS meal, f.name AS food, i.name AS item, labels(i)[0] AS label,
       duration.inSeconds(m.at, e.started_at).seconds AS lag_s
ORDER BY lag_s
"""


def iso(v):
    return v.isoformat(timespec="minutes") if isinstance(v, datetime) else v


def jsonable(o):
    if isinstance(o, dict):
        return {k: jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [jsonable(v) for v in o]
    return iso(o)


def _meal_label(m) -> str:
    return m.note or m.meal_type


def _hist(lt: dict, item: str) -> dict:
    r = next((x for x in lt["rows"] if x["item"] == item), None)
    if not r:
        return {"co_occurrences": 0, "quiet": None, "exposures": None, "score": 0.0, "rank": None,
                "confidence": "insufficient data" if lt["insufficient"] else "none"}
    keys = ("co_occurrences", "quiet", "exposures", "score", "rank", "confidence", "lift", "coverage",
            "dose_weighted")
    return {k: r[k] for k in keys}


def _item_lags(d: Diary, pid: str, item: str, episode_ids: list[str]) -> list[float]:
    lags = []
    for eid in episode_ids:
        e = d.episode(eid)
        best = None
        for x in d.exposures(pid):
            if item in x.items and x.at <= e.at:
                lag = hours(x.at, e.at)
                if lag <= W.CAP_HOURS and (best is None or lag < best):
                    best = lag
        if best is not None:
            lags.append(round(best, 1))
    return lags


def evidence_line(d: Diary, pid: str, symptom: str, item: str, lag_now: float | None = None) -> str:
    lt = long_term(d, pid, symptom)
    r = next((x for x in lt["rows"] if x["item"] == item), None)
    name = item.capitalize()
    if lt["insufficient"] or not r:
        lag = f"{lag_now:g} h" if lag_now is not None else "shortly"
        return (f"{name}: eaten {lag} before this episode; not enough {symptom} history "
                f"({lt['episodes']} episode{'s' if lt['episodes'] != 1 else ''}) for a long-term claim.")
    lags = _item_lags(d, pid, item, r["episodes"])
    within = f"within {max(lags):g} hours " if lags else ""
    q = r["quiet"]
    return (f"{name}: present {within}before {r['co_occurrences']} of {lt['episodes']} recent {symptom} "
            f"episodes; eaten {q} time{'s' if q != 1 else ''} with no problem.")


# ---------------------------------------------------------------- 5.1 single-episode trace
def explain_episode(store: Store, episode_id: str) -> dict:
    d = load(store)
    e = d.episode(episode_id)
    if not e:
        raise KeyError(f"unknown episode: {episode_id}")
    pid, sym = e.person, e.symptom
    lt = long_term(d, pid, sym)
    conf = episode_confounders(d, e)

    rows = store.run(TRACE_QUERY, {"episodeId": episode_id})
    meals: dict[str, dict] = {}
    for r in rows:
        m = d.meal(r["meal"])
        if m is None or r["food"] in (m.eaters.get(pid, {}).get("skip") or []):
            continue
        if r["label"] == "FoodItem":
            if d.foods.get(r["food"]):  # decomposed food: its ingredients are the candidates
                continue
            kind = "food"
        else:
            kind = "ingredient"
        lag = round(r["lag_s"] / 3600.0, 2)
        g = meals.setdefault(m.id, {"meal_id": m.id, "at": m.at, "label": _meal_label(m),
                                    "meal_type": m.meal_type, "lag_h": lag, "window": W.window_of(lag),
                                    "candidates": {}})
        x = next((x for x in d.exposures(pid) if x.meal.id == m.id), None)
        c = g["candidates"].setdefault(r["item"], {"item": r["item"], "kind": kind, "via": [],
                                                    "not_decomposed": kind == "food",
                                                    "dose": x.dose.get(r["item"], 1.0) if x else 1.0})
        if r["food"] not in c["via"]:
            c["via"].append(r["food"])

    flat = []
    for g in meals.values():
        cands = []
        for c in g["candidates"].values():
            ts = W.time_score(g["lag_h"], sym)
            h = _hist(lt, c["item"])
            bonus = h["score"] if (not lt["insufficient"] and h["confidence"] in ("medium", "high")) else 0.0
            if lt["insufficient"]:
                cconf = "low"
            else:
                cconf = h["confidence"] if h["confidence"] in ("high", "medium", "low") else "low"
            if conf["heavy"] and cconf in ("high", "medium"):
                cconf = "low"
            cands.append({**c, "lag_h": g["lag_h"], "window": g["window"], "time_score": ts,
                          "history": h, "confidence": cconf, "trace_score": round((ts + bonus) * c["dose"], 4),
                          "dose_tag": W.DOSE_TAG.get(c["dose"], "·"),
                          "path": [g["label"], *c["via"], c["item"]] if c["kind"] == "ingredient"
                          else [g["label"], c["item"]],
                          "meal_id": g["meal_id"]})
        cands.sort(key=lambda x: (-x["trace_score"], x["item"]))
        g["candidates"] = cands
        g["suspicion"] = cands[0]["trace_score"] if cands else 0.0
        flat.extend(cands)
    groups = sorted(meals.values(), key=lambda g: (-g["suspicion"], g["lag_h"]))

    best = {}
    for c in flat:
        if c["item"] not in best or c["trace_score"] > best[c["item"]]["trace_score"]:
            best[c["item"]] = c
    ranking = sorted(best.values(), key=lambda x: (-x["trace_score"], x["lag_h"], x["item"]))
    for i, c in enumerate(ranking, 1):
        c["trace_rank"] = i

    top = None
    if ranking:
        t = ranking[0]
        top = {"item": t["item"], "confidence": t["confidence"], "lag_h": t["lag_h"], "window": t["window"],
               "path": t["path"], "meal_id": t["meal_id"],
               "evidence": evidence_line(d, pid, sym, t["item"], t["lag_h"]),
               "strong": t["confidence"] in ("medium", "high")}

    return jsonable({
        "query": "explain_episode",
        "episode": {"id": e.id, "person": pid, "person_name": d.name(pid), "symptom": sym,
                    "started_at": e.at, "severity": e.severity, "duration_min": e.duration_min, "note": e.note},
        "symptom_data": {"episodes": lt["episodes"], "insufficient": lt["insufficient"],
                         "label": "insufficient data — single-episode trace only" if lt["insufficient"] else None},
        "confounder_heavy": conf["heavy"],
        "confounder_discount": conf["weight"] if conf["discounted"] else None,
        "top": top,
        "meals": groups,
        "ranking": ranking,
        "panels": _panels(store, d, e, conf),
        "disclaimer": DISCLAIMER,
    })


def _panels(store: Store, d: Diary, e, conf: dict) -> dict:
    lo = e.at - timedelta(hours=W.CAP_HOURS)
    confs = []
    for c in d.person_confounders(e.person):
        if lo <= c["at"] <= e.at:
            hi, kn = W.high_intensity(c), W.known_for(c, e.symptom)
            confs.append({"kind": c["kind"], "at": c["at"], "value": c.get("value"),
                          "lag_h": round(hours(c["at"], e.at), 1), "high_intensity": hi,
                          "known_for_symptom": kn,
                          "in_discount_window": hours(c["at"], e.at) <= W.CONFOUNDER_WINDOW_HOURS,
                          "relevant": hi and kn})
    order = list(W.KNOWN_CONFOUNDERS.get(e.symptom, {}))  # e.g. headache: sleep, stress, weather, ...
    confs.sort(key=lambda c: (not c["relevant"], not c["high_intensity"],
                              order.index(c["kind"]) if c["kind"] in order else 99, c["lag_h"]))
    meds = {}
    for ds in d.person_doses(e.person):
        if lo <= ds.at <= e.at:
            lag = round(hours(ds.at, e.at), 1)
            m = meds.setdefault(ds.medication, {"medication": ds.medication, "category": ds.category,
                                                "doses_in_window": 0, "closest_lag_h": lag, "dose": ds.dose})
            m["doses_in_window"] += 1
            m["closest_lag_h"] = min(m["closest_lag_h"], lag)
    inter = graph_overlaps(store, e.person, lo, e.at)
    return {
        "confounders": {"note": PANEL_NOTE, "confounder_heavy": conf["heavy"],
                        "discount_kinds": conf["kinds"], "items": confs},
        "medications": {"note": PANEL_NOTE,
                        "items": sorted(meds.values(), key=lambda m: m["closest_lag_h"])},
        "interactions": {"note": INTERACTION_NOTE, "items": inter},
    }


def trace_subgraph(store: Store, episode_id: str, limit: int = 12) -> dict:
    """One trace's candidate subgraph for the read-only graph view (never the full graph)."""
    t = explain_episode(store, episode_id)
    e = t["episode"]
    nodes = [{"id": e["id"], "label": f"{e['symptom']} episode", "type": "SymptomEpisode"},
             {"id": "sym:" + e["symptom"], "label": e["symptom"], "type": "Symptom"},
             {"id": "p:" + e["person"], "label": e["person_name"], "type": "Person"}]
    edges = [{"from": "p:" + e["person"], "to": e["id"], "type": "EXPERIENCED"},
             {"from": e["id"], "to": "sym:" + e["symptom"], "type": "OF_TYPE"}]
    rank_of = {c["item"]: c["trace_rank"] for c in t["ranking"]}
    # prefer the persisted SUSPECT_FOR edges (written by the last scoring run); fall back to fresh scores
    stored = {r["item"]: r for r in store.run(
        "MATCH (i)-[r:SUSPECT_FOR]->(e:SymptomEpisode {id: $eid}) "
        "RETURN i.name AS item, r.score AS score, r.rank AS rank, r.lag_hours AS lag_hours",
        {"eid": episode_id})}
    keep = {c["item"] for c in t["ranking"][:limit]}
    seen = set()
    for g in t["meals"]:
        cands = [c for c in g["candidates"] if c["item"] in keep]
        if not cands:
            continue
        mid = "m:" + g["meal_id"]
        nodes.append({"id": mid, "label": f"{g['label']} (-{g['lag_h']:g} h)", "type": "Meal"})
        edges.append({"from": "p:" + e["person"], "to": mid, "type": "ATE"})
        for c in cands:
            for f in c["via"]:
                fid = "f:" + f
                if fid not in seen:
                    seen.add(fid)
                    nodes.append({"id": fid, "label": f, "type": "FoodItem"})
                edges.append({"from": mid, "to": fid, "type": "INCLUDES"})
                if c["kind"] == "ingredient":
                    iid = "i:" + c["item"]
                    if iid not in seen:
                        seen.add(iid)
                        nodes.append({"id": iid, "label": c["item"], "type": "Ingredient",
                                      "rank": rank_of[c["item"]]})
                    edges.append({"from": fid, "to": iid, "type": "HAS_INGREDIENT"})
                    sf = stored.get(c["item"])
                    edges.append({"from": iid, "to": e["id"], "type": "SUSPECT_FOR",
                                  "score": sf["score"] if sf else c["trace_score"],
                                  "persisted": bool(sf)})
    for m in t["panels"]["medications"]["items"]:
        nodes.append({"id": "med:" + m["medication"], "label": m["medication"], "type": "Medication"})
        edges.append({"from": "p:" + e["person"], "to": "med:" + m["medication"], "type": "TOOK"})
    dedup = {}
    for ed in edges:
        dedup[(ed["from"], ed["to"], ed["type"])] = ed
    return {"episode": e, "nodes": nodes, "edges": list(dedup.values()), "top": t["top"]}


# ---------------------------------------------------------------- 5.2 meal verdict
VERDICT_ORDER = ["strong match", "partial match", "insufficient data", "no supporting evidence"]


def check_meal(store: Store, meal_id: str, symptom: str | None = None, person: str | None = None) -> dict:
    d = load(store)
    m = d.meal(meal_id)
    if not m:
        raise KeyError(f"unknown meal: {meal_id}")
    if person:
        pid = d.resolve_person(person)
    else:
        pid = next((p for p in m.eaters if d.persons[p].get("role") == "primary"), next(iter(m.eaters)))
    x = next((x for x in d.exposures(pid) if x.meal.id == meal_id), None)
    if x is None:
        raise KeyError(f"{d.name(pid)} did not eat {meal_id}")

    after = [e for e in d.person_episodes(pid, symptom) if m.at < e.at <= m.at + timedelta(hours=W.CAP_HOURS)]
    syms = [symptom] if symptom else sorted({e.symptom for e in after})

    prior = [y for y in d.exposures(pid) if y.at < m.at]
    seen_items = {i for y in prior for i in y.items}
    seen_foods = {f for y in prior for v in y.items.values() for f in v}
    items = []
    for item, via in sorted(x.items.items()):
        per = {}
        for s in syms:
            lt = long_term(d, pid, s)
            r = item_row(d, pid, s, item)
            per[s] = {**_hist(lt, item), "on_suspect_list": (not lt["insufficient"]) and is_suspect(r, 5)}
        items.append({"item": item, "via": via, "kind": d.item_kind.get(item),
                      "first_time_face": item not in seen_items, "per_symptom": per,
                      "on_suspect_list": any(v["on_suspect_list"] for v in per.values())})
    first_time_foods = sorted({f for f in (fd for v in x.items.values() for fd in v) if f not in seen_foods})

    per_episode = []
    for e in after:
        lt = long_term(d, pid, e.symptom)
        lag = round(hours(m.at, e.at), 1)
        in_window = lag <= lt["attribution_window_h"]
        suspects = []
        for it in items:
            h = it["per_symptom"].get(e.symptom) or _hist(lt, it["item"])
            if h.get("on_suspect_list"):
                suspects.append({"item": it["item"], "via": it["via"], "rank": h["rank"], "score": h["score"],
                                 "confidence": h["confidence"], "co_occurrences": h["co_occurrences"],
                                 "quiet": h["quiet"]})
        suspects.sort(key=lambda s: s["rank"])
        if lt["insufficient"]:
            v = "insufficient data"
        elif in_window and any(s["rank"] <= 3 for s in suspects):
            v = "strong match"
        elif suspects or any((it["per_symptom"].get(e.symptom) or {}).get("co_occurrences", 0) >= 2
                             for it in items):
            v = "partial match"
        else:
            v = "no supporting evidence"
        per_episode.append({"episode_id": e.id, "symptom": e.symptom, "started_at": e.at, "lag_h": lag,
                            "within_attribution_window": in_window, "verdict": v, "suspects": suspects})

    if not after:
        verdict = "no supporting evidence"
        reason = (f"No {symptom or 'symptom'} episode recorded within 72 hours after this meal. "
                  "That is not proof the meal is safe — only that the diary holds no evidence against it.")
        named = []
    else:
        best = min(per_episode, key=lambda p: VERDICT_ORDER.index(p["verdict"]))
        verdict = best["verdict"]
        named = best["suspects"]
        if verdict == "strong match":
            s = named[0]
            reason = (f"{best['symptom'].capitalize()} {best['lag_h']:g} h later; {s['item']} "
                      f"(via {', '.join(s['via'])}) is your #{s['rank']} long-term suspect for {best['symptom']} "
                      f"({s['co_occurrences']} co-occurrences, {s['quiet']} quiet, {s['confidence']} confidence).")
        elif verdict == "partial match":
            reason = (f"{best['symptom'].capitalize()} {best['lag_h']:g} h later, but no ingredient of this meal "
                      "is a top-3 suspect inside the symptom's window.")
        elif verdict == "insufficient data":
            reason = (f"{best['symptom'].capitalize()} followed, but there are fewer than {W.MIN_EPISODES} "
                      f"{best['symptom']} episodes — only a single-episode trace is possible.")
        else:
            reason = "Episodes followed, but none of this meal's ingredients has supporting history."
    ftf = [it for it in items if it["first_time_face"]]
    return jsonable({
        "query": "check_meal",
        "meal": {"id": m.id, "at": m.at, "label": _meal_label(m), "meal_type": m.meal_type,
                 "foods": [f for f, _ in m.foods], "eaters": [d.name(p) for p in m.eaters]},
        "person": pid, "person_name": d.name(pid), "symptom": symptom,
        "episodes_after": per_episode,
        "ingredients": items,
        "first_time_faces": [{"item": it["item"], "via": it["via"]} for it in ftf],
        "first_time_foods": first_time_foods,
        "verdict": verdict, "named_suspects": named, "reason": reason,
        "disclaimer": DISCLAIMER,
    })


# ---------------------------------------------------------------- 5.3 long-term ranking
def _public_row(r: dict) -> dict:
    keys = ("rank", "item", "kind", "via", "not_decomposed", "co_occurrences", "quiet", "exposures",
            "pending", "rate", "coverage", "lift", "neg_factor", "score", "confidence", "discounted_episodes",
            "dose_weighted")
    return {k: r[k] for k in keys if k in r}


def top_suspects(store: Store, person: str | None = None, symptom: str | None = None, n: int = 5) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    syms = [symptom] if symptom else (d.person_symptoms(pid))
    co = {c["item"]: c for c in cross_symptom(store, pid)["shared_suspects"]}
    groups = []
    for s in syms:
        lt = long_term(d, pid, s)
        g = {"symptom": s, "episodes": lt["episodes"], "insufficient": lt["insufficient"],
             "label": lt["label"], "baseline_rate": lt["baseline_rate"],
             "attribution_window_h": lt["attribution_window_h"],
             "discounted_episodes": lt["discounted_episodes"]}
        if lt["insufficient"]:
            g["suspects"] = []
            g["note"] = (f"Only {lt['episodes']} episode(s) — insufficient data. "
                         "No rank or confidence; use the single-episode trace.")
            g["episode_ids"] = [e.id for e in d.person_episodes(pid, s)]
        else:
            g["suspects"] = [{**_public_row(r), "co_suspect_flag": r["item"] in co and
                              s in [leg["symptom"] for leg in co[r["item"]]["legs"]]}
                             for r in lt["rows"][:n]]
        groups.append(g)
    groups.sort(key=lambda g: (g["insufficient"], -g["episodes"]))
    return jsonable({"query": "top_suspects", "person": pid, "person_name": d.name(pid),
                     "groups": groups, "disclaimer": DISCLAIMER})


# ---------------------------------------------------------------- 5.4 elimination check
def _intake(store: Store, pid: str, ingredient: str, since: datetime, until: datetime | None = None,
            exclude_plan: str | None = None) -> list[dict]:
    """Diary-confirmed intake via HAS_INGREDIENT (never trusts self-report)."""
    rows = store.run(
        "MATCH (p:Person {id: $pid})-[a:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT]->"
        "(i:Ingredient {name: $ing}) WHERE m.at >= $since "
        "RETURN m.id AS meal, m.at AS at, f.name AS food, a.skip AS skip, m.plan_id AS plan_id ORDER BY m.at",
        {"pid": pid, "ing": ingredient, "since": since})
    out = []
    for r in rows:
        if r["food"] in (r["skip"] or []):
            continue
        if until and r["at"] > until:
            continue
        if exclude_plan and r["plan_id"] == exclude_plan:
            continue
        out.append({"meal_id": r["meal"], "at": r["at"], "food": r["food"]})
    return out


def best_symptom_for(d: Diary, pid: str, item: str) -> str | None:
    best = None
    for s in d.person_symptoms(pid):
        lt = long_term(d, pid, s)
        if lt["insufficient"]:
            continue
        r = item_row(d, pid, s, item)
        if r and (best is None or r["rank"] < best[1]):
            best = (s, r["rank"])
    return best[0] if best else None


def elimination_check(store: Store, ingredient: str, since: datetime | str, person: str | None = None,
                      symptom: str | None = None) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    since = datetime.fromisoformat(since) if isinstance(since, str) else since
    symptom = symptom or best_symptom_for(d, pid, ingredient)
    if symptom is None:
        return jsonable({"query": "elimination_check", "person": pid, "ingredient": ingredient, "since": since,
                         "verdict": "insufficient data",
                         "reason": f"{ingredient} is not linked to any symptom with enough episodes."})
    end = d.end
    span = end - since
    days = span.total_seconds() / 86400
    before_start = since - span
    eps = d.person_episodes(pid, symptom)
    before = [e for e in eps if before_start <= e.at < since]
    after = [e for e in eps if since <= e.at <= end]
    rate = lambda n: round(n / days * 7, 2) if days > 0 else None  # noqa: E731
    intake = _intake(store, pid, ingredient, since)
    plan_breaks = [b for p in d.plans if p["person"] == pid and p["ingredient"] == ingredient
                   for b in p.get("breaks", [])]
    res = {"query": "elimination_check", "person": pid, "person_name": d.name(pid), "ingredient": ingredient,
           "symptom": symptom, "since": since, "until": end, "period_days": round(days, 1),
           "before": {"from": before_start, "to": since, "episodes": len(before), "per_week": rate(len(before)),
                      "episode_ids": [e.id for e in before]},
           "after": {"from": since, "to": end, "episodes": len(after), "per_week": rate(len(after)),
                     "episode_ids": [e.id for e in after]},
           "intake_after_cut": intake, "recorded_plan_breaks": plan_breaks,
           "zero_intake_confirmed": not intake}
    if days < 1:
        res.update(verdict="insufficient data", reason="The cut started less than a day before the diary ends.")
    elif intake:
        first = intake[0]
        res.update(verdict="downgraded — cut was broken", break_date=first["at"],
                   reason=(f"The diary shows {ingredient} on {first['at']:%a %d %b %H:%M} "
                           f"(via {first['food']}). With intake during the cut, the result cannot "
                           f"support {ingredient} as a trigger."))
    elif not before:
        res.update(verdict="no supporting evidence",
                   reason=f"No {symptom} episodes in the equal-length period before the cut.")
    elif not after:
        res.update(verdict=f"supports {ingredient} as a trigger",
                   reason=(f"{len(before)} {symptom} episode(s) in the {days:.1f} days before the cut, "
                           f"none in the {days:.1f} days after, and the diary confirms zero {ingredient}."))
    elif len(after) < len(before):
        res.update(verdict="partial improvement",
                   reason=f"{symptom} became less frequent but did not stop.")
    else:
        res.update(verdict="no improvement", reason=f"{symptom} did not become less frequent after the cut.")
    res["disclaimer"] = DISCLAIMER
    return jsonable(res)


# ---------------------------------------------------------------- 5.5 safe history
def _resolve_item(d: Diary, item: str) -> tuple[str, list[str]]:
    """-> (kind, ingredients). kind: food | ingredient | unknown."""
    if item in d.foods:
        return "food", d.foods[item] or [item]
    known_ings = {i for v in d.foods.values() for i in v}
    if item in known_ings or d.item_kind.get(item) == "ingredient":
        return "ingredient", [item]
    return "unknown", [item]


SAFE_HISTORY_QUERY = """
MATCH (p:Person {id: $pid})-[a:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)
WHERE NOT f.name IN coalesce(a.skip, [])
OPTIONAL MATCH (f)-[:HAS_INGREDIENT]->(i:Ingredient)
WITH p, m, f, collect(i.name) AS ings
WHERE f.name = $item OR $item IN ings
WITH p, m, collect(DISTINCT f.name) AS via
OPTIONAL MATCH (p)-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(s:Symptom)
WHERE e.started_at > m.at AND e.started_at <= m.at + duration({hours: 72})
  AND ($symptom IS NULL OR s.name = $symptom)
RETURN m.id AS meal, m.at AS at, via,
       collect(DISTINCT CASE WHEN e IS NULL THEN NULL
                        ELSE {id: e.id, symptom: s.name, at: e.started_at} END) AS eps
ORDER BY at
"""


def safe_history(store: Store, item: str, person: str | None = None, symptom: str | None = None) -> dict:
    """Every meal containing the item and what (if anything) followed within 72 h: one traversal."""
    d = load(store)
    pid = d.resolve_person(person)
    kind, _ = _resolve_item(d, item)
    rows = []
    for r in store.run(SAFE_HISTORY_QUERY, {"pid": pid, "item": item, "symptom": symptom}):
        m = d.meal(r["meal"])
        nxt = sorted((x for x in r["eps"] if x), key=lambda x: x["at"])
        pending = not nxt and r["at"] + timedelta(hours=W.CAP_HOURS) > d.end
        rows.append({"meal_id": r["meal"], "at": r["at"], "label": _meal_label(m), "via": sorted(r["via"]),
                     "followed_by": [{"episode_id": x["id"], "symptom": x["symptom"],
                                      "lag_h": round(hours(r["at"], x["at"]), 1)} for x in nxt],
                     "status": "followed by an episode" if nxt else ("window still open" if pending
                                                                     else "no episode within 72 h")})
    quiet = sum(1 for r in rows if r["status"] == "no episode within 72 h")
    return jsonable({"query": "safe_history", "person": pid, "person_name": d.name(pid), "item": item,
                     "kind": kind, "symptom": symptom, "appearances": len(rows), "quiet": quiet,
                     "followed": sum(1 for r in rows if r["followed_by"]), "rows": rows,
                     "note": "Quiet appearances are the negative evidence used in every ranking."})


# ---------------------------------------------------------------- 5.6 household comparison
def _person_item_status(d: Diary, pid: str, item: str, symptom: str) -> dict:
    lt = long_term(d, pid, symptom)
    r = item_row(d, pid, symptom, item)
    exposures = sum(1 for x in d.exposures(pid) if item in x.items)
    base = {"symptom": symptom, "item": item, "exposures": exposures, "episodes_of_symptom": lt["episodes"]}
    if lt["episodes"] == 0:
        return {**base, "status": "no suspect", "detail": f"no {symptom} episodes at all",
                "co_occurrences": 0, "quiet": exposures}
    if lt["insufficient"]:
        c = r["co_occurrences"] if r else 0
        return {**base, "status": "insufficient data", "co_occurrences": c, "quiet": r["quiet"] if r else exposures,
                "detail": f"{c} co-occurrence(s), only {lt['episodes']} {symptom} episode(s)"}
    if not r:
        return {**base, "status": "no suspect", "co_occurrences": 0, "quiet": exposures,
                "detail": f"never present before a {symptom} episode"}
    st = "suspect" if is_suspect(r, 5) else "not a suspect"
    return {**base, "status": st, "rank": r["rank"], "score": r["score"], "confidence": r["confidence"],
            "co_occurrences": r["co_occurrences"], "quiet": r["quiet"],
            "detail": f"#{r['rank']}, {r['confidence']} confidence"}


EPISODES_AFTER_MEAL = """
MATCH (p:Person)-[:ATE]->(m:Meal {id: $mid})
OPTIONAL MATCH (p)-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(s:Symptom)
WHERE e.started_at > m.at AND e.started_at <= m.at + duration({hours: 72})
RETURN p.id AS person,
       collect(CASE WHEN e IS NULL THEN NULL ELSE {id: e.id, symptom: s.name, at: e.started_at} END) AS eps
"""


def household_compare(store: Store, meal_id: str | None = None, ingredient: str | None = None,
                      start: datetime | str | None = None, end: datetime | str | None = None) -> dict:
    d = load(store)
    if meal_id:
        m = d.meal(meal_id)
        if not m:
            raise KeyError(f"unknown meal: {meal_id}")
        # focus items: anything in the meal that is a suspect for any eater, else the top items
        focus = {}
        for pid in m.eaters:
            x = next(x for x in d.exposures(pid) if x.meal.id == meal_id)
            for s in d.person_symptoms(pid):
                for it in x.items:
                    r = item_row(d, pid, s, it)
                    if is_suspect(r, 3):
                        focus.setdefault((it, s), r["rank"])
        focus_list = sorted(focus, key=lambda k: (focus[k], k))
        after_by = {r["person"]: sorted((x for x in r["eps"] if x), key=lambda x: x["at"])
                    for r in store.run(EPISODES_AFTER_MEAL, {"mid": meal_id})}
        people = []
        for pid in m.eaters:
            x = next(x for x in d.exposures(pid) if x.meal.id == meal_id)
            after = after_by.get(pid, [])
            scores = []
            for it, s in focus_list:
                if it in x.items:
                    scores.append(_person_item_status(d, pid, it, s))
                else:
                    scores.append({"item": it, "symptom": s, "status": "did not eat it"})
            people.append({"person": pid, "name": d.name(pid), "role": d.persons[pid].get("role"),
                           "skipped": m.eaters[pid].get("skip") or [],
                           "episodes_after": [{"episode_id": e["id"], "symptom": e["symptom"],
                                               "lag_h": round(hours(m.at, e["at"]), 1)} for e in after],
                           "scores": scores})
        return jsonable({"query": "household_compare", "mode": "meal",
                         "meal": {"id": m.id, "label": _meal_label(m), "at": m.at, "foods": [f for f, _ in m.foods]},
                         "focus": [{"item": i, "symptom": s} for i, s in focus_list],
                         "people": people, "pooled": False,
                         "note": "Each column is computed from that person's own diary only — never pooled.",
                         "disclaimer": DISCLAIMER})
    if not ingredient:
        raise ValueError("give meal_id or ingredient")
    start = datetime.fromisoformat(start) if isinstance(start, str) else start
    end = datetime.fromisoformat(end) if isinstance(end, str) else end
    people = []
    for pid in d.persons:
        exps = [x for x in d.exposures(pid) if ingredient in x.items
                and (not start or x.at >= start) and (not end or x.at <= end)]
        if not exps:
            continue
        rows = []
        for x in exps:
            nxt = [e for e in d.person_episodes(pid) if x.at < e.at <= x.at + timedelta(hours=W.CAP_HOURS)]
            rows.append({"meal_id": x.meal.id, "at": x.at, "label": _meal_label(x.meal),
                         "episodes_after": [{"symptom": e.symptom, "lag_h": round(hours(x.at, e.at), 1)} for e in nxt]})
        syms = d.person_symptoms(pid) or ["rash"]
        people.append({"person": pid, "name": d.name(pid), "role": d.persons[pid].get("role"),
                       "exposures": rows,
                       "scores": [_person_item_status(d, pid, ingredient, s) for s in syms]})
    return jsonable({"query": "household_compare", "mode": "ingredient", "ingredient": ingredient,
                     "start": start, "end": end, "people": people, "pooled": False,
                     "note": "Each person's quiet exposures count as negative evidence only for themselves.",
                     "disclaimer": DISCLAIMER})


# ---------------------------------------------------------------- 5.7 interaction check
def interaction_check(store: Store, person: str | None = None, episode_id: str | None = None,
                      meal_id: str | None = None, medication: str | None = None,
                      ingredient: str | None = None) -> dict:
    d = load(store)
    if episode_id:
        e = d.episode(episode_id)
        pid = e.person
        items = graph_overlaps(store, pid, e.at - timedelta(hours=W.CAP_HOURS), e.at)
        scope = f"72 h before episode {episode_id}"
    else:
        pid = d.resolve_person(person)
        items = graph_overlaps(store, pid)
        scope = "whole diary"
        if meal_id:
            items = [i for i in items if i["meal_id"] == meal_id]
            scope = f"meal {meal_id}"
    if medication:
        items = [i for i in items if i["medication"].lower() == medication.lower()]
    if ingredient:
        items = [i for i in items if i["ingredient"] == ingredient]
    return jsonable({"query": "interaction_check", "person": pid, "person_name": d.name(pid), "scope": scope,
                     "pairs": items, "count": len(items), "note": INTERACTION_NOTE,
                     "separate_from_food_ranking": True,
                     "rules_disclaimer": "Interaction rules are illustrative, not a complete clinical database."})


# ---------------------------------------------------------------- 5.8 personal forward check
def lookup_product(barcode: str) -> dict | None:
    table = json.loads((DATA / "products.json").read_text(encoding="utf-8"))["products"]
    return next((p for p in table if p["barcode"] == barcode), None)


def forward_check(store: Store, item: str, person: str | None = None) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    product = None
    if item.isdigit():
        product = lookup_product(item)
        if product:
            item = product["name"]
    kind, ings = _resolve_item(d, item)
    if product and kind == "unknown":
        kind, ings = "food", product["ingredients"]

    per = []
    for ing in ings:
        plans = [p for p in d.active_plans(pid) if p["ingredient"] == ing]
        sus = []
        for s in d.person_symptoms(pid):
            lt = long_term(d, pid, s)
            r = item_row(d, pid, s, ing)
            if not lt["insufficient"] and is_suspect(r, 3):
                sus.append({"symptom": s, "rank": r["rank"], "confidence": r["confidence"], "score": r["score"],
                            "co_occurrences": r["co_occurrences"], "quiet": r["quiet"]})
        sus.sort(key=lambda s: (s["rank"], -s["score"]))
        exposures = sum(1 for x in d.exposures(pid) if ing in x.items)
        recent = d.end - timedelta(days=14)
        meds = {ds.medication: ds for ds in d.person_doses(pid) if ds.at >= recent}
        inter = []
        for rule in rules_for_ingredient(d, ing):
            for ds in meds.values():
                if med_matches(rule, ds.category, ds.active_ingredient, ds.medication):
                    inter.append({"rule_id": rule["id"], "ingredient": ing, "medication": ds.medication,
                                  "severity": rule.get("severity"), "note": rule.get("note")})
        if plans:
            v = "breaks your current elimination plan"
        elif sus and sus[0]["rank"] == 1:
            v = f"top suspect for {sus[0]['symptom']}"
        elif sus:
            v = f"suspect — {sus[0]['confidence']} confidence"
        elif exposures:
            v = f"eaten {exposures} times, no problem recorded"
        else:
            v = "no personal history"
        per.append({"ingredient": ing, "verdict": v, "suspect_for": sus, "exposures": exposures,
                    "plans": [{"id": p["id"], "started_at": p["started_at"], "symptom": p["symptom"]} for p in plans],
                    "interactions": inter})

    order = ["breaks your current elimination plan", "top suspect", "suspect", "eaten", "no personal history"]
    rank = lambda v: next(i for i, o in enumerate(order) if v.startswith(o))  # noqa: E731
    worst = min(per, key=lambda p: rank(p["verdict"]))
    verdict = worst["verdict"]
    if kind == "food" and verdict.startswith("eaten"):
        n = sum(1 for x in d.exposures(pid) if any(item in v for v in x.items.values()))
        if n:
            verdict = f"eaten {n} times, no problem recorded"
    plan_warn = [p for x in per for p in x["plans"]]
    return jsonable({
        "query": "forward_check", "person": pid, "person_name": d.name(pid), "item": item, "kind": kind,
        "product": product, "ingredients": ings, "verdict": verdict, "per_ingredient": per,
        "plan_warning": plan_warn or None,
        "interaction_warnings": [i for x in per for i in x["interactions"]],
        "note": "Based only on your own diary. No personal history is not the same as safe.",
        "disclaimer": DISCLAIMER,
    })


# ---------------------------------------------------------------- 5.9 cross-symptom patterns
CO_OCCUR_WINDOW_H = 24


def cross_symptom(store_or_diary, person: str | None = None) -> dict:
    d = store_or_diary if isinstance(store_or_diary, Diary) else load(store_or_diary)
    pid = d.resolve_person(person)
    syms = d.person_symptoms(pid)
    lts = {s: long_term(d, pid, s) for s in syms}
    by_item: dict[str, list] = {}
    for s, lt in lts.items():
        if lt["insufficient"]:
            continue
        for r in lt["top"]:
            if r["confidence"] in ("medium", "high"):
                by_item.setdefault(r["item"], []).append(
                    {"symptom": s, "rank": r["rank"], "confidence": r["confidence"],
                     "co_occurrences": r["co_occurrences"], "quiet": r["quiet"], "episodes": lt["episodes"]})
    shared = [{"item": k, "legs": v} for k, v in by_item.items() if len(v) >= 2]
    shared.sort(key=lambda x: (sum(l["rank"] for l in x["legs"]), x["item"]))

    # suspects whose second leg is a symptom with too few episodes -> insufficient
    insufficient_legs = []
    for s, lt in lts.items():
        if lt["insufficient"] or not lt["top"]:
            continue
        top = lt["top"][0]
        for s2, lt2 in lts.items():
            if s2 != s and lt2["insufficient"]:
                r2 = next((r for r in lt2["rows"] if r["item"] == top["item"]), None)
                if r2:
                    insufficient_legs.append({"item": top["item"], "symptoms": [s, s2],
                                              "status": "insufficient data",
                                              "episodes": [lt["episodes"], lt2["episodes"]],
                                              "co_occurrences": [top["co_occurrences"], r2["co_occurrences"]]})

    pairs = []
    span_h = max(hours(min(e.at for e in d.episodes), d.end), 1.0) if d.episodes else 1.0
    for i, a in enumerate(syms):
        for b in syms[i + 1:]:
            ea, eb = d.person_episodes(pid, a), d.person_episodes(pid, b)
            count = sum(1 for x in ea if any(abs(hours(x.at, y.at)) <= CO_OCCUR_WINDOW_H for y in eb))
            cover = min(1.0, len(eb) * 2 * CO_OCCUR_WINDOW_H / span_h)
            expected = round(len(ea) * cover, 2)
            if len(ea) < W.MIN_EPISODES or len(eb) < W.MIN_EPISODES:
                status = "insufficient data"
            elif count > expected:
                status = "co-occur more than baseline"
            else:
                status = "no excess co-occurrence"
            if count or status != "insufficient data":
                pairs.append({"symptoms": [a, b], "episodes": [len(ea), len(eb)], "count": count,
                              "expected": expected, "window_h": CO_OCCUR_WINDOW_H, "status": status})
    pairs.sort(key=lambda p: (p["status"] != "co-occur more than baseline", -p["count"]))
    return jsonable({"query": "cross_symptom", "person": pid, "person_name": d.name(pid),
                     "shared_suspects": shared, "insufficient_legs": insufficient_legs,
                     "co_occurring_pairs": pairs,
                     "note": "A pattern report, not a diagnosis. Fewer than 3 episodes on either side "
                             "means insufficient data.",
                     "disclaimer": DISCLAIMER})


# ---------------------------------------------------------------- read-only Cypher console
_WRITE_CLAUSE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD|CALL|FOREACH)\b", re.I)
_STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")
CYPHER_ROW_CAP = 200

CYPHER_EXAMPLES = [
    {"title": "Sam's shared suspects: rash + another symptom (CO_SUSPECT)",
     "cypher": "MATCH (i:Ingredient)-[r:CO_SUSPECT]->(s:Symptom {name: 'rash'})\n"
               "WHERE r.person = 'p-sam'\nRETURN i.name AS ingredient, r.rank AS rank, r.confidence AS confidence\n"
               "ORDER BY rank"},
    {"title": "Every meal that contained shrimp, and who ate it",
     "cypher": "MATCH (p:Person)-[:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT]->"
               "(:Ingredient {name: 'shrimp'})\nRETURN m.at AS at, m.id AS meal, f.name AS food, p.name AS person\n"
               "ORDER BY at"},
    {"title": "Backward trace: what came before one rash episode (72 h)",
     "cypher": TRACE_QUERY.strip().replace("$episodeId", "'e-1124-2330-sam'")},
    {"title": "Drug-food interaction pairs the rules know about",
     "cypher": "MATCH (i:Ingredient)-[r:INTERACTS_WITH]->(m:Medication)\n"
               "RETURN i.name AS ingredient, m.name AS medication, r.rule_id AS rule, r.severity AS severity, "
               "r.count AS times"},
    {"title": "Symptoms that travel together (CO_OCCURS)",
     "cypher": "MATCH (a:Symptom)-[r:CO_OCCURS]->(b:Symptom)\n"
               "RETURN a.name AS a, b.name AS b, r.person AS person, r.count AS count, r.status AS status"},
    {"title": "What the graph holds",
     "cypher": "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY n DESC"},
]


def run_cypher(store: Store, cypher: str, params: dict | None = None) -> dict:
    """Run a read-only Cypher statement against the diary (write clauses are refused)."""
    text = (cypher or "").strip().rstrip(";")
    if not text:
        raise ValueError("empty query")
    bare = _STRING.sub("''", text)
    bad = _WRITE_CLAUSE.search(bare)
    if bad or ";" in bare:
        raise PermissionError(f"read-only console: '{bad.group(1).upper() if bad else ';'}' is not allowed")
    rows = store.run(text, params or {}, record=False)
    return jsonable({"query": "run_cypher", "cypher": text, "columns": list(rows[0].keys()) if rows else [],
                     "rows": rows[:CYPHER_ROW_CAP], "row_count": len(rows),
                     "truncated": len(rows) > CYPHER_ROW_CAP})
