"""Share and merge (spec 6.9): dump a diary, export a .rl copy, merge two diaries."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..engine.computed import delete_computed, recompute_all
from ..engine.diary import load
from ..engine.queries import iso
from ..graph.importer import upsert_diary
from ..graph.store import Store, remove_store


def _tiers(d) -> dict:
    out: dict = {}
    for (f, i), a in d.tiers.items():
        out.setdefault(f, {})[i] = a
    return out


def dump(store: Store) -> dict:
    """The raw diary (no computed edges) in seed format, including dictionary and rules."""
    d = load(store)
    products = store.run("MATCH (f:FoodItem)-[:SAME_AS_PRODUCT]->(p:Product) "
                         "RETURN p.barcode AS barcode, p.name AS name, p.brand AS brand")
    for p in products:
        p["ingredients"] = d.foods.get(p["name"], [])
    digests = store.run("MATCH (g:Digest) RETURN g.id AS id, g.person AS person, g.week_start AS week_start, "
                        "g.generated_at AS generated_at, g.snapshot AS snapshot")
    return json.loads(json.dumps({
        "persons": [{"id": k, **{x: v.get(x) for x in ("name", "role", "track_menstrual")}}
                    for k, v in d.persons.items()],
        "symptoms": d.symptoms,
        "foods": {f: i for f, i in d.foods.items()},
        "tiers": _tiers(d),
        "substitutes": store.run("MATCH (a:Ingredient)-[s:SUBSTITUTES]->(b:Ingredient) "
                                 "RETURN a.name AS from, b.name AS to, s.note AS note, s.source AS source "
                                 "ORDER BY from, to", record=False),
        "rules": d.rules,
        "products": products,
        "medications": [r for r in store.run(
            "MATCH (m:Medication) RETURN m.name AS name, m.category AS category, "
            "m.active_ingredient AS active_ingredient ORDER BY m.name")],
        "meals": [{"id": m.id, "at": iso(m.at), "meal_type": m.meal_type, "note": m.note,
                   "plan_id": m.plan_id, "plan_stage": m.plan_stage,
                   "eaters": [{"person": p, "portion": v.get("portion"), "skip": v.get("skip") or []}
                              for p, v in m.eaters.items()],
                   "items": [{"food": f, "amount": a} for f, a in m.foods]} for m in d.meals],
        "episodes": [{"id": e.id, "person": e.person, "symptom": e.symptom, "started_at": iso(e.at),
                      "severity": e.severity, "duration_min": e.duration_min, "note": e.note} for e in d.episodes],
        "doses": [{"person": x.person, "medication": x.medication, "at": iso(x.at), "dose": x.dose}
                  for x in d.doses],
        "confounders": [{k: (iso(v) if isinstance(v, datetime) else v) for k, v in c.items() if k != "value"}
                        for c in d.confounders],
        "plans": [{**{k: (iso(v) if isinstance(v, datetime) else v) for k, v in p.items()}} for p in d.plans],
        "digests": [{k: (iso(v) if isinstance(v, datetime) else v) for k, v in g.items()} for g in digests],
    }, default=str))


def export_rl(store: Store, out_path: str | Path) -> dict:
    """Write a clean copy of the diary to a new .rl file (raw diary; computed edges rebuilt)."""
    out_path = Path(out_path)
    remove_store(out_path)
    target = Store(out_path)
    try:
        upsert_diary(target, dump(store))
        recompute_all(target)
        return {"path": str(out_path), **target.counts()}
    finally:
        target.close()


def _meal_sig(m: dict) -> tuple:
    return (tuple(sorted(i["food"] for i in m["items"])), tuple(sorted(e["person"] for e in m["eaters"])))


def merge_diary(store: Store, source_path: str | Path) -> dict:
    """Merge another diary file into this one.

    Persons, symptoms, ingredients and dictionary nodes deduplicate by name. Both sets of meals
    and episodes are kept. A source meal at the same timestamp as a target meal for the same
    person(s) but with different contents is a conflict: it is reported, not imported, and
    the target is never overwritten. Computed edges are deleted and recomputed afterwards.
    """
    src_store = Store(source_path, read_only=True)
    try:
        src = dump(src_store)
    finally:
        src_store.close()
    tgt = dump(store)

    # persons by name
    by_name = {p["name"].lower(): p["id"] for p in tgt["persons"] if p.get("name")}
    tgt_ids = {p["id"] for p in tgt["persons"]}
    pmap, new_persons = {}, []
    for p in src["persons"]:
        key = (p.get("name") or "").lower()
        if key in by_name:
            pmap[p["id"]] = by_name[key]
        else:
            nid = p["id"] if p["id"] not in tgt_ids else f"{p['id']}-merged"
            pmap[p["id"]] = nid
            new_persons.append({**p, "id": nid})

    tmeals = {m["id"]: m for m in tgt["meals"]}
    tslots = {}
    for m in tgt["meals"]:
        for e in m["eaters"]:
            tslots.setdefault((e["person"], m["at"]), []).append(m)
    add_meals, dup_meals, conflicts = [], 0, []
    for m in src["meals"]:
        m = {**m, "eaters": [{**e, "person": pmap[e["person"]]} for e in m["eaters"]]}
        same = tmeals.get(m["id"])
        if same and same["at"] == m["at"] and _meal_sig(same) == _meal_sig(m):
            dup_meals += 1
            continue
        clash = None
        for e in m["eaters"]:
            for t in tslots.get((e["person"], m["at"]), []):
                if _meal_sig(t)[0] != _meal_sig(m)[0]:
                    clash = t
                elif t["id"] != m["id"]:
                    clash = clash or "dup"
        if clash == "dup":
            dup_meals += 1
            continue
        if clash:
            conflicts.append({"at": m["at"], "person": [e["person"] for e in m["eaters"]],
                              "target_meal": clash["id"], "target_foods": [i["food"] for i in clash["items"]],
                              "source_meal": m["id"], "source_foods": [i["food"] for i in m["items"]],
                              "resolution": "kept target; source meal not imported — resolve by hand"})
            continue
        if same:  # id collision with a different meal
            m["id"] = f"{m['id']}-merged"
        add_meals.append(m)

    tep = {(e["person"], e["symptom"], e["started_at"]) for e in tgt["episodes"]}
    teids = {e["id"] for e in tgt["episodes"]}
    add_eps = []
    for e in src["episodes"]:
        e = {**e, "person": pmap[e["person"]]}
        if (e["person"], e["symptom"], e["started_at"]) in tep:
            continue
        if e["id"] in teids:
            e["id"] = f"{e['id']}-merged"
        add_eps.append(e)
    tconf = {(c["person"], c["kind"], c["at"]) for c in tgt["confounders"]}
    add_conf = []
    for c in src["confounders"]:
        c = {**c, "person": pmap[c["person"]]}
        if (c["person"], c["kind"], c["at"]) not in tconf:
            if any(c["id"] == x["id"] for x in tgt["confounders"]):
                c["id"] = f"{c['id']}-merged"
            add_conf.append(c)
    doses = [{**x, "person": pmap[x["person"]]} for x in src["doses"]]
    tplans = {p["id"] for p in tgt["plans"]}
    plans = [{**p, "person": pmap[p["person"]]} for p in src["plans"] if p["id"] not in tplans]

    before = store.counts()
    upsert_diary(store, {
        "foods": src["foods"], "rules": src["rules"], "products": src["products"],
        "persons": new_persons, "symptoms": src["symptoms"], "medications": src["medications"],
        "meals": add_meals, "episodes": add_eps, "doses": doses, "confounders": add_conf, "plans": plans,
    })
    delete_computed(store)
    recompute_all(store)
    after = store.counts()
    return {
        "source": str(source_path),
        "persons": {"matched_by_name": len(pmap) - len(new_persons), "added": [p["name"] for p in new_persons]},
        "meals": {"added": len(add_meals), "already_present": dup_meals, "conflicts": len(conflicts)},
        "episodes_added": len(add_eps), "confounders_added": len(add_conf),
        "conflicts": conflicts,
        "dictionary": {"food_items": [before["nodes"].get("FoodItem", 0), after["nodes"].get("FoodItem", 0)],
                       "ingredients": [before["nodes"].get("Ingredient", 0), after["nodes"].get("Ingredient", 0)]},
        "recomputed": True,
    }
