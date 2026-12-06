"""Local FastAPI backend: diary writes, the section-5 queries, generators, and the static web UI.

Run:  python -m src.api   (http://127.0.0.1:8000)   — no network access needed.
"""
from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..service import ROOT, Service

app = FastAPI(title="What Made Me Sick", version="2.0")
_svc: Service | None = None
UPLOADS = Path(tempfile.gettempdir()) / "whatmademesick-uploads"


def svc() -> Service:
    global _svc
    if _svc is None:
        _svc = Service(os.environ.get("MYSICK_DB", ROOT / "mysick.rl"))
    return _svc


def set_service(s: Service):
    global _svc
    _svc = s


@app.exception_handler(KeyError)
async def _not_found(_req, exc):
    return JSONResponse({"error": f"not found: {exc.args[0] if exc.args else exc}"}, status_code=404)


@app.exception_handler(ValueError)
async def _bad(_req, exc):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(PermissionError)
async def _ro(_req, exc):
    return JSONResponse({"error": str(exc)}, status_code=409)


# ------------------------------------------------------------------ reads
@app.get("/api/status")
def status():
    return svc().status()


@app.get("/api/timeline")
def timeline(person: str | None = None):
    return svc().timeline(person)


@app.get("/api/episodes/{episode_id}/trace")
def trace(episode_id: str):
    return svc().explain_episode(episode_id)


@app.get("/api/episodes/{episode_id}/graph")
def trace_graph(episode_id: str):
    return svc().trace_graph(episode_id)


@app.get("/api/meals/{meal_id}/check")
def check_meal(meal_id: str, symptom: str | None = None, person: str | None = None):
    return svc().check_meal(meal_id, symptom or None, person or None)


@app.get("/api/ranking")
def ranking(person: str | None = None, symptom: str | None = None):
    return svc().top_suspects(person, symptom or None)


@app.get("/api/elimination")
def elimination(ingredient: str, since: str, person: str | None = None, symptom: str | None = None):
    return svc().elimination_check(ingredient, since, person, symptom or None)


@app.get("/api/safe-history")
def safe_history(item: str, person: str | None = None, symptom: str | None = None):
    return svc().safe_history(item, person, symptom or None)


@app.get("/api/household")
def household(meal_id: str | None = None, ingredient: str | None = None, start: str | None = None,
              end: str | None = None):
    return svc().household_compare(meal_id or None, ingredient or None, start or None, end or None)


@app.get("/api/interactions")
def interactions(person: str | None = None, episode_id: str | None = None, medication: str | None = None,
                 meal_id: str | None = None, ingredient: str | None = None):
    return svc().interaction_check(person, episode_id or None, medication or None, meal_id or None,
                                   ingredient or None)


@app.get("/api/forward")
def forward(item: str, person: str | None = None):
    return svc().forward_check(item, person)


@app.get("/api/substitutes")
def substitutes(ingredient: str, person: str | None = None):
    return svc().safe_substitutes(ingredient, person)


@app.post("/api/substitutes")
def add_substitute(body: dict = Body(...)):
    return svc().add_substitute(body["from"], body["to"], body.get("note", ""))


@app.get("/api/tomorrow")
def tomorrow(person: str | None = None, day: str | None = None):
    return svc().tomorrow_risk(person, day)


@app.get("/api/trends")
def trends(person: str | None = None, symptom: str | None = None):
    return svc().trends(person, symptom)


@app.get("/api/cross-symptom")
def cross(person: str | None = None):
    return svc().cross_symptom(person)


# ------------------------------------------------------------------ logging
@app.post("/api/log/meal/preview")
def meal_preview(body: dict = Body(...)):
    return {"warnings": svc().meal_warnings(body["person"], body["foods"])}


@app.post("/api/log/meal")
def log_meal(body: dict = Body(...)):
    return svc().log_meal(body.get("persons") or [body["person"]], body["foods"], body.get("at"),
                          body.get("meal_type"), body.get("note", ""))


@app.post("/api/log/episode")
def log_episode(body: dict = Body(...)):
    return svc().log_episode(body["person"], body["symptom"], body.get("started_at"), body.get("severity", 3),
                             body.get("duration_min"), body.get("note", ""))


@app.post("/api/feel-sick")
def feel_sick(body: dict = Body(...)):
    return svc().feel_sick(body["person"], body["symptom"], body.get("severity", 3), body.get("started_at"),
                           body.get("note", ""))


