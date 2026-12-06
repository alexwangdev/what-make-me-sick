"""Weekly digest (spec 6.7): a stored snapshot so week-over-week deltas are comparable."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from ..engine.diary import load
from ..engine.queries import iso, jsonable
from ..engine.scoring import long_term
from ..graph.store import Store
from .planner import plan_status

SNAP_N = 10


def _snapshot(d, pid) -> dict:
    snap = {}
    for s in d.person_symptoms(pid):
        lt = long_term(d, pid, s)
        snap[s] = {"episodes": lt["episodes"], "insufficient": lt["insufficient"],
                   "rows": [{"item": r["item"], "rank": r["rank"], "co_occurrences": r["co_occurrences"],
                             "quiet": r["quiet"], "score": r["score"], "confidence": r["confidence"]}
                            for r in lt["rows"][:SNAP_N]]}
    return snap


def _last_digest(store: Store, pid: str):
    rows = store.run("MATCH (g:Digest {person: $pid}) RETURN g.id AS id, g.generated_at AS at, "
                     "g.snapshot AS snap, g.week_start AS ws ORDER BY g.generated_at DESC LIMIT 1", {"pid": pid})
    return rows[0] if rows else None


def weekly_digest(store: Store, person: str | None = None, week_start=None, save: bool = True) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    if week_start is None:
        ws = (d.end - timedelta(days=d.end.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        ws = week_start if isinstance(week_start, datetime) else datetime.fromisoformat(week_start)
    prev = _last_digest(store, pid)
    if prev:
        prev_snap, prev_at, baseline = json.loads(prev["snap"]), prev["at"], f"digest {prev['id']}"
    else:
        prev_snap, prev_at, baseline = _snapshot(d.truncated(ws), pid), ws, f"diary as of {ws:%d %b}"
    cur = _snapshot(d, pid)

    moved, new_faces = [], []
    for s, c in cur.items():
        if c["insufficient"]:
            continue
        p = prev_snap.get(s, {"rows": [], "insufficient": True})
        pmap = {r["item"]: r for r in p["rows"]}
        ptop = {r["item"] for r in p["rows"][:5]} if not p.get("insufficient") else set()
        for r in c["rows"][:5]:
            o = pmap.get(r["item"])
            dc = r["co_occurrences"] - (o["co_occurrences"] if o else 0)
            dq = r["quiet"] - (o["quiet"] if o else 0)
            old_rank = o["rank"] if o and not p.get("insufficient") else None
            if old_rank != r["rank"] or dc or dq:
                arrow = f"#{old_rank} → #{r['rank']}" if old_rank else f"new → #{r['rank']}"
                moved.append({"symptom": s, "item": r["item"], "from_rank": old_rank, "to_rank": r["rank"],
                              "rank_delta": (old_rank - r["rank"]) if old_rank else None,
                              "new_co_occurrences": dc, "new_quiet": dq,
                              "text": (f"{r['item']}: {arrow} for {s} — {dc} new co-occurrence"
                                       f"{'s' if dc != 1 else ''}, {dq} new quiet exposure{'s' if dq != 1 else ''}")})
            if r["item"] not in ptop:
                new_faces.append({"symptom": s, "item": r["item"], "rank": r["rank"]})

    plans = plan_status(store, person=pid)["plans"]
    closed = [p for p in plans if p["status"] == "closed" and p.get("closed_at")
              and (not prev or p["closed_at"] >= iso(prev_at))]
    watch = []
    for p in plans:
        if p["status"] == "active" and p.get("next_stage"):
            ns = p["next_stage"]
            watch.append({"kind": "reintroduction stage due", "plan_id": p["id"], "ingredient": p["ingredient"],
                          "stage": ns["stage"], "portion": ns["portion"], "due": ns["due"],
                          "text": f"{p['ingredient']}: re-challenge stage {ns['stage']} ({ns['portion']} portion) "
                                  f"due {ns['due'][:10]}"})
    for s, c in cur.items():
        if c["insufficient"]:
            watch.append({"kind": "insufficient data", "symptom": s, "episodes": c["episodes"],
                          "text": f"{s}: {c['episodes']} episode(s) — needs 3 for a ranking"})
            continue
        near = [r for r in c["rows"] if r["co_occurrences"] == 1][:2]
        for r in near:
            watch.append({"kind": "one co-occurrence from medium", "symptom": s, "item": r["item"],
                          "text": f"{r['item']}: one more {s} co-occurrence would make it a medium suspect"})

    out = {"person": pid, "person_name": d.name(pid), "week_start": iso(ws), "generated_at": iso(datetime.now()),
           "compared_with": baseline, "moved": moved, "new_faces": new_faces,
           "closed_plans": [{"id": p["id"], "ingredient": p["ingredient"], "verdict": p["verdict"]} for p in closed],
           "watch": watch, "note": "Generated locally. Nothing is sent anywhere."}
    if save and not store.read_only:
        gid = f"digest-{uuid.uuid4().hex[:8]}"
        out["id"] = gid
        summ = [{"item": m["item"], "rank_delta": m["rank_delta"] or 0,
                 "evidence_delta": m["new_co_occurrences"] - m["new_quiet"]} for m in moved]
        store.write_many([
            ("CREATE (g:Digest {id: $id, person: $pid, week_start: $ws, generated_at: $at, snapshot: $snap})",
             {"id": gid, "pid": pid, "ws": ws, "at": datetime.now(), "snap": json.dumps(cur)}),
            ("UNWIND $rows AS r MATCH (g:Digest {id: $id}), (i:Ingredient {name: r.item}) "
             "CREATE (g)-[:SUMMARIZES {rank_delta: r.rank_delta, evidence_delta: r.evidence_delta}]->(i)",
             {"rows": summ, "id": gid}),
            ("UNWIND $rows AS s MATCH (g:Digest {id: $id}), (x:Symptom {name: s}) "
             "CREATE (g)-[:SUMMARIZES {rank_delta: 0, evidence_delta: 0}]->(x)",
             {"rows": list(cur), "id": gid}),
        ])
    return jsonable(out)
