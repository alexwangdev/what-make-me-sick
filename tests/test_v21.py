"""v2.1 acceptance tests (spec v2.1 section 13). v2.0 tests 1-20 live in test_acceptance.py, unchanged."""
from datetime import timedelta

from src.engine.diary import load
from src.engine.scoring import long_term

from .conftest import SAM


def _row(svc, symptom, item, pid=SAM):
    return next(r for r in long_term(load(svc.store), pid, symptom)["rows"] if r["item"] == item)


def _set_amount(svc, meal_id, food, amount):
    svc.store.write("MATCH (:Meal {id: $m})-[i:INCLUDES]->(:FoodItem {name: $f}) SET i.amount = $a",
                    {"m": meal_id, "f": food, "a": amount})
    svc.recompute()


# ---------------------------------------------------------------- feature 3: dose-response
def test_21_dose_strengthens_a_hit(svc):
    d = load(svc.store)
    meal = next(x.meal for x in d.exposures(SAM) if x.meal.id == "m-1122-lunch")  # shrimp tempura, normal
    rash = next(e for e in d.person_episodes(SAM, "rash") if meal.at < e.at <= meal.at + timedelta(hours=24))
    before_lt = _row(svc, "rash", "shrimp")
    before_tr = next(c for c in svc.explain_episode(rash.id)["ranking"] if c["item"] == "shrimp")

    _set_amount(svc, "m-1122-lunch", "shrimp tempura", "large")

    after_lt = _row(svc, "rash", "shrimp")
    after_tr = next(c for c in svc.explain_episode(rash.id)["ranking"] if c["item"] == "shrimp")
    assert after_tr["trace_score"] > before_tr["trace_score"] and after_tr["dose_tag"] == "L"
    assert after_lt["score"] > before_lt["score"]
    # raw counts and confidence level do not move: dose can't manufacture confidence
    for k in ("co_occurrences", "quiet", "confidence", "rank"):
        assert after_lt[k] == before_lt[k], k
    assert after_lt["dose_weighted"]["co_occurrences"] > before_lt["dose_weighted"]["co_occurrences"]


def test_22_dose_strengthens_exoneration(svc, seed_rl, tmp_path):
    import shutil

    from src.service import Service
    base = _row(svc, "bloating", "milk")

    def with_quiet_latte(amount):
        p = tmp_path / f"{amount}.rl"
        shutil.copyfile(seed_rl, p)
        s = Service(p)
        try:
            s.log_meal(SAM, [{"food": "latte", "amount": amount}], at="2026-11-18T08:00", meal_type="breakfast")
            return _row(s, "bloating", "milk")
        finally:
            s.close()

    large, small = with_quiet_latte("large"), with_quiet_latte("small")
    for r in (large, small):
        assert r["quiet"] == base["quiet"] + 1 and r["co_occurrences"] == base["co_occurrences"]
    assert large["neg_factor"] < base["neg_factor"] and large["score"] < base["score"]
    assert base["score"] - small["score"] < base["score"] - large["score"]  # a taste clears it less
    assert large["dose_weighted"]["quiet"] == base["dose_weighted"]["quiet"] + 1.5


def test_seed_patterns_hold_with_dose(svc):
    rash = _row(svc, "rash", "shrimp")
    assert rash["rank"] == 1 and rash["confidence"] == "high"
    assert rash["dose_weighted"] == {"co_occurrences": 3.5, "quiet": 0.5, "exposures": 4.0}
    assert _row(svc, "bloating", "milk")["rank"] == 1


# ---------------------------------------------------------------- feature 7: trends
def test_33_chart_matches_the_data(svc):
    d = load(svc.store)
    t = svc.trends(SAM)
    rash = next(s for s in t["series"] if s["symptom"] == "rash")
    want = [(e.id, e.at.isoformat(timespec="minutes"), e.severity) for e in d.person_episodes(SAM, "rash")]
    assert [(p["id"], p["at"][:16], p["severity"]) for p in rash["points"]] == want
    assert t["pooled"] is False and any("SymptomEpisode" in q["cypher"] for q in t["cypher"])
    # darkest heatmap cells are the multi-episode / most severe days
    days = {}
    for e in d.person_episodes(SAM):
        k = e.at.strftime("%Y-%m-%d")
        days[k] = (days.get(k, (0, 0))[0] + 1, max(days.get(k, (0, 0))[1], e.severity))
    by_day = {c["day"]: c for c in t["heatmap"]}
    for k, (n, worst) in days.items():
        assert (by_day[k]["count"], by_day[k]["worst"]) == (n, worst)
    multi = {k for k, (n, _) in days.items() if n > 1}
    assert multi and max(c["count"] for c in t["heatmap"]) == max(days[k][0] for k in multi)
    assert all(c["count"] == 0 for c in t["heatmap"] if c["day"] not in days)


