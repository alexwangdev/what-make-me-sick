"""MCP server: the same query layer as the UI, exposed as agent tools (spec section 8).

Run:  python -m src.mcp.server [--db mysick.rl]
relate-db locks the .rl file exclusively while a writer has it open. If the web UI is running,
the server routes every tool through the UI's local API (127.0.0.1) instead; same results.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from typing import Optional

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from ..remote import RemoteService, is_locked
from ..service import DEFAULT_DB, Service

mcp = FastMCP("what-made-me-sick")
_svc: Service | None = None


def svc() -> Service:
    global _svc
    if _svc is None:
        path = os.environ.get("MYSICK_DB", str(DEFAULT_DB))
        # 1. open the diary ourselves; 2. a directory-layout store also allows read-only readers
        # beside a running writer; 3. otherwise the UI holds the exclusive lock -> use its local API.
        for ro in (False, True):
            try:
                _svc = Service(path, read_only=ro)
                return _svc
            except Exception as e:
                if not is_locked(e):
                    raise
        _svc = RemoteService()  # raises a RuntimeError that says what to do if nothing answers
    return _svc


def _j(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)


@mcp.tool()
def explain_episode(episode_id: str) -> str:
    """Single-episode backward trace: who did this one? Ranked candidates grouped by meal, plus separate
    confounder, medication and drug-food interaction panels (never mixed into the food ranking)."""
    return _j(svc().explain_episode(episode_id))


@mcp.tool()
def check_meal(meal_id: str, symptom: Optional[str] = None, person: Optional[str] = None) -> str:
    """Meal verdict: was this meal the culprit? Returns strong match / partial match / no supporting
    evidence / insufficient data, the meal's suspect ingredients and first-time faces."""
    return _j(svc().check_meal(meal_id, symptom, person))


@mcp.tool()
def top_suspects(person: Optional[str] = None, symptom: Optional[str] = None) -> str:
    """Long-term suspect ranking per symptom for one person, with co-occurrences, quiet exposures,
    lift and confidence. Symptoms with fewer than 3 episodes are labelled insufficient data."""
    return _j(svc().top_suspects(person, symptom))


@mcp.tool()
def elimination_check(ingredient: str, since: str, person: Optional[str] = None,
                      symptom: Optional[str] = None) -> str:
    """Did cutting an ingredient help? Compares episode rates before/after `since` (ISO date) over equal
    periods and verifies zero intake from the diary itself; names the date of any break."""
    return _j(svc().elimination_check(ingredient, since, person, symptom))


@mcp.tool()
def safe_history(item: str, person: Optional[str] = None, symptom: Optional[str] = None) -> str:
    """Every appearance of a food or ingredient and whether an episode followed within 72 h."""
    return _j(svc().safe_history(item, person, symptom))


@mcp.tool()
def household_compare(meal_id: Optional[str] = None, ingredient: Optional[str] = None,
                      start: Optional[str] = None, end: Optional[str] = None) -> str:
    """Same exposure, different people: side-by-side outcomes and personal scores (never pooled)."""
    return _j(svc().household_compare(meal_id, ingredient, start, end))


@mcp.tool()
def interaction_check(episode_id: Optional[str] = None, medication: Optional[str] = None,
                      person: Optional[str] = None, ingredient: Optional[str] = None) -> str:
    """Live drug-food interaction pairs (illustrative rule set) for an episode window, a medication,
    or the whole diary of a person."""
    return _j(svc().interaction_check(person, episode_id, medication, None, ingredient))


@mcp.tool()
def forward_check(item: str, person: Optional[str] = None) -> str:
    """Before eating: has this food / ingredient / barcode hurt this person before? Uses only their own
    ranking, safe history, live medication interactions and active elimination plans. Never says safe."""
    return _j(svc().forward_check(item, person))


@mcp.tool()
def cross_symptom(person: Optional[str] = None) -> str:
    """Ingredients suspected for two or more symptoms, and symptom pairs that co-occur within 24 h."""
    return _j(svc().cross_symptom(person))


@mcp.tool()
def plan_status(person: Optional[str] = None, plan_id: Optional[str] = None) -> str:
    """Elimination / reintroduction plans: phase, breaks found in the diary, re-challenge stages, verdicts."""
    return _j(svc().plan_status(person, plan_id))


@mcp.tool()
def weekly_digest(person: Optional[str] = None) -> str:
    """Weekly digest: suspects that moved (with the new evidence), new faces, and what to watch next week."""
    return _j(svc().weekly_digest(person))


@mcp.tool()
def doctor_export(person: Optional[str] = None, fmt: str = "html", anonymous: bool = False) -> str:
    """One-page doctor summary generated locally. fmt=html returns the HTML; fmt=pdf returns base64 PDF."""
    out = svc().doctor_export(person, fmt, anonymous)
    return base64.b64encode(out).decode() if fmt == "pdf" else out


@mcp.tool()
def merge_diary(source_path: str) -> str:
    """Merge another .rl diary into this one: dedupe by name, keep both meal sets, report conflicts,
    recompute computed edges."""
    return _j(svc().merge_diary(source_path))


@mcp.tool()
def safe_substitutes(ingredient: str, person: Optional[str] = None) -> str:
    """What to eat instead of a suspect: SUBSTITUTES edges, each swap checked against this person's own
    safe history, suspect ranking, active elimination plans and interaction rules. Suspects are excluded
    with the reason; never-eaten swaps are labelled 'no personal history'."""
    return _j(svc().safe_substitutes(ingredient, person))


@mcp.tool()
def tomorrow_risk(person: Optional[str] = None, day: Optional[str] = None) -> str:
    """Tomorrow heads-up: today's meals against the person's own suspect ranking, high / medium / low per
    symptom (dose applied). Symptoms with too little history say so. Not a medical prediction."""
    return _j(svc().tomorrow_risk(person, day))


@mcp.tool()
def trends(person: Optional[str] = None, symptom: Optional[str] = None) -> str:
    """Severity over time per symptom, a per-day heatmap, and elimination-plan phases for shading."""
    return _j(svc().trends(person, symptom))


@mcp.tool()
def run_cypher(cypher: str, params_json: Optional[str] = None) -> str:
    """Run a read-only Cypher query against the diary graph (Person, Meal, FoodItem, Ingredient,
    SymptomEpisode, Symptom, Medication, Confounder, InteractionRule; computed SUSPECT_FOR, CO_SUSPECT,
    CO_OCCURS, INTERACTS_WITH). Write clauses are refused; at most 200 rows are returned.
    Every other tool's answer carries the Cypher it ran in its `cypher` field."""
    return _j(svc().run_cypher(cypher, json.loads(params_json) if params_json else None))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    a = ap.parse_args()
    if a.db:
        os.environ["MYSICK_DB"] = a.db
    mcp.run()


if __name__ == "__main__":
    main()
