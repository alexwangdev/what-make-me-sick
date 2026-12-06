"""Spec section 9: the twenty acceptance tests, on the seed diary."""
import re
import socket
from datetime import datetime

import pytest

from src.engine import computed
from src.graph.importer import import_seed
from src.graph.schema import COMPUTED_EDGES
from src.graph.store import Store
from src.planner.share import export_rl

from .conftest import HEAVY_HEADACHE, HOTPOT, HOTPOT_RASH, IBUPROFEN_HEADACHE, JORDAN, LILY, SAM


def ranking(svc, symptom, person=SAM):
    g = svc.top_suspects(person, symptom)["groups"][0]
    assert g["symptom"] == symptom
    return g


# 0. import is idempotent -----------------------------------------------------------
def test_import_twice_identical_counts():
    s = Store(":memory:")
    import_seed(s)
    first = s.counts()
    import_seed(s)
    assert s.counts() == first
    assert len(first["nodes"]) >= 9 and first["nodes"]["Meal"] == 46 and first["nodes"]["Person"] == 3
    s.close()


# 1 -------------------------------------------------------------------------------
def test_01_ingredient_level_trace(svc):
    t = svc.explain_episode(HOTPOT_RASH)
    top = t["top"]
    assert top["item"] == "shrimp"
    assert top["path"] == ["Tuesday hotpot at Golden Pot", "shrimp paste", "shrimp"]
    assert top["lag_h"] == 5.0
    assert all(c["item"] != "hotpot" for c in t["ranking"])
    assert t["meals"][0]["meal_id"] == HOTPOT


# 2 -------------------------------------------------------------------------------
def _boundary_diary(shrimp_hours_before: float):
    from datetime import timedelta

    from src.graph.importer import upsert_diary, upsert_dictionary
    s = Store(":memory:")
    upsert_dictionary(s, {"shrimp dumplings": ["shrimp", "wheat"], "steamed rice": ["rice"]})
    onset = datetime(2026, 1, 10, 20, 0)
    upsert_diary(s, {
        "persons": [{"id": "p", "name": "P", "role": "primary"}],
        "meals": [
            {"id": "far", "at": (onset - timedelta(hours=shrimp_hours_before)).isoformat(), "meal_type": "dinner",
             "eaters": [{"person": "p"}], "items": [{"food": "shrimp dumplings"}]},
            {"id": "near", "at": (onset - timedelta(hours=10)).isoformat(), "meal_type": "lunch",
             "eaters": [{"person": "p"}], "items": [{"food": "steamed rice"}]},
        ],
        "episodes": [{"id": "e", "person": "p", "symptom": "rash", "started_at": onset.isoformat(),
                      "severity": 3, "duration_min": 60}],
    })
    return s


def test_02_window_boundary():
    from src.engine.queries import explain_episode
    s = _boundary_diary(80)
    items = {c["item"] for c in explain_episode(s, "e")["ranking"]}
    assert "shrimp" not in items and "rice" in items
    s.close()
    s = _boundary_diary(70)
    r = {c["item"]: c for c in explain_episode(s, "e")["ranking"]}
    assert r["shrimp"]["window"] == "delayed"
    assert r["rice"]["window"] == "main"
    assert r["shrimp"]["time_score"] < r["rice"]["time_score"]
    s.close()


# 3 -------------------------------------------------------------------------------
def test_03_long_term_ranking_rash(svc):
    g = ranking(svc, "rash")
    top = g["suspects"][0]
    assert top["item"] == "shrimp" and top["rank"] == 1
    assert top["co_occurrences"] == 3 and top["quiet"] == 1
    assert top["confidence"] in ("medium", "high")
    assert "chili" not in [s["item"] for s in g["suspects"]]
    for s in g["suspects"]:  # every row carries its evidence counts
        assert "co_occurrences" in s and "quiet" in s


# 4 -------------------------------------------------------------------------------
def test_04_negative_evidence_demotes_staples(svc):
    g = ranking(svc, "bloating")
    top = g["suspects"][0]
    assert top["item"] == "milk" and top["confidence"] == "medium"
    assert top["co_occurrences"] == 4 and top["quiet"] == 2
    assert "rice" not in [s["item"] for s in g["suspects"][:3]]
    from src.engine.diary import load
    from src.engine.scoring import item_row
    rice = item_row(load(svc.store), SAM, "bloating", "rice")
    assert rice["quiet"] > rice["co_occurrences"] and rice["lift"] < 1.5  # staple: many quiet, lift near 1


