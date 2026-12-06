"""The graph traversals agree with the snapshot engine; provenance and the read-only console work."""
from datetime import timedelta

import pytest

from src.engine import queries
from src.engine import windows as W
from src.engine.diary import load
from src.engine.interactions import graph_overlaps, overlaps
from src.engine.scoring import hours
from src.graph.importer import build
from src.service import Service

from .conftest import HOTPOT, HOTPOT_RASH, JORDAN, LILY, SAM


def _key(rows):
    return sorted((r["rule_id"], r["meal_id"], r["ingredient"], r["medication"], r["dose_at"], r["gap_hours"])
                  for r in rows)


@pytest.mark.parametrize("pid", [SAM, JORDAN, LILY])
def test_graph_overlaps_match_python(svc, pid):
    d = load(svc.store)
    assert _key(graph_overlaps(svc.store, pid)) == _key(overlaps(d, pid))


def test_safe_history_matches_snapshot(svc):
    d = load(svc.store)
    for item in ["shrimp", "milk", "grapefruit", "steamed rice"]:
        got = svc.safe_history(item, SAM)
        kind = got["kind"]
        want = []
        for x in d.exposures(SAM):
            # a name can be both a food and an ingredient ("milk"): either way of eating it counts
            hit = item in x.items or (kind == "food" and any(item in v for v in x.items.values()))
            if hit:
                nxt = [e.id for e in d.person_episodes(SAM) if x.at < e.at <= x.at + timedelta(hours=W.CAP_HOURS)]
                want.append((x.meal.id, sorted(nxt)))
        assert [(r["meal_id"], sorted(f["episode_id"] for f in r["followed_by"])) for r in got["rows"]] == want, item


def test_household_episodes_after_match_snapshot(svc):
    d = load(svc.store)
    m = d.meal(HOTPOT)
    h = svc.household_compare(meal_id=HOTPOT)
    for p in h["people"]:
        want = [e.id for e in d.person_episodes(p["person"]) if m.at < e.at <= m.at + timedelta(hours=72)]
        assert sorted(e["episode_id"] for e in p["episodes_after"]) == sorted(want)


def test_answers_carry_their_cypher(svc):
    t = svc.explain_episode(HOTPOT_RASH)
    assert any("EXPERIENCED" in q["cypher"] and q["params"] == {"episodeId": HOTPOT_RASH} for q in t["cypher"])
    assert all(q["rows"] >= 0 for q in t["cypher"])
    assert any("InteractionRule" in q["cypher"] for q in svc.interaction_check(SAM)["cypher"])
    g = svc.trace_graph(HOTPOT_RASH)
    assert any(e["type"] == "SUSPECT_FOR" and e["persisted"] for e in g["edges"])


def test_cypher_console_is_read_only(svc):
    r = svc.run_cypher("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY n DESC")
    assert r["columns"] == ["label", "n"] and r["row_count"] > 5
    # keywords inside string literals are fine
    assert svc.run_cypher("MATCH (m:Meal {note: 'delete me'}) RETURN m.id")["row_count"] == 0
    for bad in ["MATCH (n) DETACH DELETE n", "CREATE (:Meal {id: 'x'})", "MATCH (n) SET n.x = 1",
                "MERGE (n:Person {id: 'z'})", "MATCH (n) RETURN n; MATCH (m) DELETE m"]:
        with pytest.raises(PermissionError):
            svc.run_cypher(bad)
    for ex in queries.CYPHER_EXAMPLES:
        assert svc.run_cypher(ex["cypher"])["row_count"] > 0, ex["title"]


def test_directory_store_admits_concurrent_reader(tmp_path):
    p = tmp_path / "diary"  # no .rl suffix -> relate's directory layout
    build(p)
    assert p.is_dir()
    writer = Service(p)
    reader = Service(p, read_only=True)
    try:
        assert reader.top_suspects(SAM, "rash")["groups"][0]["suspects"][0]["item"] == "shrimp"
        writer.log_episode(SAM, "rash", "2026-11-29T20:00", 2)
        assert any(e["symptom"] == "rash" and e["at"].startswith("2026-11-29")
                   for day in reader.timeline(SAM)["days"] for e in day["entries"] if e["type"] == "episode")
    finally:
        reader.close()
        writer.close()
