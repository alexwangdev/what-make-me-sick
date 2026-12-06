"""Computed edges: SUSPECT_FOR, CO_SUSPECT, CO_OCCURS, INTERACTS_WITH.

Created or refreshed by a scoring run with score and lag attached; deletable in bulk and
recomputed. Raw diary edges are never touched here.
"""
from __future__ import annotations

from ..graph.schema import COMPUTED_EDGES
from ..graph.store import Store
from . import queries
from .diary import load
from .interactions import overlaps

SUSPECTS_PER_EPISODE = 10


def delete_computed(store: Store) -> int:
    n = 0
    for t in COMPUTED_EDGES:
        rows = store.write(f"MATCH ()-[r:{t}]->() DELETE r RETURN count(r) AS n")
        n += rows[0]["n"] if rows else 0
    return n


def recompute_all(store: Store) -> dict:
    if store.read_only:
        return {"skipped": "read-only"}
    delete_computed(store)
    d = load(store)
    suspect_rows, co_suspect, co_occurs, inter = [], [], [], {}
    for e in d.episodes:
        t = queries.explain_episode(store, e.id)
        for c in t["ranking"][:SUSPECTS_PER_EPISODE]:
            suspect_rows.append({"label": "Ingredient" if c["kind"] == "ingredient" else "FoodItem",
                                 "item": c["item"], "episode": e.id, "lag_hours": c["lag_h"],
                                 "window": c["window"], "score": c["trace_score"], "rank": c["trace_rank"]})
    for pid in d.persons:
        cs = queries.cross_symptom(d, pid)
        for s in cs["shared_suspects"]:
            for leg in s["legs"]:
                co_suspect.append({"item": s["item"], "symptom": leg["symptom"], "person": pid,
                                   "rank": leg["rank"], "confidence": leg["confidence"]})
        for p in cs["co_occurring_pairs"]:
            co_occurs.append({"a": p["symptoms"][0], "b": p["symptoms"][1], "person": pid, "count": p["count"],
                              "window": p["window_h"], "status": p["status"]})
        for o in overlaps(d, pid):
            k = (o["ingredient"], o["medication"], o["rule_id"])
            inter.setdefault(k, {"ingredient": o["ingredient"], "medication": o["medication"],
                                 "rule_id": o["rule_id"], "severity": o["severity"], "person": pid, "count": 0})
            inter[k]["count"] += 1
    ing_rows = [r for r in suspect_rows if r["label"] == "Ingredient"]
    food_rows = [r for r in suspect_rows if r["label"] == "FoodItem"]
    st = [
        ("UNWIND $rows AS r MATCH (i:Ingredient {name: r.item}), (e:SymptomEpisode {id: r.episode}) "
         "CREATE (i)-[:SUSPECT_FOR {lag_hours: r.lag_hours, window: r.window, score: r.score, rank: r.rank}]->(e)",
         {"rows": ing_rows}),
        ("UNWIND $rows AS r MATCH (i:FoodItem {name: r.item}), (e:SymptomEpisode {id: r.episode}) "
         "CREATE (i)-[:SUSPECT_FOR {lag_hours: r.lag_hours, window: r.window, score: r.score, rank: r.rank}]->(e)",
         {"rows": food_rows}),
        ("UNWIND $rows AS r MATCH (i:Ingredient {name: r.item}), (s:Symptom {name: r.symptom}) "
         "CREATE (i)-[:CO_SUSPECT {person: r.person, rank: r.rank, confidence: r.confidence}]->(s)",
         {"rows": co_suspect}),
        ("UNWIND $rows AS r MATCH (a:Symptom {name: r.a}), (b:Symptom {name: r.b}) "
         "CREATE (a)-[:CO_OCCURS {person: r.person, count: r.count, window: r.window, status: r.status}]->(b)",
         {"rows": co_occurs}),
        ("UNWIND $rows AS r MATCH (i:Ingredient {name: r.ingredient}), (m:Medication {name: r.medication}) "
         "CREATE (i)-[:INTERACTS_WITH {rule_id: r.rule_id, severity: r.severity, person: r.person, "
         "count: r.count}]->(m)", {"rows": list(inter.values())}),
    ]
    st = [s for s in st if s[1]["rows"]]
    if st:
        store.write_many(st)
    return {"SUSPECT_FOR": len(suspect_rows), "CO_SUSPECT": len(co_suspect), "CO_OCCURS": len(co_occurs),
            "INTERACTS_WITH": len(inter)}
