"""Idempotent import of the food dictionary, interaction rules and a diary into a .rl graph.

Every statement is a MERGE keyed on the node's natural key (see schema.NODE_TYPES), so
running the import twice yields identical node and edge counts.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .store import Store, remove_store

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def _dt(v):
    if v is None or isinstance(v, datetime):
        return v
    return datetime.fromisoformat(v)


def load_json(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def upsert_dictionary(store: Store, foods: dict[str, list[str]], tiers: dict | None = None):
    """FoodItem -HAS_INGREDIENT-> Ingredient, with an amount tier (default normal) per edge."""
    tiers = tiers or {}
    rows = [{"food": f, "ings": ings} for f, ings in foods.items()]
    tier_rows = [{"food": f, "ing": i, "amount": a} for f, m in tiers.items() if not f.startswith("_")
                 for i, a in m.items()]
    store.write_many([
        ("UNWIND $rows AS r MERGE (:FoodItem {name: r.food})", {"rows": rows}),
        ("UNWIND $rows AS r UNWIND r.ings AS ing MERGE (:Ingredient {name: ing})", {"rows": rows}),
        ("UNWIND $rows AS r UNWIND r.ings AS ing "
         "MATCH (f:FoodItem {name: r.food}), (i:Ingredient {name: ing}) "
         "MERGE (f)-[h:HAS_INGREDIENT]->(i) SET h.amount = coalesce(h.amount, 'normal')", {"rows": rows}),
        ("UNWIND $rows AS r MATCH (:FoodItem {name: r.food})-[h:HAS_INGREDIENT]->(:Ingredient {name: r.ing}) "
         "SET h.amount = r.amount", {"rows": tier_rows}),
    ])


def upsert_rules(store: Store, rules: list[dict]):
    rows = [{**r, "med_categories": r.get("med_categories", []),
             "med_ingredients": r.get("med_ingredients", [])} for r in rules]
    store.write_many([
        ("UNWIND $rows AS r MERGE (x:InteractionRule {id: r.id}) "
         "SET x.ingredients = r.ingredients, x.med_categories = r.med_categories, "
         "x.med_ingredients = r.med_ingredients, x.window_hours = r.window_hours, "
         "x.severity = r.severity, x.source = r.source, x.note = r.note", {"rows": rows}),
        ("UNWIND $rows AS r UNWIND r.ingredients AS ing MERGE (:Ingredient {name: ing})", {"rows": rows}),
    ])


def upsert_substitutes(store: Store, subs: list[dict]):
    """Ingredient -SUBSTITUTES-> Ingredient {note, source}. Data, like interaction rules."""
    rows = [{"from": s["from"], "to": s["to"], "note": s.get("note", ""), "source": s.get("source", "user")}
            for s in subs or []]
    if not rows:
        return
    store.write_many([
        ("UNWIND $rows AS r MERGE (:Ingredient {name: r.from}) MERGE (:Ingredient {name: r.to})", {"rows": rows}),
        ("UNWIND $rows AS r MATCH (a:Ingredient {name: r.from}), (b:Ingredient {name: r.to}) "
         "MERGE (a)-[s:SUBSTITUTES]->(b) SET s.note = r.note, s.source = r.source", {"rows": rows}),
    ])


def upsert_products(store: Store, products: list[dict]):
    """Create Product nodes (only for scanned / logged products) and link their FoodItem."""
    if not products:
        return
    upsert_dictionary(store, {p["name"]: p.get("ingredients", []) for p in products})
    store.write_many([
        ("UNWIND $rows AS r MERGE (p:Product {barcode: r.barcode}) SET p.name = r.name, p.brand = r.brand "
         "WITH p, r MATCH (f:FoodItem {name: r.name}) MERGE (f)-[:SAME_AS_PRODUCT]->(p) "
         "SET f.barcode = r.barcode", {"rows": products}),
    ])


def upsert_diary(store: Store, d: dict):
    """Write a diary document (seed format, also the dump / merge format)."""
    st = []
    if d.get("foods"):
        upsert_dictionary(store, d["foods"], d.get("tiers"))
    if d.get("rules"):
        upsert_rules(store, d["rules"])
    if d.get("products"):
        upsert_products(store, d["products"])
    if d.get("substitutes"):
        upsert_substitutes(store, d["substitutes"])

    st.append(("UNWIND $rows AS r MERGE (p:Person {id: r.id}) SET p.name = r.name, p.role = r.role, "
               "p.track_menstrual = coalesce(r.track_menstrual, false)", {"rows": d.get("persons", [])}))
    st.append(("UNWIND $rows AS r MERGE (:Symptom {name: r})", {"rows": d.get("symptoms", [])}))
    st.append(("UNWIND $rows AS r MERGE (m:Medication {name: r.name}) SET m.category = r.category, "
               "m.active_ingredient = r.active_ingredient", {"rows": d.get("medications", [])}))

    meals = [{**m, "at": _dt(m["at"]), "plan_id": m.get("plan_id"), "plan_stage": m.get("plan_stage")}
             for m in d.get("meals", [])]
    st.append(("UNWIND $rows AS r MERGE (m:Meal {id: r.id}) SET m.at = r.at, m.meal_type = r.meal_type, "
               "m.note = coalesce(r.note, ''), m.plan_id = r.plan_id, m.plan_stage = r.plan_stage",
               {"rows": meals}))
    eat_rows = [{"meal": m["id"], "person": e["person"], "portion": e.get("portion", "shared"),
                 "skip": e.get("skip", [])} for m in meals for e in m["eaters"]]
    st.append(("UNWIND $rows AS r MATCH (p:Person {id: r.person}), (m:Meal {id: r.meal}) "
               "MERGE (p)-[a:ATE]->(m) SET a.portion = r.portion, a.skip = r.skip", {"rows": eat_rows}))
    inc_rows = [{"meal": m["id"], "food": i["food"], "amount": i.get("amount", "normal")}
                for m in meals for i in m["items"]]
    st.append(("UNWIND $rows AS r MERGE (:FoodItem {name: r.food})", {"rows": inc_rows}))
    st.append(("UNWIND $rows AS r MATCH (m:Meal {id: r.meal}), (f:FoodItem {name: r.food}) "
               "MERGE (m)-[i:INCLUDES]->(f) SET i.amount = r.amount", {"rows": inc_rows}))

    eps = [{**e, "started_at": _dt(e["started_at"])} for e in d.get("episodes", [])]
    st.append(("UNWIND $rows AS r MERGE (:Symptom {name: r.symptom})", {"rows": eps}))
    st.append(("UNWIND $rows AS r MERGE (e:SymptomEpisode {id: r.id}) SET e.started_at = r.started_at, "
               "e.severity = r.severity, e.duration_min = r.duration_min, e.note = coalesce(r.note, '') "
               "WITH e, r MATCH (p:Person {id: r.person}), (s:Symptom {name: r.symptom}) "
               "MERGE (p)-[:EXPERIENCED]->(e) MERGE (e)-[:OF_TYPE]->(s)", {"rows": eps}))

    doses = [{**x, "at": _dt(x["at"])} for x in d.get("doses", [])]
    st.append(("UNWIND $rows AS r MERGE (:Medication {name: r.medication})", {"rows": doses}))
    st.append(("UNWIND $rows AS r MATCH (p:Person {id: r.person}), (m:Medication {name: r.medication}) "
               "MERGE (p)-[t:TOOK {at: r.at}]->(m) SET t.dose = r.dose", {"rows": doses}))

    confs = []
    for c in d.get("confounders", []):
        props = {k: v for k, v in c.items() if k not in ("id", "person", "at", "kind")}
        confs.append({"id": c["id"], "person": c["person"], "kind": c["kind"], "at": _dt(c["at"]),
                      "props": props, "value": confounder_value(c["kind"], props)})
    st.append(("UNWIND $rows AS r MERGE (c:Confounder {id: r.id}) SET c.kind = r.kind, c.at = r.at, "
               "c.value = r.value, c += r.props "
               "WITH c, r MATCH (p:Person {id: r.person}) MERGE (p)-[:LOGGED]->(c)", {"rows": confs}))

    plans = [{**p, "started_at": _dt(p["started_at"]), "closed_at": _dt(p.get("closed_at")),
              "stages": p["stages"] if isinstance(p.get("stages"), str) else json.dumps(p.get("stages", [])),
              "breaks": p["breaks"] if isinstance(p.get("breaks"), str) else json.dumps(p.get("breaks", []))}
             for p in d.get("plans", [])]
    st.append(("UNWIND $rows AS r MERGE (:Ingredient {name: r.ingredient})", {"rows": plans}))
    st.append(("UNWIND $rows AS r MERGE (x:EliminationPlan {id: r.id}) SET x.person = r.person, "
               "x.ingredient = r.ingredient, x.symptom = r.symptom, x.phase = r.phase, x.status = r.status, "
               "x.started_at = r.started_at, x.cut_days = r.cut_days, x.stages = r.stages, "
               "x.breaks = r.breaks, x.verdict = r.verdict, x.closed_at = r.closed_at "
               "WITH x, r MATCH (i:Ingredient {name: r.ingredient}) MERGE (x)-[:TARGETS]->(i)",
               {"rows": plans}))

    digests = [{**g, "generated_at": _dt(g["generated_at"]), "week_start": _dt(g["week_start"]),
                "snapshot": g["snapshot"] if isinstance(g["snapshot"], str) else json.dumps(g["snapshot"])}
               for g in d.get("digests", [])]
    st.append(("UNWIND $rows AS r MERGE (g:Digest {id: r.id}) SET g.person = r.person, "
               "g.week_start = r.week_start, g.generated_at = r.generated_at, g.snapshot = r.snapshot",
               {"rows": digests}))
    store.write_many([s for s in st if s[1]["rows"]])


def confounder_value(kind: str, p: dict) -> str:
    if kind == "sleep":
        return f"{p.get('hours')} h, {p.get('quality')}"
    if kind == "stress":
        return f"{p.get('level')}/5" + (f" ({p['note']})" if p.get("note") else "")
    if kind == "menstrual":
        return f"cycle day {p.get('cycle_day')}, {p.get('phase')}"
    if kind == "weather":
        return f"{p.get('temp_c')} °C, swing {p.get('swing_c')} °C"
    if kind == "exercise":
        return f"{p.get('intensity')}, {p.get('duration_min')} min"
    if kind == "activity":
        return str(p.get("activity"))
    return json.dumps(p)


def import_seed(store: Store):
    fd = load_json("food_dictionary.json")
    upsert_dictionary(store, fd["foods"], fd.get("tiers"))
    upsert_rules(store, load_json("interaction_rules.json")["rules"])
    upsert_substitutes(store, load_json("substitutes.json")["substitutes"])
    upsert_diary(store, load_json("seed_diary.json"))


def build(path: str | Path, fresh: bool = True) -> dict:
    """Build (or refresh) a .rl diary from the seed. Returns node / edge counts."""
    from ..engine.computed import recompute_all

    path = Path(path)
    if fresh:
        remove_store(path)
    store = Store(path)
    try:
        import_seed(store)
        recompute_all(store)
        return store.counts()
    finally:
        store.close()
