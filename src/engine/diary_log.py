"""Writing to the diary: meals, episodes, medication, confounders (spec 6.1, 6.3, 6.8).

Logging never requires ingredient-level input. Warnings come only from the personal ranking,
and never block saving.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta

from ..graph.importer import confounder_value, upsert_dictionary, upsert_products
from ..graph.store import Store
from .diary import load
from .queries import iso, jsonable, lookup_product
from .scoring import personal_suspects


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _dt(v) -> datetime:
    if v is None:
        return datetime.now().replace(second=0, microsecond=0)
    return v if isinstance(v, datetime) else datetime.fromisoformat(v)


def _norm_items(foods) -> list[dict]:
    out = []
    for f in foods or []:
        if isinstance(f, str):
            f = {"food": f}
        name = f["food"].strip().lower()
        if name:
            out.append({"food": name, "amount": f.get("amount") or "normal",
                        "ingredients": [i.strip().lower() for i in f.get("ingredients") or [] if i.strip()]})
    return out


# ---------------------------------------------------------------- smart warning (6.3)
def meal_warnings(store: Store, person: str, foods) -> list[dict]:
    d = load(store)
    pid = d.resolve_person(person)
    items = _norm_items(foods)
    ings = {}
    for it in items:
        decomposed = it["ingredients"] or d.foods.get(it["food"]) or []
        for i in decomposed or [it["food"]]:
            ings.setdefault(i, []).append(it["food"])
    warns = []
    sus = personal_suspects(d, pid, top_n=3)
    plans = d.active_plans(pid)
    for ing, via in ings.items():
        hits = [s for s in sus if s["item"] == ing]
        plan = next((p for p in plans if p["ingredient"] == ing), None)
        if not hits and not plan:
            continue
        msg = ""
        if hits:
            h = min(hits, key=lambda s: s["rank"])
            msg = (f"{ing.capitalize()} is currently your #{h['rank']} suspect for {h['symptom']} "
                   f"({h['co_occurrences']} co-occurrences, {h['quiet']} quiet).")
        if plan:
            msg = (f"This breaks your {ing} elimination plan started {plan['started_at']:%d %b}. " + msg).strip()
        slim = [{k: s[k] for k in ("symptom", "rank", "confidence", "co_occurrences", "quiet")} for s in hits]
        warns.append({"ingredient": ing, "via": via, "level": "plan-break" if plan else "suspect",
                      "plan_id": plan["id"] if plan else None, "suspects": slim,
                      "message": msg + " Log anyway?"})
    warns.sort(key=lambda w: (w["level"] != "plan-break", min((x["rank"] for x in w["suspects"]), default=99)))
    return jsonable(warns)


# ---------------------------------------------------------------- writes
def log_meal(store: Store, persons, foods, at=None, meal_type: str | None = None, note: str = "",
             plan_id: str | None = None, plan_stage: int | None = None, recompute: bool = True) -> dict:
    """Save a meal. Warnings are returned, saving is never blocked; plan breaks are recorded."""
    persons = [persons] if isinstance(persons, str) else list(persons)
    d = load(store)
    pids = [d.resolve_person(p) for p in persons]
    at = _dt(at)
    items = _norm_items(foods)
    if not items:
        raise ValueError("a meal needs at least one food")
    new_foods = {it["food"]: it["ingredients"] for it in items if it["ingredients"] and it["food"] not in d.foods}
    if new_foods:
        upsert_dictionary(store, new_foods)
    warnings = {pid: meal_warnings(store, pid, items) for pid in pids}
    mid = _id("m")
    meal_type = meal_type or guess_meal_type(at)
    store.write_many([
        ("CREATE (m:Meal {id: $id, at: $at, meal_type: $t, note: $note, plan_id: $plan_id, plan_stage: $stage})",
         {"id": mid, "at": at, "t": meal_type, "note": note or "", "plan_id": plan_id, "stage": plan_stage}),
        ("UNWIND $rows AS r MERGE (:FoodItem {name: r.food})", {"rows": items}),
        ("UNWIND $rows AS r MATCH (m:Meal {id: $id}), (f:FoodItem {name: r.food}) "
         "CREATE (m)-[:INCLUDES {amount: r.amount}]->(f)", {"rows": items, "id": mid}),
        ("UNWIND $pids AS pid MATCH (p:Person {id: pid}), (m:Meal {id: $id}) "
         "CREATE (p)-[:ATE {portion: $portion, skip: []}]->(m)",
         {"pids": pids, "id": mid, "portion": "shared" if len(pids) > 1 else "solo"}),
    ])
    breaks = []
    for pid, ws in warnings.items():
        for w in ws:
            if w["level"] == "plan-break" and w["plan_id"] != plan_id:
                record_plan_break(store, w["plan_id"], mid, at, w["ingredient"])
                breaks.append({"plan_id": w["plan_id"], "meal_id": mid, "at": iso(at)})
    if recompute:
        _recompute(store)
    return {"saved": True, "meal_id": mid, "at": iso(at), "warnings": [w for ws in warnings.values() for w in ws],
            "plan_breaks_recorded": breaks}


def record_plan_break(store: Store, plan_id: str, meal_id: str, at: datetime, ingredient: str):
    rows = store.run("MATCH (x:EliminationPlan {id: $id}) RETURN x.breaks AS b", {"id": plan_id})
    breaks = json.loads(rows[0]["b"] or "[]") if rows else []
    if not any(b["meal_id"] == meal_id for b in breaks):
        breaks.append({"meal_id": meal_id, "at": iso(at), "ingredient": ingredient})
    store.write("MATCH (x:EliminationPlan {id: $id}) SET x.breaks = $b", {"id": plan_id, "b": json.dumps(breaks)})


def log_episode(store: Store, person: str, symptom: str, started_at=None, severity: int = 3,
                duration_min: int | None = None, note: str = "", recompute: bool = True) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    severity = max(1, min(5, int(severity)))
    eid = _id("e")
    store.write(
        "MERGE (s:Symptom {name: $sym}) WITH s MATCH (p:Person {id: $pid}) "
        "CREATE (p)-[:EXPERIENCED]->(e:SymptomEpisode {id: $id, started_at: $at, severity: $sev, "
        "duration_min: $dur, note: $note})-[:OF_TYPE]->(s)",
        {"sym": symptom.strip().lower(), "pid": pid, "id": eid, "at": _dt(started_at), "sev": severity,
         "dur": duration_min, "note": note or ""})
    if recompute:
        _recompute(store)
    return {"saved": True, "episode_id": eid}


def log_medication(store: Store, person: str, medication: str, at=None, dose: str = "",
                   category: str | None = None, active_ingredient: str | None = None) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    name = medication.strip().lower()
    store.write_many([
        ("MERGE (m:Medication {name: $name}) SET m.category = coalesce(m.category, $cat), "
         "m.active_ingredient = coalesce(m.active_ingredient, $ai)",
         {"name": name, "cat": category, "ai": active_ingredient or name}),
        ("MATCH (p:Person {id: $pid}), (m:Medication {name: $name}) CREATE (p)-[:TOOK {at: $at, dose: $dose}]->(m)",
         {"pid": pid, "name": name, "at": _dt(at), "dose": dose or ""}),
    ])
    _recompute(store)
    return {"saved": True, "medication": name}


CONFOUNDER_KINDS = ("sleep", "stress", "menstrual", "weather", "exercise", "activity")


def log_confounder(store: Store, person: str, kind: str, at=None, **props) -> dict:
    if kind not in CONFOUNDER_KINDS:
        raise ValueError(f"kind must be one of {CONFOUNDER_KINDS}")
    d = load(store)
    pid = d.resolve_person(person)
    if kind == "menstrual" and not d.persons[pid].get("track_menstrual"):
        raise ValueError("cycle tracking is not enabled for this person")
    props = {k: v for k, v in props.items() if v not in (None, "")}
    cid = _id("c")
    store.write("MATCH (p:Person {id: $pid}) CREATE (p)-[:LOGGED]->(c:Confounder {id: $id, kind: $kind, at: $at, "
                "value: $value}) SET c += $props",
                {"pid": pid, "id": cid, "kind": kind, "at": _dt(at), "value": confounder_value(kind, props),
                 "props": props})
    _recompute(store)
    return {"saved": True, "confounder_id": cid}


def last_meal(store: Store, person: str) -> dict | None:
    """Reuse-last-meal shortcut."""
    d = load(store)
    pid = d.resolve_person(person)
    xs = d.exposures(pid)
    if not xs:
        return None
    m = xs[-1].meal
    return {"meal_id": m.id, "at": iso(m.at), "meal_type": m.meal_type, "foods": [f for f, _ in m.foods],
            "eaters": list(m.eaters)}


def _recompute(store: Store):
    from .computed import recompute_all
    recompute_all(store)


# ---------------------------------------------------------------- barcode (6.8)
def lookup_barcode(barcode: str) -> dict:
    """Read-only lookup in the bundled offline table, for the confirm card. Writes nothing."""
    p = lookup_product(barcode.strip())
    if not p:
        return {"found": False, "barcode": barcode,
                "message": "Unknown barcode — enter a name; it will trace at food level."}
    return {"found": True, "barcode": barcode, "food": p["name"], "brand": p["brand"],
            "ingredients": p["ingredients"], "offline": True}


def scan_barcode(store: Store, barcode: str) -> dict:
    p = lookup_product(barcode.strip())
    if not p:
        return {"found": False, "barcode": barcode,
                "message": "Unknown barcode — enter a name; it will trace at food level."}
    upsert_products(store, [p])
    return {"found": True, "barcode": barcode, "food": p["name"], "brand": p["brand"],
            "ingredients": p["ingredients"]}


# ---------------------------------------------------------------- natural language (6.8)
SYMPTOM_WORDS = {
    "bloat": "bloating", "bloated": "bloating", "bloating": "bloating", "gassy": "bloating",
    "rash": "rash", "hives": "rash", "itchy": "rash",
    "diarrhea": "diarrhea", "diarrhoea": "diarrhea", "the runs": "diarrhea",
    "reflux": "reflux", "heartburn": "reflux",
    "headache": "headache", "migraine": "headache",
    "stomach ache": "stomach pain", "stomachache": "stomach pain", "stomach pain": "stomach pain",
    "cramps": "stomach pain",
    "nauseous": "nausea", "nausea": "nausea", "sick to my stomach": "nausea",
    "tired": "fatigue", "exhausted": "fatigue", "fatigue": "fatigue",
}
MEAL_TIMES = {"breakfast": "08:00", "brunch": "10:30", "lunch": "12:30", "dinner": "19:00",
              "supper": "19:00", "snack": "16:00"}
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "noon": 12, "midnight": 0}
STOP = {"a", "an", "some", "the", "my", "of", "had", "ate", "i", "with", "plus", "bowl", "cup", "glass",
        "and", "then", "felt", "got"}


def _parse_time(word: str, after_hour: int | None) -> int | None:
    w = word.strip().lower()
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", w)
    if m:
        h = int(m.group(1)) % 24
        if m.group(3) == "pm" and h < 12:
            h += 12
        elif not m.group(3) and after_hour is not None and h < 12 and h + 12 > after_hour and h <= after_hour:
            h += 12
        return h
    if w in NUM_WORDS:
        h = NUM_WORDS[w]
        if after_hour is not None and h < 12 and h <= after_hour and w not in ("midnight",):
            h += 12
        return h
    return None


def parse_natural(store: Store, text: str, person: str | None = None, now: datetime | None = None) -> dict:
    """Rule-based parser. Returns a draft the user confirms; nothing is saved here."""
    d = load(store)
    pid = d.resolve_person(person)
    now = now or datetime.now()
    t = " " + text.lower().strip().rstrip(".") + " "
    meal_type = next((k for k in MEAL_TIMES if f" {k} " in t or f" {k}," in t), None)
    hh, mm = map(int, MEAL_TIMES.get(meal_type or "", f"{now:%H:%M}").split(":"))
    meal_at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)

    # symptom clause: first symptom word and an optional "by/at/around <time>"
    sym, sym_at, cut = None, None, len(t)
    for w in sorted(SYMPTOM_WORDS, key=len, reverse=True):
        i = t.find(w)
        if i >= 0 and (sym is None or i < cut):
            sym, cut = SYMPTOM_WORDS[w], i
    if sym:
        m = re.search(r"\b(?:by|at|around|after)\s+([0-9:]+\s*(?:am|pm)?|[a-z]+)", t[cut:])
        h = _parse_time(m.group(1), meal_at.hour) if m else None
        if h is not None:
            sym_at = meal_at.replace(hour=h, minute=0)
            if sym_at <= meal_at:
                sym_at += timedelta(days=1)
        else:
            m = re.search(r"(\d+)\s*(?:h|hours?)\s+later", t[cut:])
            sym_at = meal_at + timedelta(hours=int(m.group(1))) if m else meal_at + timedelta(hours=3)

    food_part = t[:cut]
    food_part = re.split(r"\b(?:at|for)\s+(?:" + "|".join(MEAL_TIMES) + r")\b", food_part)[0]
    for k in MEAL_TIMES:
        food_part = food_part.replace(f" {k} ", " ")
    chunks = re.split(r",| and | with | plus | then |;", food_part)
    known = sorted(d.foods, key=len, reverse=True)
    foods = []
    for c in chunks:
        words = [w for w in re.findall(r"[a-z][a-z\-']*", c) if w not in STOP]
        if not words:
            continue
        phrase = " ".join(words)
        match = next((k for k in known if k == phrase), None) or \
            next((k for k in known if re.search(rf"\b{re.escape(k)}\b", phrase)), None)
        name = match or phrase
        foods.append({"food": name, "known": bool(match),
                      "ingredients": d.foods.get(name, []),
                      "note": None if match and d.foods.get(name) else "ingredients not decomposed"})
    draft = {"person": pid, "meal": {"at": iso(meal_at), "meal_type": meal_type or guess_meal_type(meal_at),
                                     "foods": foods} if foods else None,
             "episode": {"symptom": sym, "started_at": iso(sym_at), "severity": 3} if sym else None,
             "source_text": text, "parser": "rule-based (offline)",
             "confirm_required": True}
    if foods:
        draft["warnings"] = meal_warnings(store, pid, [f["food"] for f in foods])
    return draft


def guess_meal_type(at: datetime) -> str:
    h = at.hour
    return "breakfast" if 5 <= h < 11 else "lunch" if 11 <= h < 15 else "dinner" if 17 <= h < 22 else "snack"


def confirm_draft(store: Store, draft: dict) -> dict:
    out = {}
    pid = draft["person"]
    if draft.get("meal") and draft["meal"].get("foods"):
        m = draft["meal"]
        items = [{"food": f["food"], "amount": f.get("amount") or "normal",
                  "ingredients": f.get("ingredients") or []} for f in m["foods"]]
        out["meal"] = log_meal(store, [pid], items, m["at"], m.get("meal_type"),
                               note=draft.get("source_text", ""), recompute=False)
    if draft.get("episode") and draft["episode"].get("symptom"):
        e = draft["episode"]
        out["episode"] = log_episode(store, pid, e["symptom"], e["started_at"], e.get("severity", 3),
                                     recompute=False)
    _recompute(store)
    return out