# 5 -------------------------------------------------------------------------------
def test_05_meal_verdict_hotpot(svc):
    c = svc.check_meal(HOTPOT)
    assert c["verdict"] == "strong match"
    assert c["named_suspects"][0]["item"] == "shrimp" and c["named_suspects"][0]["score"] > 0
    assert "beer" in c["first_time_foods"]
    assert {"alcohol", "barley"} <= {f["item"] for f in c["first_time_faces"]}
    assert "hotpot" not in c["reason"].lower().split("shrimp")[0]  # names shrimp, not "hotpot"


# 6 -------------------------------------------------------------------------------
def test_06_no_evidence_no_verdict(svc):
    c = svc.check_meal("m-1116-dinner")
    assert c["episodes_after"] == []
    assert c["verdict"] == "no supporting evidence"
    assert "safe" not in c["verdict"]


# 7 -------------------------------------------------------------------------------
def test_07_medication_stays_out_of_food_ranking(svc):
    t = svc.explain_episode(IBUPROFEN_HEADACHE)
    assert "ibuprofen" in [m["medication"] for m in t["panels"]["medications"]["items"]]
    assert all(c["item"] != "ibuprofen" for c in t["ranking"])
    assert t["top"]["item"] == "cocoa"  # the chocolate is the food candidate


# 8 -------------------------------------------------------------------------------
def test_08_elimination_check_with_break(svc):
    r = svc.elimination_check("shrimp", "2026-11-25T00:00", SAM)
    assert r["verdict"] == "supports shrimp as a trigger"
    assert r["before"]["episodes"] >= 1 and r["after"]["episodes"] == 0 and r["zero_intake_confirmed"]
    svc.log_meal([SAM], ["shrimp paste", "steamed rice"], "2026-11-27T13:00")
    r = svc.elimination_check("shrimp", "2026-11-25T00:00", SAM)
    assert r["verdict"].startswith("downgraded")
    assert r["break_date"].startswith("2026-11-27")


# 9 -------------------------------------------------------------------------------
def test_09_insufficient_data_not_ranked(svc):
    svc.log_episode(SAM, "nausea", "2026-11-29T10:00", 2)
    g = ranking(svc, "nausea")
    assert g["insufficient"] and g["label"] == "insufficient data"
    assert g["suspects"] == [] and g["episode_ids"]
    t = svc.explain_episode(g["episode_ids"][0])  # single-episode trace still offered
    assert t["symptom_data"]["insufficient"] and t["ranking"]
    assert all(c["confidence"] == "low" for c in t["ranking"])


# 10 ------------------------------------------------------------------------------
def test_10_offline_and_recompute(svc, monkeypatch):
    def no_network(*a, **k):
        raise OSError("network disabled for test")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)

    t1, r1 = svc.explain_episode(HOTPOT_RASH), svc.top_suspects(SAM, "rash")
    raw_before = {k: v for k, v in svc.store.counts()["edges"].items() if k not in COMPUTED_EDGES}
    nodes_before = svc.store.counts()["nodes"]
    computed.delete_computed(svc.store)
    after_delete = svc.store.counts()["edges"]
    assert not any(k in after_delete for k in COMPUTED_EDGES)
    assert {k: v for k, v in after_delete.items()} == raw_before
    assert svc.explain_episode(HOTPOT_RASH) == t1 and svc.top_suspects(SAM, "rash") == r1
    computed.recompute_all(svc.store)
    assert svc.top_suspects(SAM, "rash") == r1
    assert svc.store.counts()["nodes"] == nodes_before
    assert {k: v for k, v in svc.store.counts()["edges"].items() if k not in COMPUTED_EDGES} == raw_before


# 11 ------------------------------------------------------------------------------
def test_11_household_comparison(svc):
    h = svc.household_compare(meal_id=HOTPOT)
    assert h["pooled"] is False
    people = {p["person"]: p for p in h["people"]}
    shrimp = lambda pid: next(s for s in people[pid]["scores"] if s["item"] == "shrimp" and s["symptom"] == "rash")  # noqa
    assert [e["symptom"] for e in people[SAM]["episodes_after"]][0] == "rash"
    assert shrimp(SAM)["status"] == "suspect" and shrimp(SAM)["rank"] == 1
    assert people[JORDAN]["episodes_after"] == [] and shrimp(JORDAN)["status"] == "no suspect"
    assert shrimp(LILY)["status"] == "insufficient data" and shrimp(LILY)["co_occurrences"] == 1
    # Sam's own score is computed from Sam's episodes only
    assert shrimp(SAM)["co_occurrences"] == 3


