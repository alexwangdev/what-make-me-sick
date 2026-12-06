"""Read the raw diary out of the graph into an in-memory snapshot.

The snapshot is built from a handful of graph traversals (Person-ATE-Meal-INCLUDES-FoodItem-
HAS_INGREDIENT-Ingredient, Person-EXPERIENCED-Episode-OF_TYPE-Symptom, ...) and cached on the
store's write version, so scoring many items is cheap. Computed edges are never read here:
all scores derive from raw diary edges only.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from . import windows as W
from ..graph.store import Store


@dataclass
class Meal:
    id: str
    at: datetime
    meal_type: str
    note: str
    eaters: dict  # person id -> {"portion", "skip"}
    foods: list  # [(food name, amount)]
    plan_id: str | None = None
    plan_stage: int | None = None


@dataclass
class Exposure:
    """One person eating one meal: the items they were exposed to."""
    meal: Meal
    person: str
    items: dict  # item name -> list of food names it came through
    dose: dict = field(default_factory=dict)  # item name -> dose factor (largest via any food)

    @property
    def at(self):
        return self.meal.at


@dataclass
class Episode:
    id: str
    person: str
    symptom: str
    at: datetime
    severity: int
    duration_min: int
    note: str


@dataclass
class Dose:
    person: str
    medication: str
    category: str
    active_ingredient: str
    at: datetime
    dose: str


@dataclass
class Diary:
    persons: dict
    meals: list
    episodes: list
    doses: list
    confounders: list
    rules: list
    plans: list
    foods: dict  # food -> [ingredients]
    symptoms: list
    tiers: dict = field(default_factory=dict)  # (food, ingredient) -> amount tier on HAS_INGREDIENT
    item_kind: dict = field(default_factory=dict)  # item -> "ingredient" | "food"
    cache: dict = field(default_factory=dict)

    def __post_init__(self):
        self.meals.sort(key=lambda m: m.at)
        self.episodes.sort(key=lambda e: e.at)
        self.doses.sort(key=lambda d: d.at)
        self.confounders.sort(key=lambda c: c["at"])
        self._exposures = {}
        for m in self.meals:
            for pid, ate in m.eaters.items():
                items, dose = {}, {}
                for food, amt in m.foods:
                    if food in (ate.get("skip") or []):
                        continue
                    ings = self.foods.get(food) or []
                    if ings:
                        for i in ings:
                            items.setdefault(i, []).append(food)
                            self.item_kind[i] = "ingredient"
                            f = W.dose_factor(amt, self.tiers.get((food, i)))
                            dose[i] = max(dose.get(i, 0.0), f)
                    else:
                        items.setdefault(food, []).append(food)
                        self.item_kind.setdefault(food, "food")
                        dose[food] = max(dose.get(food, 0.0), W.dose_factor(amt))
                self._exposures.setdefault(pid, []).append(Exposure(m, pid, items, dose))
        stamps = ([m.at for m in self.meals] + [e.at for e in self.episodes] + [d.at for d in self.doses]
                  + [c["at"] for c in self.confounders])
        self.end = max(stamps) if stamps else datetime.now()

    # ------------------------------------------------------------ accessors
    def exposures(self, pid: str) -> list[Exposure]:
        return self._exposures.get(pid, [])

    def person_episodes(self, pid: str, symptom: str | None = None) -> list[Episode]:
        return [e for e in self.episodes if e.person == pid and (symptom is None or e.symptom == symptom)]

    def person_doses(self, pid: str) -> list[Dose]:
        return [d for d in self.doses if d.person == pid]

    def person_confounders(self, pid: str) -> list[dict]:
        return [c for c in self.confounders if c["person"] == pid]

    def meal(self, mid: str) -> Meal | None:
        return next((m for m in self.meals if m.id == mid), None)

    def episode(self, eid: str) -> Episode | None:
        return next((e for e in self.episodes if e.id == eid), None)

    def person_symptoms(self, pid: str) -> list[str]:
        return sorted({e.symptom for e in self.person_episodes(pid)})

    def resolve_person(self, ref: str | None) -> str:
        if ref is None:
            return next((p for p, v in self.persons.items() if v.get("role") == "primary"),
                        next(iter(self.persons)))
        if ref in self.persons:
            return ref
        for pid, p in self.persons.items():
            if (p.get("name") or "").lower() == str(ref).lower():
                return pid
        raise KeyError(f"unknown person: {ref}")

    def name(self, pid: str) -> str:
        return self.persons.get(pid, {}).get("name") or pid

    def active_plans(self, pid: str | None = None) -> list[dict]:
        return [p for p in self.plans if p["status"] == "active" and (pid is None or p["person"] == pid)]

    def truncated(self, cutoff: datetime) -> "Diary":
        """The diary as it stood at `cutoff` (used by the weekly digest)."""
        return Diary(
            persons=self.persons,
            meals=[m for m in self.meals if m.at <= cutoff],
            episodes=[e for e in self.episodes if e.at <= cutoff],
            doses=[d for d in self.doses if d.at <= cutoff],
            confounders=[c for c in self.confounders if c["at"] <= cutoff],
            rules=self.rules, plans=[p for p in self.plans if p["started_at"] <= cutoff],
            foods=self.foods, symptoms=self.symptoms,
        )


_CACHE: dict = {}


def load(store: Store) -> Diary:
    key = (store.token, store.version)
    if store.read_only:
        # another process may be writing (directory-layout stores admit read-only readers beside a
        # writer), so our own write counter is not enough: fingerprint the graph instead.
        fp = store.run("MATCH (n) WITH count(n) AS n MATCH ()-[r]->() RETURN n, count(r) AS r", record=False)
        key += (fp[0]["n"], fp[0]["r"]) if fp else ()
    if key in _CACHE:
        return _CACHE[key]

    def _run(q, p=None):  # snapshot loads are not part of an answer's Cypher provenance
        return store.run(q, p, record=False)
    persons = {r["id"]: r for r in _run(
        "MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.role AS role, "
        "p.track_menstrual AS track_menstrual ORDER BY p.id")}
    foods, tiers = {}, {}
    for r in _run("MATCH (f:FoodItem) OPTIONAL MATCH (f)-[h:HAS_INGREDIENT]->(i:Ingredient) "
                  "RETURN f.name AS f, collect(i.name) AS ings, "
                  "collect(CASE WHEN h.amount IS NULL OR h.amount = 'normal' THEN NULL "
                  "ELSE [i.name, h.amount] END) AS tiers"):
        foods[r["f"]] = sorted(x for x in r["ings"] if x)
        for t in r["tiers"]:
            if t:
                tiers[(r["f"], t[0])] = t[1]
    meals = {}
    for r in _run("MATCH (m:Meal) RETURN m.id AS id, m.at AS at, m.meal_type AS t, m.note AS note, "
                       "m.plan_id AS plan_id, m.plan_stage AS plan_stage"):
        meals[r["id"]] = Meal(r["id"], r["at"], r["t"], r["note"] or "", {}, [], r["plan_id"], r["plan_stage"])
    for r in _run("MATCH (p:Person)-[a:ATE]->(m:Meal) RETURN p.id AS p, m.id AS m, "
                       "a.portion AS portion, a.skip AS skip"):
        if r["m"] in meals:
            meals[r["m"]].eaters[r["p"]] = {"portion": r["portion"], "skip": r["skip"] or []}
    for r in _run("MATCH (m:Meal)-[i:INCLUDES]->(f:FoodItem) RETURN m.id AS m, f.name AS f, "
                       "i.amount AS amount ORDER BY f"):
        if r["m"] in meals:
            meals[r["m"]].foods.append((r["f"], r["amount"]))
    episodes = [Episode(r["id"], r["p"], r["s"], r["at"], r["sev"], r["dur"], r["note"] or "")
                for r in _run(
                    "MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(s:Symptom) "
                    "RETURN e.id AS id, p.id AS p, s.name AS s, e.started_at AS at, e.severity AS sev, "
                    "e.duration_min AS dur, e.note AS note")]
    doses = [Dose(r["p"], r["m"], r["cat"], r["ai"], r["at"], r["dose"]) for r in _run(
        "MATCH (p:Person)-[t:TOOK]->(m:Medication) RETURN p.id AS p, m.name AS m, m.category AS cat, "
        "m.active_ingredient AS ai, t.at AS at, t.dose AS dose")]
    confs = []
    for r in _run("MATCH (p:Person)-[:LOGGED]->(c:Confounder) RETURN p.id AS p, properties(c) AS c"):
        c = dict(r["c"])
        c["person"] = r["p"]
        confs.append(c)
    rules = [r["x"] for r in _run("MATCH (x:InteractionRule) RETURN properties(x) AS x ORDER BY x.id")]
    plans = []
    for r in _run("MATCH (x:EliminationPlan) RETURN properties(x) AS x ORDER BY x.started_at"):
        p = dict(r["x"])
        p["stages"] = json.loads(p.get("stages") or "[]")
        p["breaks"] = json.loads(p.get("breaks") or "[]")
        plans.append(p)
    symptoms = sorted(r["n"] for r in _run("MATCH (s:Symptom) RETURN s.name AS n"))
    d = Diary(persons, list(meals.values()), episodes, doses, confs, rules, plans, foods, symptoms, tiers)
    if len(_CACHE) > 16:
        _CACHE.clear()
    _CACHE[key] = d
    return d
