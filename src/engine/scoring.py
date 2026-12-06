"""Long-term suspect scoring and confidence (spec 4.3, 4.4).

Always per person: no function here ever pools two people's episodes.
"""
from __future__ import annotations

from datetime import timedelta

from . import windows as W
from .diary import Diary, Episode

HIGH_GAP = 1.2        # high confidence needs score >= 1.2 x the runner-up
HIGH_COVERAGE = 0.75  # ... and to explain at least 75 % of the symptom's episodes
TIERS = {"high": 0, "medium": 0, "low": 1}


def hours(a, b) -> float:
    return (b - a).total_seconds() / 3600.0


def episode_confounders(d: Diary, e: Episode) -> dict:
    """High-intensity confounders of a kind known for the symptom, in the 24 h before onset."""
    lo = e.at - timedelta(hours=W.CONFOUNDER_WINDOW_HOURS)
    hits = [c for c in d.person_confounders(e.person)
            if lo <= c["at"] <= e.at and W.high_intensity(c) and W.known_for(c, e.symptom)]
    kinds = sorted({c["kind"] for c in hits})
    return {
        "discounted": bool(hits),
        "weight": W.CONFOUNDER_DISCOUNT if hits else 1.0,
        "heavy": len(kinds) >= 2,
        "kinds": kinds,
        "items": hits,
    }


def _followed(d: Diary, pid: str, symptom: str, at, lag: float):
    """Episodes of `symptom` for `pid` starting within (at, at+lag]."""
    hi = at + timedelta(hours=lag)
    return [e for e in d.person_episodes(pid, symptom) if at <= e.at <= hi]


def long_term(d: Diary, pid: str, symptom: str) -> dict:
    """Long-term ranking for one person and one symptom type."""
    key = ("lt", pid, symptom)
    if key in d.cache:
        return d.cache[key]
    lag = W.attribution_lag(symptom)
    eps = d.person_episodes(pid, symptom)
    n = len(eps)
    exps = d.exposures(pid)
    disc = {e.id: episode_confounders(d, e) for e in eps}
    weight = {eid: v["weight"] for eid, v in disc.items()}

    # baseline: share of this person's (non-pending) meals followed by an episode
    meal_follow = {}
    for x in exps:
        f = _followed(d, pid, symptom, x.at, lag)
        pending = not f and x.at + timedelta(hours=lag) > d.end
        meal_follow[x.meal.id] = (f, pending)
    counted = [v for v in meal_follow.values() if not v[1]]
    baseline = (sum(1 for f, _ in counted if f) / len(counted)) if counted else 0.0

    stats = {}
    for x in exps:
        f, pending = meal_follow[x.meal.id]
        for item, via in x.items.items():
            s = stats.setdefault(item, {"item": item, "kind": d.item_kind.get(item, "ingredient"),
                                        "exposures": 0, "followed": 0, "followed_w": 0.0, "quiet": 0,
                                        "pending": 0, "episodes": set(), "via": set(), "quiet_meals": [],
                                        "exposures_d": 0.0, "followed_d": 0.0, "quiet_d": 0.0})
            s["via"].update(via)
            if pending:
                s["pending"] += 1
                continue
            dose = x.dose.get(item, 1.0)  # v2.1: a large portion is stronger evidence either way
            s["exposures"] += 1
            s["exposures_d"] += dose
            if f:
                s["followed"] += 1
                s["followed_d"] += dose
                s["followed_w"] += dose * max(weight[e.id] for e in f)
                s["episodes"].update(e.id for e in f)
            else:
                s["quiet"] += 1
                s["quiet_d"] += dose
                s["quiet_meals"].append(x.meal.id)

    total_w = sum(weight.values()) or 1.0
    rows = []
    for s in stats.values():
        if not s["episodes"]:
            continue
        cooc = len(s["episodes"])
        cooc_w = sum(weight[e] for e in s["episodes"])
        rate = s["followed_w"] / s["exposures_d"] if s["exposures_d"] else 0.0
        coverage = cooc_w / total_w
        lift = rate / baseline if baseline else 0.0
        lift_norm = min(max(lift - 1.0, 0.0) / 2.0, 1.0)
        neg = max(0.2, 1.0 - 0.15 * s["quiet_d"])
        score = (rate * 0.4 + coverage * 0.3 + lift_norm * 0.3) * neg
        rows.append({
            "item": s["item"], "kind": s["kind"], "via": sorted(s["via"]),
            "not_decomposed": s["kind"] == "food",
            "co_occurrences": cooc, "quiet": s["quiet"], "exposures": s["exposures"],
            "dose_weighted": {"co_occurrences": round(s["followed_d"], 1), "quiet": round(s["quiet_d"], 1),
                              "exposures": round(s["exposures_d"], 1)},
            "pending": s["pending"],
            "discounted_episodes": sorted(e for e in s["episodes"] if weight[e] < 1),
            "episodes": sorted(s["episodes"]),
            "rate": round(rate, 3), "coverage": round(coverage, 3), "lift": round(lift, 2),
            "lift_norm": round(lift_norm, 3), "neg_factor": round(neg, 2), "score": round(score, 4),
        })

    rows.sort(key=lambda r: (-r["score"], r["item"]))
    for i, r in enumerate(rows):
        # second place among items that can actually rank (>= 2 co-occurrences)
        runner_up = max((o["score"] for o in rows if o is not r and o["co_occurrences"] >= 2), default=0.0)
        c = r["co_occurrences"]
        if c >= 3 and r["quiet"] <= c and r["coverage"] >= HIGH_COVERAGE and r["score"] >= HIGH_GAP * runner_up:
            r["confidence"] = "high"
        elif c >= 2:
            r["confidence"] = "medium"
        else:
            r["confidence"] = "low"
    # low confidence can never top a long-term ranking
    rows.sort(key=lambda r: (TIERS[r["confidence"]], -r["score"], r["item"]))
    insufficient = n < W.MIN_EPISODES
    for i, r in enumerate(rows, 1):
        r["rank"] = None if insufficient else i
        if insufficient:
            r["confidence"] = "insufficient data"

    res = {
        "person": pid, "person_name": d.name(pid), "symptom": symptom, "episodes": n,
        "attribution_window_h": lag, "baseline_rate": round(baseline, 3),
        "insufficient": insufficient,
        "label": "insufficient data" if insufficient else None,
        "discounted_episodes": sorted(k for k, v in disc.items() if v["discounted"]),
        "rows": rows,
        "top": [] if insufficient else rows[:5],
    }
    d.cache[key] = res
    return res


def item_row(d: Diary, pid: str, symptom: str, item: str) -> dict | None:
    return next((r for r in long_term(d, pid, symptom)["rows"] if r["item"] == item), None)


def is_suspect(row: dict | None, top_n: int = 5) -> bool:
    """On the personal suspect list: ranked within top_n at medium confidence or above."""
    return bool(row and row.get("rank") and row["rank"] <= top_n and row["confidence"] in ("medium", "high"))


def personal_suspects(d: Diary, pid: str, top_n: int = 3) -> list[dict]:
    """All (symptom, row) pairs where an item is a top-N, >= medium suspect for this person."""
    out = []
    for s in d.person_symptoms(pid):
        lt = long_term(d, pid, s)
        for r in lt["top"]:
            if is_suspect(r, top_n):
                out.append({"symptom": s, **r})
    return out