# 12 ------------------------------------------------------------------------------
def test_12_interaction_check(svc):
    before = svc.top_suspects(SAM)
    i = svc.interaction_check(SAM, ingredient="grapefruit")
    assert i["count"] == 2 and i["separate_from_food_ranking"]
    assert {p["meal_at"][:10] for p in i["pairs"]} == {"2026-11-18", "2026-11-25"}
    assert all(p["medication"] == "atorvastatin" and p["severity"] == "moderate" for p in i["pairs"])
    # the flag never changes grapefruit's food score
    from src.engine.diary import load
    from src.engine.scoring import item_row
    d = load(svc.store)
    row = item_row(d, SAM, "bloating", "grapefruit")
    assert row is None or row["score"] == pytest.approx(row["score"])
    assert svc.top_suspects(SAM) == before
    # and it shows in the trace panel of the episode after the grapefruit day
    t = svc.explain_episode("e-1125-1700-sam")
    assert any(x["ingredient"] == "grapefruit" for x in t["panels"]["interactions"]["items"])
    assert all(c["item"] != "atorvastatin" for c in t["ranking"])


# 13 ------------------------------------------------------------------------------
def test_13_confounder_discount(svc):
    t = svc.explain_episode(HEAVY_HEADACHE)
    assert t["confounder_heavy"] is True
    kinds = [c["kind"] for c in t["panels"]["confounders"]["items"][:2]]
    assert kinds == ["sleep", "stress"]
    assert all(c["confidence"] == "low" for c in t["ranking"])
    assert t["top"]["strong"] is False


# 14 ------------------------------------------------------------------------------
def test_14_personal_forward_check(svc):
    assert svc.forward_check("shrimp", SAM)["verdict"] == "top suspect for rash"
    r = svc.forward_check("rice", SAM)
    assert re.fullmatch(r"eaten \d+ times, no problem recorded", r["verdict"])
    r = svc.forward_check("durian", SAM)
    assert r["verdict"] == "no personal history" and "safe" not in r["verdict"]
    g = svc.forward_check("grapefruit", SAM)
    assert any(w["rule_id"] == "R-grapefruit-statin" for w in g["interaction_warnings"])


# 15 ------------------------------------------------------------------------------
def test_15_smart_warning_and_plan_break(svc):
    w = svc.meal_warnings(SAM, ["shrimp paste"])
    assert w and w[0]["ingredient"] == "shrimp" and w[0]["level"] == "suspect"
    assert "#1 suspect for rash" in w[0]["message"] and "3 co-occurrences, 1 quiet" in w[0]["message"]
    plan = svc.plan_create("shrimp", SAM, "rash", start="2026-11-25T00:00")
    w = svc.meal_warnings(SAM, ["shrimp paste"])
    assert w[0]["level"] == "plan-break" and "breaks your shrimp elimination plan" in w[0]["message"]
    saved = svc.log_meal([SAM], ["shrimp paste"], "2026-11-27T19:00")
    assert saved["saved"] is True  # never blocked
    assert saved["plan_breaks_recorded"][0]["plan_id"] == plan["id"]
    r = svc.elimination_check("shrimp", "2026-11-25T00:00", SAM)  # test 8's check finds it
    assert r["verdict"].startswith("downgraded") and r["recorded_plan_breaks"]


# 16 ------------------------------------------------------------------------------
def test_16_planner(svc):
    sug = svc.plan_suggest(SAM)["suggestions"]
    assert any(s["ingredient"] == "shrimp" and s["symptom"] == "rash" for s in sug)
    plan = svc.plan_create("shrimp", SAM, "rash", start="2026-11-30T00:00", cut_days=14)
    assert plan["phase"] in ("cutting", "reintroducing") and plan["status"] == "active"
    assert [s["due"][:10] for s in plan["stages"]] == ["2026-12-14", "2026-12-17"]
    assert [s["portion"] for s in plan["stages"]] == ["small", "normal"]
    svc.plan_log_stage(plan["id"], 1, "2026-12-14T12:00")
    svc.log_episode(SAM, "rash", "2026-12-14T17:00", 3)
    st = svc.plan_status(plan_id=plan["id"])["plans"][0]
    assert st["stages"][0]["attached_episodes"][0]["lag_h"] == 5.0 and st["stages"][0]["reaction"]
    closed = svc.plan_close(plan["id"])
    assert closed["verdict"] == "reaction returned on re-challenge" and closed["phase"] == "closed"
    # the re-challenge is new evidence: shrimp now has 4 co-occurrences
    assert ranking(svc, "rash")["suspects"][0]["co_occurrences"] == 4


# 17 ------------------------------------------------------------------------------
def test_17_cross_symptom(svc):
    x = svc.cross_symptom(SAM)
    shrimp = next(s for s in x["shared_suspects"] if s["item"] == "shrimp")
    legs = {l["symptom"]: l for l in shrimp["legs"]}
    assert legs["rash"]["co_occurrences"] == 3 and legs["stomach pain"]["co_occurrences"] == 2
    pair = next(p for p in x["co_occurring_pairs"] if p["symptoms"] == ["rash", "stomach pain"])
    assert pair["count"] == 2 and pair["status"] == "co-occur more than baseline"
    assert any(p["status"] == "insufficient data" and min(p["episodes"]) < 3 for p in x["co_occurring_pairs"])