@app.post("/api/log/medication")
def log_medication(body: dict = Body(...)):
    return svc().log_medication(body["person"], body["medication"], body.get("at"), body.get("dose", ""),
                                body.get("category"), body.get("active_ingredient"))


@app.post("/api/log/confounder")
def log_confounder(body: dict = Body(...)):
    props = {k: v for k, v in body.items() if k not in ("person", "kind", "at")}
    return svc().log_confounder(body["person"], body["kind"], body.get("at"), **props)


@app.get("/api/log/last-meal")
def last_meal(person: str):
    return svc().last_meal(person) or {}


@app.post("/api/log/parse")
def parse(body: dict = Body(...)):
    return svc().parse_natural(body["text"], body.get("person"))


@app.post("/api/log/confirm")
def confirm(body: dict = Body(...)):
    return svc().confirm_draft(body["draft"])


@app.post("/api/log/scan")
def scan(body: dict = Body(...)):
    return svc().scan_barcode(body["barcode"])


@app.get("/api/log/barcode/{code}")
def barcode_lookup(code: str):
    return svc().lookup_barcode(code)


@app.get("/api/log/photo")
def photo_status():
    return svc().photo_status()


@app.post("/api/log/photo")
def photo(body: dict = Body(...)):
    return svc().photo_draft(body.get("image"), body.get("media_type", "image/jpeg"), body.get("person"),
                             body.get("at"))


# ------------------------------------------------------------------ planner, digest, export
@app.get("/api/plans")
def plans(person: str | None = None):
    return svc().plan_status(person)


@app.get("/api/plans/suggest")
def plan_suggest(person: str | None = None):
    return svc().plan_suggest(person)


@app.post("/api/plans")
def plan_create(body: dict = Body(...)):
    return svc().plan_create(body["ingredient"], body.get("person"), body.get("symptom"), body.get("start"),
                             int(body.get("cut_days") or 14))


@app.post("/api/plans/{plan_id}/stage")
def plan_stage(plan_id: str, body: dict = Body(...)):
    return svc().plan_log_stage(plan_id, int(body["stage"]), body.get("at"))


@app.post("/api/plans/{plan_id}/close")
def plan_close(plan_id: str):
    return svc().plan_close(plan_id)


@app.post("/api/digest")
def digest(body: dict = Body(default={})):
    return svc().weekly_digest(body.get("person"), body.get("week_start"))


@app.get("/api/export")
def export(person: str | None = None, fmt: str = "html", anonymous: bool = False):
    out = svc().doctor_export(person, fmt, anonymous)
    if fmt == "pdf":
        return Response(out, media_type="application/pdf",
                        headers={"Content-Disposition": 'inline; filename="diary-summary.pdf"'})
    return HTMLResponse(out)


# ------------------------------------------------------------------ share / merge (.rl)
@app.get("/api/diary/export")
def diary_export():
    UPLOADS.mkdir(exist_ok=True)
    out = UPLOADS / f"export-{uuid.uuid4().hex[:6]}.rl"
    svc().export_diary(str(out))
    return FileResponse(out, filename="mysick.rl", media_type="application/octet-stream")


@app.get("/api/diary/snapshot")
def diary_snapshot():
    """Raw diary graph as JSON for the browser demo (web/wasm/), downloaded to the user's device."""
    from fastapi.responses import JSONResponse
    return JSONResponse(svc().export_snapshot(), headers={
        "Content-Disposition": 'attachment; filename="mysick.snapshot.json"'})


async def _save_upload(request: Request) -> Path:
    data = await request.body()
    if not data:
        raise ValueError("empty upload")
    UPLOADS.mkdir(exist_ok=True)
    p = UPLOADS / f"upload-{uuid.uuid4().hex[:8]}.rl"
    p.write_bytes(data)
    return p


@app.post("/api/diary/import")
async def diary_import(request: Request):
    return svc().open_import(str(await _save_upload(request)))


@app.post("/api/diary/adopt")
def diary_adopt():
    return svc().adopt_import()


@app.post("/api/diary/close-import")
def diary_close_import():
    return svc().close_import()


@app.post("/api/diary/merge")
async def diary_merge(request: Request):
    return svc().merge_diary(str(await _save_upload(request)))


@app.get("/api/cypher/examples")
def cypher_examples():
    return svc().cypher_examples()


@app.post("/api/cypher")
def cypher(body: dict = Body(...)):
    return svc().run_cypher(body.get("cypher", ""), body.get("params") or {})


@app.post("/api/recompute")
def recompute() -> Any:
    return svc().recompute()


WEB = ROOT / "web"
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