def test_33b_plan_phases_shade_the_curve(svc):
    svc.plan_create("shrimp", SAM, "rash", start="2026-11-25T00:00", cut_days=14)
    t = svc.trends(SAM, "rash")
    ph = t["plans"][0]["phases"]
    assert [p["phase"] for p in ph] == ["cutting", "reintroducing"] and ph[0]["from"].startswith("2026-11-25")


def test_34_export_carries_the_chart_offline(svc, monkeypatch):
    import socket

    def no_net(*a, **k):
        raise OSError("network disabled in test")
    monkeypatch.setattr(socket, "create_connection", no_net)
    monkeypatch.setattr(socket.socket, "connect", no_net)
    pdf = svc.doctor_export(SAM, "pdf")
    assert pdf[:5] == b"%PDF-"
    assert pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") == 1  # still one page
    html = svc.doctor_export(SAM, "html")
    assert "<svg" in html and "Severity over time" in html and "Correlation is not causation" in html
    assert html.index("Severity over time") < html.index("Top suspects per symptom")


# ---------------------------------------------------------------- feature 4: tomorrow forecast
def test_25_forecast_follows_the_ranking(svc):
    from .conftest import JORDAN
    svc.log_meal(SAM, ["shrimp dumplings"], at="2026-11-30T12:30", meal_type="lunch")
    t = svc.tomorrow_risk(SAM)
    rash = next(r for r in t["symptoms"] if r["symptom"] == "rash")
    assert t["day"] == "2026-11-30" and rash["level"] == "high" and rash["item"] == "shrimp"
    assert rash["co_occurrences"] == 3 and rash["quiet"] == 1 and "not a medical prediction" in t["note"]
    assert t["stored"] is False
    svc.log_meal(JORDAN, ["shrimp dumplings"], at="2026-11-30T12:30", meal_type="lunch")
    assert not any(r["level"] == "high" for r in svc.tomorrow_risk(JORDAN)["symptoms"])


def test_25b_small_dose_caps_a_high_suspect_at_medium(svc):
    svc.log_meal(SAM, [{"food": "shrimp dumplings", "amount": "small"}], at="2026-11-30T12:30")
    rash = next(r for r in svc.tomorrow_risk(SAM)["symptoms"] if r["symptom"] == "rash")
    assert rash["level"] == "medium" and rash["item"] == "shrimp"


def test_26_no_history_no_forecast(svc):
    t = svc.tomorrow_risk(SAM)
    reflux = next(r for r in t["symptoms"] if r["symptom"] == "reflux")  # 1 episode
    assert reflux["level"] is None and reflux["label"] == "not enough history to forecast"
    assert not any(r["symptom"] == "reflux" and r["label"] == "low" for r in t["symptoms"])


# ---------------------------------------------------------------- feature 5: safe substitutes
def test_29_substitute_passes_its_own_check(svc):
    s = svc.safe_substitutes("shrimp", SAM)
    assert s["checked_against"] == ["rash", "stomach pain"]
    fish = next(r for r in s["recommended"] if r["substitute"] == "fish")
    assert fish["eaten"] >= 2 and fish["before_target"] == 0 and fish["class"] == "clean history"
    assert any(q["cypher"].lstrip().startswith("MATCH (i:Ingredient {name: $ingredient})-[s:SUBSTITUTES]")
               for q in s["cypher"])
    assert next(r for r in s["other"] if r["substitute"] == "mushroom")["class"] == "no personal history"


def test_30_a_suspect_is_never_a_substitute(svc):
    s = svc.safe_substitutes("shrimp", SAM)
    rec = {r["substitute"] for r in s["recommended"]}
    chicken = next(r for r in s["excluded"] if r["substitute"] == "chicken")
    assert "chicken" not in rec and chicken["class"] == "also a suspect" and "bloating" in chicken["reason"]
    m = svc.safe_substitutes("milk", SAM)
    soy = next(r for r in m["excluded"] if r["substitute"] == "soy")
    assert "soy" not in {r["substitute"] for r in m["recommended"]} and soy["suspect_for"]
    # every candidate carries a classification
    for r in s["recommended"] + s["other"] + s["excluded"]:
        assert r["class"] and r["reason"]


def test_30b_plan_or_interaction_excludes(svc):
    svc.add_substitute("shrimp", "grapefruit", "user idea")  # grapefruit + atorvastatin rule, Sam takes it
    g = next(r for r in svc.safe_substitutes("shrimp", SAM)["excluded"] if r["substitute"] == "grapefruit")
    assert g["class"] == "breaks a plan / interacts" and "atorvastatin" in g["reason"]