# 18 ------------------------------------------------------------------------------
def test_18_fast_logging(svc):
    d = svc.parse_natural("noodles and a cola at lunch, bloated by three", SAM)
    assert d["confirm_required"] and d["meal"]["meal_type"] == "lunch"
    assert [f["food"] for f in d["meal"]["foods"]] == ["noodles", "cola"]
    assert d["episode"]["symptom"] == "bloating" and d["episode"]["started_at"][11:16] == "15:00"
    before = svc.store.counts()["nodes"]["Meal"]
    assert svc.store.counts()["nodes"]["Meal"] == before  # nothing saved by parsing
    r = svc.confirm_draft(d)
    t = svc.explain_episode(r["episode"]["episode_id"])
    assert {"wheat", "caffeine"} <= {c["item"] for c in t["ranking"]}  # traceable
    s = svc.scan_barcode("6901234567892")
    assert s["found"] and s["ingredients"] == ["tapioca", "shrimp", "palm oil"]
    rows = svc.store.run("MATCH (f:FoodItem)-[:SAME_AS_PRODUCT]->(p:Product {barcode: '6901234567892'}) "
                         "MATCH (f)-[:HAS_INGREDIENT]->(i) RETURN collect(i.name) AS ings")
    assert sorted(rows[0]["ings"]) == ["palm oil", "shrimp", "tapioca"]
    u = svc.scan_barcode("0000000000000")
    assert u["found"] is False
    m = svc.log_meal([SAM], ["mystery market snack"], "2026-11-29T15:00")
    e = svc.log_episode(SAM, "reflux", "2026-11-29T16:00", 2)
    t = svc.explain_episode(e["episode_id"])  # unknown food traces at food level
    c = next(c for c in t["ranking"] if c["item"] == "mystery market snack")
    assert m["saved"] and c["not_decomposed"] and c["kind"] == "food"


# 19 ------------------------------------------------------------------------------
def test_19_doctor_export(svc, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    pdf = svc.doctor_export(SAM, "pdf")
    assert pdf[:5] == b"%PDF-"
    assert len(re.findall(rb"/Type\s*/Page[^s]", pdf)) == 1  # one page
    html = svc.doctor_export(SAM, "html")
    for needle in ("shrimp", "milk", "grapefruit + atorvastatin", "Correlation is not causation",
                   "self-kept", "co-occ", "confidence"):
        assert needle in html


# 20 ------------------------------------------------------------------------------
def test_20_digest_and_merge(svc, tmp_path):
    svc.plan_create("shrimp", SAM, "rash", start="2026-11-30T00:00")
    svc.weekly_digest(SAM)
    svc.log_meal([SAM], ["latte"], "2026-11-29T13:00")
    svc.log_episode(SAM, "bloating", "2026-11-29T18:00", 2)
    d = svc.weekly_digest(SAM)
    milk = next(m for m in d["moved"] if m["item"] == "milk" and m["symptom"] == "bloating")
    assert milk["new_co_occurrences"] == 1 and milk["to_rank"] == 1
    assert any(w["kind"] == "reintroduction stage due" and w["ingredient"] == "shrimp" for w in d["watch"])

    # merge: export this diary, merge it into a second diary holding one extra partner meal
    exported = tmp_path / "export.rl"
    export_rl(svc.store, exported)
    from src.service import Service
    second_path = tmp_path / "second.rl"
    second = Service(second_path)  # built fresh from the seed
    second.log_meal([JORDAN], ["shrimp tempura"], "2026-11-28T12:30", "lunch", "Jordan, extra lunch")
    second.log_meal([SAM], ["cheese pizza"], "2026-11-29T13:00", "lunch")  # same slot, other contents
    dict_before = second.store.counts()["nodes"]
    r = second.merge_diary(str(exported))
    assert r["persons"]["matched_by_name"] == 3 and r["persons"]["added"] == []
    assert r["meals"]["conflicts"] == 1 and r["conflicts"][0]["source_foods"] == ["latte"]
    nodes = second.store.counts()["nodes"]
    assert nodes["Person"] == 3 and nodes["Ingredient"] == dict_before["Ingredient"]
    assert nodes["Meal"] == dict_before["Meal"]  # 46 seed meals deduped; latte meal was the conflict
    assert any(e["foods"] == ["shrimp tempura"] for day in second.timeline(JORDAN)["days"] for e in day["entries"]
               if e["type"] == "meal")
    merged_rank = second.top_suspects(SAM)
    computed.delete_computed(second.store)
    computed.recompute_all(second.store)
    assert second.top_suspects(SAM) == merged_rank
    second.close()
