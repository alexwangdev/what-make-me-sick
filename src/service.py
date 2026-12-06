"""One query layer shared by the web API, the MCP server and the CLI.

Tool names here are the names used everywhere (spec section 8).
"""
from __future__ import annotations

import functools
import os
import threading
from pathlib import Path

from .engine import advice, computed, diary_log, queries
from .engine.diary import load
from .graph.importer import build
from .graph.store import Store, copy_store
from .planner import digest as _digest
from .planner import export as _export
from .planner import planner as _planner
from .planner import share as _share
from .planner import trends as _trends

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = Path(os.environ.get("MYSICK_DB", ROOT / "mysick.rl"))


def _with_cypher(fn):
    """Attach the Cypher statements that produced an answer (provenance for every query tool)."""
    @functools.wraps(fn)
    def inner(self, *a, **kw):
        self._fresh()
        with self.store.recording() as rec:
            out = fn(self, *a, **kw)
        if isinstance(out, dict):
            out["cypher"] = list(rec)
        return out
    return inner


class Service:
    def __init__(self, path: str | Path = DEFAULT_DB, read_only: bool = False):
        self.home_path = Path(path)
        if not self.home_path.exists() and not read_only:
            build(self.home_path)
        self.store = Store(self.home_path, read_only=read_only)
        self.viewing_import: str | None = None
        self._lock = threading.RLock()

    def _fresh(self):
        """Read-only view of a directory-layout diary another process writes to: see its latest commits."""
        if self.store.read_only and self.store.is_directory:
            self.store.refresh()

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        self._fresh()
        d = load(self.store)
        return {"path": self.store.path, "read_only": self.store.read_only,
                "viewing_import": self.viewing_import,
                "persons": [{"id": k, "name": v["name"], "role": v["role"],
                             "track_menstrual": v.get("track_menstrual")} for k, v in d.persons.items()],
                "symptoms": d.symptoms, "foods": sorted(d.foods), "diary_end": queries.iso(d.end),
                "counts": self.store.counts()}

    # ------------------------------------------------------------ the nine queries
    @_with_cypher
    def explain_episode(self, episode_id: str):
        return queries.explain_episode(self.store, episode_id)

    @_with_cypher
    def trace_graph(self, episode_id: str):
        return queries.trace_subgraph(self.store, episode_id)

    @_with_cypher
    def check_meal(self, meal_id: str, symptom: str | None = None, person: str | None = None):
        return queries.check_meal(self.store, meal_id, symptom, person)

    @_with_cypher
    def top_suspects(self, person: str | None = None, symptom: str | None = None):
        return queries.top_suspects(self.store, person, symptom)

    @_with_cypher
    def elimination_check(self, ingredient: str, since: str, person: str | None = None, symptom: str | None = None):
        return queries.elimination_check(self.store, ingredient, since, person, symptom)

    @_with_cypher
    def safe_history(self, item: str, person: str | None = None, symptom: str | None = None):
        return queries.safe_history(self.store, item, person, symptom)

    @_with_cypher
    def household_compare(self, meal_id: str | None = None, ingredient: str | None = None,
                          start: str | None = None, end: str | None = None):
        return queries.household_compare(self.store, meal_id, ingredient, start, end)

    @_with_cypher
    def interaction_check(self, person: str | None = None, episode_id: str | None = None,
                          medication: str | None = None, meal_id: str | None = None, ingredient: str | None = None):
        return queries.interaction_check(self.store, person, episode_id, meal_id, medication, ingredient)

    @_with_cypher
    def safe_substitutes(self, ingredient: str, person: str | None = None):
        return advice.safe_substitutes(self.store, ingredient, person)

    def add_substitute(self, src: str, dst: str, note: str = ""):
        r = advice.add_substitute(self.store, src, dst, note)
        computed.recompute_all(self.store)
        return r

    @_with_cypher
    def tomorrow_risk(self, person: str | None = None, day: str | None = None):
        return advice.tomorrow_risk(self.store, person, day)

    @_with_cypher
    def trends(self, person: str | None = None, symptom: str | None = None):
        return _trends.trends(self.store, person, symptom)

    @_with_cypher
    def forward_check(self, item: str, person: str | None = None):
        return queries.forward_check(self.store, item, person)

    @_with_cypher
    def cross_symptom(self, person: str | None = None):
        return queries.cross_symptom(self.store, person)

    def run_cypher(self, cypher: str, params: dict | None = None):
        return queries.run_cypher(self.store, cypher, params)

    def cypher_examples(self):
        return {"examples": queries.CYPHER_EXAMPLES, "row_cap": queries.CYPHER_ROW_CAP}

    # ------------------------------------------------------------ planner / digest / export / merge
    def plan_status(self, person: str | None = None, plan_id: str | None = None):
        return _planner.plan_status(self.store, person, plan_id)

    def plan_suggest(self, person: str | None = None):
        return _planner.suggest(self.store, person)

    def plan_create(self, ingredient: str, person: str | None = None, symptom: str | None = None,
                    start: str | None = None, cut_days: int = 14):
        return _planner.create_plan(self.store, ingredient, person, symptom, start, cut_days)

    def plan_log_stage(self, plan_id: str, stage: int, at: str | None = None):
        return _planner.log_stage(self.store, plan_id, stage, at)

    def plan_close(self, plan_id: str):
        return _planner.close_plan(self.store, plan_id)

    def weekly_digest(self, person: str | None = None, week_start: str | None = None):
        return _digest.weekly_digest(self.store, person, week_start, save=not self.store.read_only)

    def doctor_export(self, person: str | None = None, fmt: str = "html", anonymous: bool = False):
        return _export.doctor_export(self.store, person, fmt, anonymous=anonymous)

    def merge_diary(self, source_path: str):
        return _share.merge_diary(self.store, source_path)

    def export_diary(self, out_path: str):
        return _share.export_rl(self.store, out_path)

    def export_snapshot(self, out_path: str | None = None):
        from .planner import snapshot
        return snapshot.write_snapshot(self.store, out_path) if out_path else snapshot.export_snapshot(self.store)

    # ------------------------------------------------------------ logging
    def meal_warnings(self, person: str, foods):
        return diary_log.meal_warnings(self.store, person, foods)

    def log_meal(self, persons, foods, at=None, meal_type=None, note=""):
        return diary_log.log_meal(self.store, persons, foods, at, meal_type, note)

    def log_episode(self, person, symptom, started_at=None, severity=3, duration_min=None, note=""):
        return diary_log.log_episode(self.store, person, symptom, started_at, severity, duration_min, note)

    def feel_sick(self, person, symptom, severity=3, started_at=None, note=""):
        """'I feel sick': create an episode and immediately run the single-episode trace."""
        r = diary_log.log_episode(self.store, person, symptom, started_at, severity, None, note)
        return {"episode_id": r["episode_id"], "trace": self.explain_episode(r["episode_id"])}

    def log_medication(self, person, medication, at=None, dose="", category=None, active_ingredient=None):
        return diary_log.log_medication(self.store, person, medication, at, dose, category, active_ingredient)

    def log_confounder(self, person, kind, at=None, **props):
        return diary_log.log_confounder(self.store, person, kind, at, **props)

    def last_meal(self, person):
        return diary_log.last_meal(self.store, person)

    def parse_natural(self, text, person=None):
        return diary_log.parse_natural(self.store, text, person)

    def confirm_draft(self, draft):
        return diary_log.confirm_draft(self.store, draft)

    def scan_barcode(self, barcode):
        return diary_log.scan_barcode(self.store, barcode)

    def lookup_barcode(self, barcode):
        return diary_log.lookup_barcode(barcode)

    def photo_draft(self, image=None, media_type="image/jpeg", person=None, at=None, recogniser=None):
        from .engine.photo import photo_draft
        return photo_draft(self.store, image, media_type, person, at, recogniser)

    def photo_status(self):
        from .engine.photo import PRIVACY_NOTE, vision_available
        return {"vision": vision_available(), "privacy": PRIVACY_NOTE}

    # ------------------------------------------------------------ timeline
    def timeline(self, person: str | None = None) -> dict:
        self._fresh()
        d = load(self.store)
        pid = d.resolve_person(person) if person else None
        days: dict[str, list] = {}

        def add(at, entry):
            days.setdefault(at.strftime("%Y-%m-%d"), []).append({"at": queries.iso(at), **entry})

        for m in d.meals:
            if pid and pid not in m.eaters:
                continue
            add(m.at, {"type": "meal", "id": m.id, "label": m.note or m.meal_type, "meal_type": m.meal_type,
                       "foods": [f for f, _ in m.foods], "people": [d.name(p) for p in m.eaters],
                       "undecomposed": [f for f, _ in m.foods if not d.foods.get(f)],
                       "plan_stage": m.plan_stage})
        for e in d.episodes:
            if pid and e.person != pid:
                continue
            add(e.at, {"type": "episode", "id": e.id, "symptom": e.symptom, "severity": e.severity,
                       "people": [d.name(e.person)], "note": e.note})
        for x in d.doses:
            if pid and x.person != pid:
                continue
            add(x.at, {"type": "medication", "medication": x.medication, "dose": x.dose, "people": [d.name(x.person)]})
        for c in d.confounders:
            if pid and c["person"] != pid:
                continue
            add(c["at"], {"type": "confounder", "kind": c["kind"], "value": c.get("value"),
                          "people": [d.name(c["person"])]})
        out = [{"day": k, "entries": sorted(v, key=lambda e: e["at"])} for k, v in sorted(days.items(), reverse=True)]
        return {"person": pid, "days": out}

    # ------------------------------------------------------------ file handling (6.9)
    def recompute(self):
        return computed.recompute_all(self.store)

    def delete_computed(self):
        return computed.delete_computed(self.store)

    def open_import(self, path: str) -> dict:
        """Open another .rl file read-only (e.g. one a family member sent)."""
        with self._lock:
            new = Store(path, read_only=True)
            self.store.close()
            self.store = new
            self.viewing_import = str(path)
        return self.status()

    def adopt_import(self) -> dict:
        """Make the imported file the home diary (the old one is kept as a .bak)."""
        with self._lock:
            if not self.viewing_import:
                raise ValueError("no imported diary is open")
            src = self.viewing_import
            self.store.close()
            if self.home_path.exists():
                copy_store(self.home_path, str(self.home_path) + ".bak")
            copy_store(src, self.home_path)
            self.store = Store(self.home_path)
            self.viewing_import = None
            computed.recompute_all(self.store)
        return self.status()

    def close_import(self) -> dict:
        with self._lock:
            self.store.close()
            self.store = Store(self.home_path)
            self.viewing_import = None
        return self.status()

    def close(self):
        self.store.close()
