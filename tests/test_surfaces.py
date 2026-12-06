"""MCP / CLI / web API share one query layer and the same tool names (spec section 8)."""
import asyncio
import json

from fastapi.testclient import TestClient

from .conftest import HOTPOT, HOTPOT_RASH, SAM

TOOLS = {"explain_episode", "check_meal", "top_suspects", "elimination_check", "safe_history",
         "household_compare", "interaction_check", "forward_check", "cross_symptom",
         "plan_status", "weekly_digest", "doctor_export", "merge_diary"}


def test_mcp_exposes_all_tools(svc, monkeypatch):
    from src.mcp import server
    monkeypatch.setattr(server, "_svc", svc)
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert TOOLS <= names
    out = json.loads(server.top_suspects(SAM, "rash"))
    assert out["groups"][0]["suspects"][0]["item"] == "shrimp"
    # "did food cause that headache?"
    t = json.loads(server.explain_episode("e-1126-1000-sam"))
    assert t["confounder_heavy"] and t["panels"]["confounders"]["items"][0]["kind"] == "sleep"


def test_cli_mirrors_tool_names(capsys, seed_rl, tmp_path):
    import shutil

    from src import cli
    db = tmp_path / "cli.rl"
    shutil.copyfile(seed_rl, db)
    for name in TOOLS - {"merge_diary", "doctor_export", "weekly_digest", "plan_status", "household_compare",
                         "explain_episode", "check_meal", "elimination_check", "safe_history", "forward_check"}:
        cli.main(["--db", str(db), name])
        assert capsys.readouterr().out.strip().startswith("{")
    cli.main(["--db", str(db), "household_compare", "--meal_id", HOTPOT])
    assert len(json.loads(capsys.readouterr().out)["people"]) == 3
    cli.main(["--db", str(db), "check_meal", HOTPOT])
    assert json.loads(capsys.readouterr().out)["verdict"] == "strong match"
    cli.main(["--db", str(db), "forward_check", "shrimp", "--person", "Sam"])
    assert json.loads(capsys.readouterr().out)["verdict"] == "top suspect for rash"


def test_web_api_demo_walkthrough(svc):
    from src.api import app as appmod
    appmod.set_service(svc)
    c = TestClient(appmod.app)
    assert c.get("/").status_code == 200 and "What Made Me Sick" in c.get("/").text
    assert c.get(f"/api/meals/{HOTPOT}/check").json()["verdict"] == "strong match"
    r = c.get("/api/ranking", params={"person": SAM, "symptom": "rash"}).json()
    assert r["groups"][0]["suspects"][0]["item"] == "shrimp"
    h = c.get("/api/household", params={"meal_id": HOTPOT}).json()
    assert len(h["people"]) == 3 and h["pooled"] is False
    assert c.get("/api/elimination", params={"ingredient": "shrimp", "since": "2026-11-25T00:00"}).json()[
        "verdict"] == "supports shrimp as a trigger"
    assert c.get("/api/interactions", params={"person": SAM}).json()["count"] == 2
    w = c.post("/api/log/meal/preview", json={"person": SAM, "foods": ["shrimp dumplings"]}).json()["warnings"]
    assert w[0]["ingredient"] == "shrimp"
    g = c.get(f"/api/episodes/{HOTPOT_RASH}/graph").json()
    assert any(n["type"] == "Ingredient" and n["label"] == "shrimp" for n in g["nodes"])
    assert c.get("/api/export", params={"fmt": "pdf"}).content[:5] == b"%PDF-"
    assert c.get("/api/episodes/nope/trace").status_code == 404
    sick = c.post("/api/feel-sick", json={"person": SAM, "symptom": "rash", "severity": 2,
                                          "started_at": "2026-11-29T20:00"}).json()
    assert sick["trace"]["episode"]["symptom"] == "rash"
    exported = c.get("/api/diary/export")
    assert exported.status_code == 200 and len(exported.content) > 1000
    appmod.set_service(None)