# ---------------------------------------------------------------- feature 6: camera barcode (offline)
def _no_net(monkeypatch):
    import socket

    def no_net(*a, **k):
        raise OSError("network disabled in test")
    monkeypatch.setattr(socket, "create_connection", no_net)
    monkeypatch.setattr(socket.socket, "connect", no_net)


def test_31_known_barcode_offline_same_as_manual(svc, monkeypatch):
    _no_net(monkeypatch)
    before = svc.store.counts()
    card = svc.lookup_barcode("6901234567892")  # what the camera's confirm card shows
    assert card["found"] and card["food"] == "prawn crackers" and card["offline"]
    assert svc.store.counts() == before  # looking up (or cancelling) writes nothing
    s = svc.scan_barcode("6901234567892")  # "Add to meal"
    assert s["ingredients"] == ["tapioca", "shrimp", "palm oil"]
    rows = svc.store.run("MATCH (f:FoodItem)-[:SAME_AS_PRODUCT]->(p:Product {barcode: '6901234567892'}) "
                         "MATCH (f)-[:HAS_INGREDIENT]->(i) RETURN collect(i.name) AS ings")
    assert sorted(rows[0]["ings"]) == ["palm oil", "shrimp", "tapioca"]


def test_32_unknown_barcode_is_food_level(svc, monkeypatch):
    _no_net(monkeypatch)
    card = svc.lookup_barcode("9999999999999")
    assert not card["found"] and "enter a name" in card["message"]
    products = svc.store.counts()["nodes"].get("Product", 0)
    r = svc.log_meal(SAM, ["mystery snack bar"], at="2026-11-30T15:00", meal_type="snack")
    assert r["meal_id"] and svc.store.counts()["nodes"].get("Product", 0) == products
    assert not svc.store.run("MATCH (:FoodItem {name: 'mystery snack bar'})-[:SAME_AS_PRODUCT]->(p) RETURN p")


# ---------------------------------------------------------------- feature 2: log by photo
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def test_27_photo_is_a_draft_until_confirmed(svc):
    seen = []

    def fake_vision(image, media_type):
        seen.append((len(image), media_type))
        return [{"food": "shrimp dumplings", "amount": "large", "ingredients": [], "confidence": "high"},
                {"food": "Jasmine Tea", "amount": "normal", "ingredients": ["tea"], "confidence": "medium"}]
    meals = svc.store.counts()["nodes"]["Meal"]
    d = svc.photo_draft(PNG, "image/png", SAM, "2026-11-30T12:30", recogniser=fake_vision)
    assert seen == [(len(PNG), "image/png")] and d["confirm_required"] and d["image_stored"] is False
    assert svc.store.counts()["nodes"]["Meal"] == meals  # nothing saved by recognising
    assert [(f["food"], f["amount"], f["known"]) for f in d["meal"]["foods"]] == [
        ("shrimp dumplings", "large", True), ("jasmine tea", "normal", False)]
    assert any(w["ingredient"] == "shrimp" for w in d["warnings"])
    d["meal"]["foods"][1]["amount"] = "small"  # user edits the stepper
    r = svc.confirm_draft(d)
    amounts = {x["f"]: x["a"] for x in svc.store.run(
        "MATCH (:Meal {id: $m})-[i:INCLUDES]->(f:FoodItem) RETURN f.name AS f, i.amount AS a", {"m": r["meal"]["meal_id"]})}
    assert amounts == {"shrimp dumplings": "large", "jasmine tea": "small"}
    assert not svc.store.run("MATCH (n) WHERE n.image IS NOT NULL OR n.photo IS NOT NULL RETURN n LIMIT 1")


def test_28_no_key_means_nothing_is_sent(svc, monkeypatch):
    _no_net(monkeypatch)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("MYSICK_VISION", "off")
    assert svc.photo_status()["vision"] is False
    meals = svc.store.counts()["nodes"]["Meal"]
    d = svc.photo_draft(PNG, "image/png", SAM)
    assert d["meal"]["foods"] == [] and d["parser"].startswith("manual") and d["confirm_required"]
    assert svc.store.counts()["nodes"]["Meal"] == meals
    assert svc.confirm_draft(d) == {}  # an empty draft saves nothing


def test_28b_vision_failure_degrades_to_manual(svc):
    def broken(image, media_type):
        raise ConnectionError("offline")
    d = svc.photo_draft(PNG, "image/png", SAM, recogniser=broken)
    assert d["meal"]["foods"] == [] and d["parser"] == "manual (vision unavailable)" and "offline" in d["error"]
