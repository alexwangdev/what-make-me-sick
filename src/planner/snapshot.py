"""Portable diary snapshot for the zero-install browser demo (v2.1 spec feature 1).

Relate 1.5.0's WebAssembly build is in-memory (or OPFS) and cannot open a .rl container, so the
local app exports the raw diary graph as JSON: every node and raw edge with its properties,
datetimes tagged so the browser can restore them with ``localdatetime()``. Computed edges are
left out; the browser derives everything from raw diary edges, exactly like the local app.

The file is read entirely in the browser tab and never uploaded anywhere.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..graph.schema import COMPUTED_EDGES
from ..graph.store import Store

FORMAT = "mysick-snapshot/1"


def _enc(v):
    if isinstance(v, datetime):
        return {"$dt": v.isoformat(timespec="seconds")}
    if isinstance(v, list):
        return [_enc(x) for x in v]
    if isinstance(v, dict):
        return {k: _enc(x) for k, x in v.items()}
    return v


def export_snapshot(store: Store) -> dict:
    nodes, keys = [], {}
    rows = store.run("MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS p", record=False)
    for i, r in enumerate(sorted(rows, key=lambda r: (r["labels"][0], json.dumps(_enc(r["p"]), sort_keys=True)))):
        keys[r["id"]] = i
        nodes.append({"k": i, "label": r["labels"][0], "p": _enc(r["p"])})
    rels = []
    for r in store.run("MATCH (a)-[x]->(b) RETURN elementId(a) AS a, elementId(b) AS b, type(x) AS t, "
                       "properties(x) AS p", record=False):
        if r["t"] in COMPUTED_EDGES:
            continue
        rels.append({"a": keys[r["a"]], "b": keys[r["b"]], "type": r["t"], "p": _enc(r["p"])})
    rels.sort(key=lambda r: (r["type"], r["a"], r["b"], json.dumps(r["p"], sort_keys=True)))
    return {"format": FORMAT, "exported_at": datetime.now().isoformat(timespec="seconds"),
            "note": "Raw diary graph for the browser demo. Computed edges are rebuilt from these.",
            "nodes": nodes, "relationships": rels}


def write_snapshot(store: Store, out: str | Path) -> dict:
    snap = export_snapshot(store)
    Path(out).write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"path": str(out), "nodes": len(snap["nodes"]), "relationships": len(snap["relationships"])}


def build_wasm_assets(svc, outdir: str | Path) -> dict:
    """Write the browser demo's static data: the seed snapshot and precomputed fallback answers."""
    out = Path(outdir)
    info = write_snapshot(svc.store, out / "seed.snapshot.json")
    pre = {"note": "Precomputed by the local app; shown only if WebAssembly cannot start.",
           "trace": svc.explain_episode("e-1124-2330-sam"), "meal": svc.check_meal("m-1124-dinner"),
           "ranking": svc.top_suspects("p-sam")}
    for k in ("trace", "meal", "ranking"):
        pre[k].pop("cypher", None)
    (out / "seed-results.json").write_text(json.dumps(pre, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {**info, "fallback": str(out / "seed-results.json")}
