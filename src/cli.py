"""CLI mirroring every MCP tool name, plus build / serve / logging helpers.

  python -m src.cli build                      # rebuild mysick.rl from the seed
  python -m src.cli top_suspects --person Sam --symptom rash
  python -m src.cli explain_episode e-1124-2330-sam
  python -m src.cli check_meal m-1124-dinner
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path


def _out(o):
    if isinstance(o, (bytes, bytearray)):
        sys.stdout.buffer.write(o)
        return
    if isinstance(o, str):
        print(o)
        return
    print(json.dumps(o, indent=2, ensure_ascii=False, default=str))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mysick", description="What Made Me Sick — backward tracing CLI")
    ap.add_argument("--db", default=os.environ.get("MYSICK_DB"), help="diary .rl path (default mysick.rl)")
    ap.add_argument("--read-only", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, *args, help=None):
        sp = sub.add_parser(name, help=help)
        for a in args:
            if a.startswith("--"):
                sp.add_argument(a)
            else:
                sp.add_argument(a)
        return sp

    p("build", help="rebuild the .rl diary from data/ (idempotent)")
    p("status")
    p("explain_episode", "episode_id")
    p("check_meal", "meal_id", "--symptom", "--person")
    p("top_suspects", "--person", "--symptom")
    p("elimination_check", "ingredient", "since", "--person", "--symptom")
    p("safe_history", "item", "--person", "--symptom")
    p("household_compare", "--meal_id", "--ingredient", "--start", "--end")
    p("interaction_check", "--episode_id", "--medication", "--person", "--ingredient")
    p("forward_check", "item", "--person")
    p("cross_symptom", "--person")
    p("plan_status", "--person", "--plan_id")
    p("weekly_digest", "--person")
    sp = p("doctor_export", "--person", "--out")
    sp.add_argument("--fmt", default="html", choices=["html", "pdf"])
    p("merge_diary", "source_path")
    p("export_diary", "out_path")
    p("export_snapshot", "out_path")
    p("build_wasm_assets", "--out_dir")
    p("timeline", "--person")
    p("cypher", "query", help="run a read-only Cypher query")
    p("safe_substitutes", "ingredient", "--person")
    p("tomorrow_risk", "--person", "--day")
    p("trends", "--person", "--symptom")
    sp = p("log_meal", "person", "--at", "--meal_type", "--note")
    sp.add_argument("foods", nargs="+")
    sp = p("log_episode", "person", "symptom", "--at", "--note")
    sp.add_argument("--severity", type=int, default=3)
    p("parse", "text", "--person")
    p("scan_barcode", "barcode")
    p("recompute")
    p("delete_computed")
    sp = p("serve", help="run the web UI")
    sp.add_argument("--port", type=int, default=8000)
    p("mcp", help="run the MCP server on stdio")
    a = ap.parse_args(argv)

    if a.db:
        os.environ["MYSICK_DB"] = a.db
    from .service import DEFAULT_DB, Service

    db = Path(a.db or DEFAULT_DB)
    if a.cmd == "build":
        from .graph.importer import build
        _out({"built": str(db), **build(db)})
        return
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("src.api.app:app", host="127.0.0.1", port=a.port)
        return
    if a.cmd == "mcp":
        from .mcp.server import main as mcp_main
        sys.argv = [sys.argv[0]]
        mcp_main()
        return

    from .remote import RemoteService, is_locked
    s = None
    for ro in ((True,) if a.read_only else (False, True)):
        try:
            s = Service(db, read_only=ro)
            break
        except Exception as e:  # locked by the web UI; a directory store still admits read-only readers
            if not is_locked(e):
                raise
    if s is None:
        try:
            s = RemoteService()
        except RuntimeError as e:
            print(e, file=sys.stderr)
            sys.exit(2)
        print(f"(diary is open in the web UI - using its local API at {s.base})", file=sys.stderr)
    try:
        c = a.cmd
        if c == "status":
            r = s.status()
        elif c == "explain_episode":
            r = s.explain_episode(a.episode_id)
        elif c == "check_meal":
            r = s.check_meal(a.meal_id, a.symptom, a.person)
        elif c == "top_suspects":
            r = s.top_suspects(a.person, a.symptom)
        elif c == "elimination_check":
            r = s.elimination_check(a.ingredient, a.since, a.person, a.symptom)
        elif c == "safe_history":
            r = s.safe_history(a.item, a.person, a.symptom)
        elif c == "household_compare":
            r = s.household_compare(a.meal_id, a.ingredient, a.start, a.end)
        elif c == "interaction_check":
            r = s.interaction_check(a.person, a.episode_id, a.medication, None, a.ingredient)
        elif c == "forward_check":
            r = s.forward_check(a.item, a.person)
        elif c == "cross_symptom":
            r = s.cross_symptom(a.person)
        elif c == "plan_status":
            r = s.plan_status(a.person, a.plan_id)
        elif c == "weekly_digest":
            r = s.weekly_digest(a.person)
        elif c == "doctor_export":
            r = s.doctor_export(a.person, a.fmt)
            if a.out:
                Path(a.out).write_bytes(r if isinstance(r, bytes) else r.encode("utf-8"))
                r = {"written": a.out}
            elif isinstance(r, bytes):
                r = base64.b64encode(r).decode()
        elif c == "merge_diary":
            r = s.merge_diary(a.source_path)
        elif c == "export_diary":
            r = s.export_diary(a.out_path)
        elif c == "export_snapshot":
            r = s.export_snapshot(a.out_path)
        elif c == "build_wasm_assets":
            from .planner.snapshot import build_wasm_assets
            r = build_wasm_assets(s, a.out_dir or "web/wasm")
        elif c == "timeline":
            r = s.timeline(a.person)
        elif c == "safe_substitutes":
            r = s.safe_substitutes(a.ingredient, a.person)
        elif c == "tomorrow_risk":
            r = s.tomorrow_risk(a.person, a.day)
        elif c == "trends":
            r = s.trends(a.person, a.symptom)
        elif c == "cypher":
            r = s.run_cypher(a.query)
        elif c == "log_meal":
            r = s.log_meal([a.person], a.foods, a.at, a.meal_type, a.note or "")
        elif c == "log_episode":
            r = s.log_episode(a.person, a.symptom, a.at, a.severity, None, a.note or "")
        elif c == "parse":
            r = s.parse_natural(a.text, a.person)
        elif c == "scan_barcode":
            r = s.scan_barcode(a.barcode)
        elif c == "recompute":
            r = s.recompute()
        elif c == "delete_computed":
            r = {"deleted": s.delete_computed()}
        else:
            ap.error(c)
        _out(r)
    finally:
        s.close()


if __name__ == "__main__":
    main()
