"""v2.1 feature 1: the zero-install browser demo (spec section 5, tests 23-24).

The browser page runs Relate compiled to WebAssembly. These tests run the very same files
(web/wasm/relate/*, web/wasm/engine.js) in Node and require the answers to match the Python
engine on the seed diary. Skipped when Node is not installed.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from src.planner.snapshot import FORMAT, export_snapshot

from .conftest import SAM

ROOT = Path(__file__).resolve().parents[1]
WASM = ROOT / "web" / "wasm"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is needed to run the WASM build headless")


def _run_js(tmp_path, snap, jobs):
    sp, jp = tmp_path / "snap.json", tmp_path / "jobs.json"
    sp.write_text(json.dumps(snap), encoding="utf-8")
    jp.write_text(json.dumps(jobs), encoding="utf-8")
    p = subprocess.run([NODE, str(WASM / "selftest.mjs"), str(sp), str(jp)], capture_output=True, text=True,
                       encoding="utf-8", timeout=300)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def _trace_key(t):
    return {"top": t["top"],
            "ranking": [(c["item"], c["kind"], sorted(c["via"]), c["lag_h"], c["window"], c["trace_score"],
                         c["confidence"], c["dose_tag"], c["history"]["co_occurrences"], c["history"]["quiet"])
                        for c in t["ranking"]],
            "meals": [(g["meal_id"], g["lag_h"], [c["item"] for c in g["candidates"]]) for g in t["meals"]],
            "flags": (t["confounder_heavy"], t["confounder_discount"], t["symptom_data"])}


def _norm_top(t):
    if t and t.get("path"):
        t = {**t, "path": [t["path"][0], *sorted(t["path"][1:-1]), t["path"][-1]]}
    return t


def test_23_zero_install_trace_matches_local(svc, tmp_path):
    snap = export_snapshot(svc.store)
    assert snap["format"] == FORMAT and not any(r["type"] == "SUSPECT_FOR" for r in snap["relationships"])
    d_eps = [r["id"] for r in svc.store.run("MATCH (e:SymptomEpisode) RETURN e.id AS id ORDER BY id")]
    d_meals = [r["id"] for r in svc.store.run("MATCH (m:Meal) RETURN m.id AS id ORDER BY id")]
    jobs = ([{"q": "explain_episode", "id": e} for e in d_eps] + [{"q": "check_meal", "id": m} for m in d_meals]
            + [{"q": "top_suspects", "person": p} for p in ("p-sam", "p-jordan", "p-lily")])
    out = _run_js(tmp_path, snap, jobs)
    res = out["results"]

    # the hotpot rash, exactly as local test 1: shrimp, ingredient level, 5-hour lag
    js = res[d_eps.index("e-1124-2330-sam")]
    assert js["top"]["item"] == "shrimp" and js["top"]["lag_h"] == 5.0 and js["top"]["confidence"] == "high"
    assert js["ranking"][0]["kind"] == "ingredient" and "shrimp paste" in js["ranking"][0]["via"]
    from src.engine.queries import TRACE_QUERY  # the browser runs the same query definition
    assert js["cypher"][0]["cypher"].strip() == TRACE_QUERY.strip() and js["cypher"][0]["rows"] > 0

    # every episode trace, every meal verdict and every ranking agrees with the Python engine
    for eid, j in zip(d_eps, res[:len(d_eps)]):
        py = svc.explain_episode(eid)
        a, b = _trace_key(py), _trace_key(j)
        a["top"], b["top"] = _norm_top(a["top"]), _norm_top(b["top"])
        assert a == b, eid
    for mid, j in zip(d_meals, res[len(d_eps):len(d_eps) + len(d_meals)]):
        py = svc.check_meal(mid)
        assert (j["verdict"], j["reason"], j["named_suspects"], j["first_time_foods"]) == \
            (py["verdict"], py["reason"], py["named_suspects"], py["first_time_foods"]), mid
    for j in res[len(d_eps) + len(d_meals):]:
        py = svc.top_suspects(j["person"])
        strip = lambda gs: [{**g, "suspects": [{k: v for k, v in s.items() if k != "co_suspect_flag"}
                                               for s in g["suspects"]]} for g in gs]  # noqa: E731
        assert strip(j["groups"]) == strip(py["groups"]), j["person"]


def test_24_dropped_diary_is_private_and_read_only(svc, tmp_path):
    snap = export_snapshot(svc.store)
    k = max(n["k"] for n in snap["nodes"]) + 1
    sam = next(n["k"] for n in snap["nodes"] if n["label"] == "Person" and n["p"]["id"] == SAM)
    rash = next(n["k"] for n in snap["nodes"] if n["label"] == "Symptom" and n["p"]["name"] == "rash")
    # one extra rash, 3 h after the 26 Nov dinner
    snap["nodes"].append({"k": k, "label": "SymptomEpisode", "p": {"id": "e-extra", "severity": 3, "duration_min": 60,
                                                                    "note": "", "started_at": {"$dt": "2026-11-26T22:00:00"}}})
    snap["relationships"] += [{"a": sam, "b": k, "type": "EXPERIENCED", "p": {}},
                              {"a": k, "b": rash, "type": "OF_TYPE", "p": {}}]
    before = _run_js(tmp_path, export_snapshot(svc.store), [{"q": "top_suspects", "person": SAM, "symptom": "rash"}])
    after = _run_js(tmp_path, snap, [{"q": "top_suspects", "person": SAM, "symptom": "rash"},
                                     {"q": "explain_episode", "id": "e-extra"}])
    g0, g1 = before["results"][0]["groups"][0], after["results"][0]["groups"][0]
    assert g1["episodes"] == g0["episodes"] + 1 and g1["suspects"] != g0["suspects"]
    assert after["results"][1]["episode"]["id"] == "e-extra"
    # the local diary was not touched
    assert not svc.store.run("MATCH (e:SymptomEpisode {id: 'e-extra'}) RETURN e")

    # private by construction: the page only ever fetches its own static assets, never posts the file,
    # and keeps the database in memory (no OPFS), so a reload discards any dropped diary.
    src = (WASM / "demo.js").read_text(encoding="utf-8")
    fetched = re.findall(r"fetch\(([^)]*)\)", src)
    assert fetched and all(re.fullmatch(r"\s*(SEED|FALLBACK)\s*", f) for f in fetched), fetched
    assert not re.search(r"XMLHttpRequest|sendBeacon|WebSocket|method:\s*['\"]POST|RelateDb\.open|opfs://", src)
    assert "Your file never leaves this tab" in (WASM / "index.html").read_text(encoding="utf-8")


def test_wasm_package_is_the_official_build():
    pkg = json.loads((WASM / "relate" / "package.json").read_text(encoding="utf-8"))
    assert pkg["name"] == "@relate/relate-wasm" and pkg["version"] == "1.5.0"
    assert (WASM / "relate" / "relate_bg.wasm").stat().st_size > 1_000_000


def test_bundled_seed_snapshot_is_current(svc):
    bundled = json.loads((WASM / "seed.snapshot.json").read_text(encoding="utf-8"))
    fresh = export_snapshot(svc.store)
    assert (bundled["nodes"], bundled["relationships"]) == (fresh["nodes"], fresh["relationships"]), \
        "re-run: python -m src.cli build_wasm_assets"
