"""One-page doctor export (spec 6.6): printable HTML or PDF, generated on device."""
from __future__ import annotations

import html
import io
from datetime import datetime

from ..engine.diary import load
from ..engine.interactions import overlaps
from ..engine.queries import DISCLAIMER, iso
from ..engine.scoring import episode_confounders, long_term
from ..graph.store import Store
from .planner import plan_status
from .trends import chart_for_report, severity_drawing, severity_svg

SOURCE_LINE = "Data source: a self-kept food and symptom diary. Not clinically verified."


def build_report(store: Store, person: str | None = None, start=None, end=None, anonymous: bool = False) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    if start or end:
        s = datetime.fromisoformat(start) if isinstance(start, str) else start
        e = datetime.fromisoformat(end) if isinstance(end, str) else end
        d = d.truncated(e) if e else d
    eps = d.person_episodes(pid)
    rng_from = start or (min(x.at for x in eps) if eps else d.end)
    groups = []
    for sym in d.person_symptoms(pid):
        lt = long_term(d, pid, sym)
        g = {"symptom": sym, "episodes": lt["episodes"], "insufficient": lt["insufficient"], "rows": [],
             "timeline": []}
        if not lt["insufficient"]:
            g["rows"] = [{k: r[k] for k in ("rank", "item", "co_occurrences", "quiet", "lift", "confidence")}
                         for r in lt["top"]]
            top = lt["top"][0] if lt["top"] else None
            if top:
                g["top_item"] = top["item"]
                for eid in top["episodes"]:
                    ep = d.episode(eid)
                    g["timeline"].append({"at": iso(ep.at), "severity": ep.severity})
        groups.append(g)
    groups.sort(key=lambda g: (g["insufficient"], -g["episodes"]))
    top_sym = next((g["symptom"] for g in groups if not g["insufficient"]), None)
    chart = chart_for_report(store, pid, top_sym) if top_sym else None
    worst = sorted(eps, key=lambda e: (-e.severity, e.at))[:3]
    worst_conf = []
    for e in worst:
        c = episode_confounders(d, e)
        if c["items"]:
            worst_conf.append({"episode": f"{e.symptom} {e.at:%d %b %H:%M} (severity {e.severity})",
                               "confounders": [f"{x['kind']}: {x.get('value')}" for x in c["items"]]})
    inter = overlaps(d, pid)
    plans = plan_status(store, person=pid)["plans"]
    return {
        "person": "Anonymous" if anonymous else d.name(pid),
        "range": f"{iso(rng_from)[:10]} to {iso(end or d.end)[:10]}",
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "groups": groups,
        "chart": chart,
        "plans": [{"ingredient": p["ingredient"], "symptom": p["symptom"], "phase": p["phase"],
                   "verdict": p.get("verdict") or "in progress", "started": p["started_at"][:10]} for p in plans],
        "interactions": [{"pair": f"{i['ingredient']} + {i['medication']}", "severity": i["severity"],
                          "when": iso(i["meal_at"])[:16].replace("T", " "), "note": i["note"]} for i in inter],
        "confounder_notes": worst_conf,
        "disclaimer": DISCLAIMER, "source": SOURCE_LINE,
    }


def render_html(r: dict) -> str:
    e = html.escape
    parts = [f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Diary summary — {e(r['person'])}</title>
<style>
@page {{ size: A4; margin: 12mm; }}
body {{ font: 10px/1.35 -apple-system, "Segoe UI", Roboto, sans-serif; color: #111; max-width: 190mm; margin: 0 auto; }}
h1 {{ font-size: 16px; margin: 0 0 2px; }} h2 {{ font-size: 12px; margin: 10px 0 3px; border-bottom: 1px solid #999; }}
table {{ border-collapse: collapse; width: 100%; margin-bottom: 4px; }}
td, th {{ border: 1px solid #ccc; padding: 2px 4px; text-align: left; }} th {{ background: #f2f2f2; }}
.meta {{ color: #444; }} .disc {{ margin-top: 10px; padding: 6px; border: 1px solid #333; font-weight: 600; }}
.cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0 12px; }}
</style></head><body>
<h1>Food &amp; symptom diary — summary for clinician</h1>
<div class="meta">Person: <b>{e(r['person'])}</b> · Range: {e(r['range'])} · Generated: {e(r['generated'])} (on device)</div>
"""]
    if r.get("chart"):
        c = r["chart"]
        parts.append(f"<h2>Severity over time — {e(c['symptom'])} (top symptom)</h2>")
        parts.append(severity_svg(c["points"], c["start"], c["end"], c["phases"], c["color"], height=110))
    parts.append('<h2>Top suspects per symptom</h2><div class="cols">')
    for g in r["groups"]:
        parts.append(f"<div><b>{e(g['symptom'])}</b> — {g['episodes']} episode(s)")
        if g["insufficient"]:
            parts.append("<div><i>insufficient data — no ranking</i></div></div>")
            continue
        parts.append("<table><tr><th>#</th><th>suspect</th><th>co-occ.</th><th>quiet</th><th>lift</th>"
                     "<th>confidence</th></tr>")
        for row in g["rows"]:
            parts.append(f"<tr><td>{row['rank']}</td><td>{e(row['item'])}</td><td>{row['co_occurrences']}</td>"
                         f"<td>{row['quiet']}</td><td>{row['lift']}</td><td>{e(row['confidence'])}</td></tr>")
        parts.append("</table>")
        if g.get("timeline"):
            tl = ", ".join(f"{t['at'][5:16].replace('T', ' ')} (sev {t['severity']})" for t in g["timeline"])
            parts.append(f"<div class='meta'>Episodes behind <b>{e(g['top_item'])}</b>: {e(tl)}</div>")
        parts.append("</div>")
    parts.append("</div><h2>Elimination plans</h2>")
    if r["plans"]:
        parts.append("<table><tr><th>ingredient</th><th>symptom</th><th>started</th><th>phase</th><th>verdict</th></tr>")
        for p in r["plans"]:
            parts.append(f"<tr><td>{e(p['ingredient'])}</td><td>{e(p['symptom'])}</td><td>{p['started']}</td>"
                         f"<td>{e(p['phase'])}</td><td>{e(p['verdict'])}</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<div class='meta'>None recorded.</div>")
    parts.append("<h2>Possible drug–food interactions (illustrative rules)</h2>")
    if r["interactions"]:
        parts.append("<table><tr><th>pair</th><th>severity</th><th>when</th><th>rule note</th></tr>")
        for i in r["interactions"]:
            parts.append(f"<tr><td>{e(i['pair'])}</td><td>{e(i['severity'])}</td><td>{e(i['when'])}</td>"
                         f"<td>{e(i['note'])}</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<div class='meta'>None found.</div>")
    parts.append("<h2>Confounder notes for the worst episodes</h2>")
    for c in r["confounder_notes"] or [{"episode": "none flagged", "confounders": []}]:
        parts.append(f"<div>{e(c['episode'])}: {e('; '.join(c['confounders']))}</div>")
    parts.append(f"<div class='disc'>{e(r['disclaimer'])}<br>{e(r['source'])}</div></body></html>")
    return "".join(parts)


def render_pdf(r: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    body = ss["BodyText"].clone("b", fontSize=7.5, leading=9)
    h1 = ss["Heading1"].clone("h1", fontSize=13, leading=15, spaceAfter=2)
    h2 = ss["Heading2"].clone("h2", fontSize=9.5, leading=11, spaceBefore=5, spaceAfter=2)
    tstyle = TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7), ("LEADING", (0, 0), (-1, -1), 8),
                         ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                         ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                         ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])
    P = lambda t, s=body: Paragraph(html.escape(str(t)), s)  # noqa: E731
    story = [P("Food & symptom diary — summary for clinician", h1),
             P(f"Person: {r['person']}   Range: {r['range']}   Generated: {r['generated']} (on device)")]
    if r.get("chart"):
        c = r["chart"]
        story.append(P(f"Severity over time — {c['symptom']} (top symptom)", h2))
        story.append(severity_drawing(c["points"], c["start"], c["end"], c["phases"], c["color"], height_mm=28))
    story.append(P("Top suspects per symptom", h2))
    cells = []
    for g in r["groups"]:
        block = [P(f"{g['symptom']} — {g['episodes']} episode(s)", body)]
        if g["insufficient"]:
            block.append(P("insufficient data — no ranking"))
        else:
            data = [["#", "suspect", "co-occ.", "quiet", "lift", "confidence"]] + [
                [row["rank"], row["item"], row["co_occurrences"], row["quiet"], row["lift"], row["confidence"]]
                for row in g["rows"]]
            t = Table(data, colWidths=[6 * mm, 22 * mm, 12 * mm, 10 * mm, 10 * mm, 18 * mm])
            t.setStyle(tstyle)
            block.append(t)
            if g.get("timeline"):
                tl = ", ".join(f"{x['at'][5:16].replace('T', ' ')} (sev {x['severity']})" for x in g["timeline"])
                block.append(P(f"Episodes behind {g['top_item']}: {tl}"))
        cells.append(block)
    rows = [cells[i:i + 2] + ([[]] if len(cells[i:i + 2]) == 1 else []) for i in range(0, len(cells), 2)]
    if rows:
        grid = Table(rows, colWidths=[92 * mm, 92 * mm])
        grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                  ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story.append(grid)
    story.append(P("Elimination plans", h2))
    if r["plans"]:
        t = Table([["ingredient", "symptom", "started", "phase", "verdict"]] +
                  [[p["ingredient"], p["symptom"], p["started"], p["phase"], p["verdict"]] for p in r["plans"]])
        t.setStyle(tstyle)
        story.append(t)
    else:
        story.append(P("None recorded."))
    story.append(P("Possible drug–food interactions (illustrative rules)", h2))
    if r["interactions"]:
        t = Table([["pair", "severity", "when", "rule note"]] +
                  [[i["pair"], i["severity"], i["when"], P(i["note"])] for i in r["interactions"]],
                  colWidths=[35 * mm, 18 * mm, 28 * mm, 103 * mm])
        t.setStyle(tstyle)
        story.append(t)
    else:
        story.append(P("None found."))
    story.append(P("Confounder notes for the worst episodes", h2))
    for c in r["confounder_notes"] or [{"episode": "none flagged", "confounders": []}]:
        story.append(P(f"{c['episode']}: {'; '.join(c['confounders'])}"))
    story.append(Spacer(1, 6))
    box = Table([[P(r["disclaimer"], body)], [P(r["source"], body)]], colWidths=[184 * mm])
    box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, colors.black)]))
    story.append(box)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=10 * mm,
                            bottomMargin=10 * mm, title=f"Diary summary — {r['person']}")
    doc.build(story)
    return buf.getvalue()


def doctor_export(store: Store, person: str | None = None, fmt: str = "html", start=None, end=None,
                  anonymous: bool = False):
    r = build_report(store, person, start, end, anonymous)
    return render_pdf(r) if fmt == "pdf" else render_html(r)
