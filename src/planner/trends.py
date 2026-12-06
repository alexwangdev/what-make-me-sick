"""Trend views (v2.1 spec section 10): severity curve per symptom and a calendar heatmap.

Aggregated on render from SymptomEpisode nodes, never stored, so a merge or recompute can
never leave a stale chart. Always one person: never pooled.
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta

from ..engine.diary import load
from ..engine.queries import iso, jsonable
from ..graph.store import Store

TRENDS_QUERY = """
MATCH (p:Person {id: $pid})-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(s:Symptom)
RETURN s.name AS symptom, e.id AS id, e.started_at AS at, e.severity AS severity
ORDER BY at
"""

# one hue per symptom, stable across pages (validated for contrast on light and dark cards)
PALETTE = ["#b3261e", "#1f6f5c", "#c47a12", "#2a7ab0", "#7b5ea7", "#6b7a75", "#a1467e", "#3d7d2a"]


def _dt(v):
    return datetime.fromisoformat(v) if isinstance(v, str) else v


def plan_phases(plans: list[dict], pid: str) -> list[dict]:
    """Cutting / reintroducing date spans for shading. Reintroduction ends 3 days after the last stage."""
    out = []
    for p in plans:
        if p.get("person") != pid:
            continue
        start = _dt(p["started_at"])
        cut_end = start + timedelta(days=int(p.get("cut_days") or 14))
        stages = p.get("stages") or []
        last_due = max((_dt(s["due"]) for s in stages), default=cut_end)
        logged = [_dt(s["logged_at"]) for s in stages if s.get("logged_at")]
        re_end = max([last_due, *logged]) + timedelta(days=3)
        out.append({"plan_id": p["id"], "ingredient": p["ingredient"], "symptom": p["symptom"],
                    "phases": [{"phase": "cutting", "from": start, "to": cut_end},
                               {"phase": "reintroducing", "from": cut_end, "to": re_end}]})
    return out


def trends(store: Store, person: str | None = None, symptom: str | None = None) -> dict:
    d = load(store)
    pid = d.resolve_person(person)
    rows = store.run(TRENDS_QUERY, {"pid": pid})
    syms = sorted({r["symptom"] for r in rows})
    series = []
    for i, s in enumerate(syms):
        pts = [{"id": r["id"], "at": r["at"], "severity": r["severity"]} for r in rows if r["symptom"] == s]
        series.append({"symptom": s, "color": PALETTE[i % len(PALETTE)], "episodes": len(pts), "points": pts})
    if symptom:
        series = [x for x in series if x["symptom"] == symptom]
    start = min([m.at for m in d.meals] + [r["at"] for r in rows], default=d.end).replace(
        hour=0, minute=0, second=0, microsecond=0)
    end = d.end.replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    day = start
    while day <= end:
        hits = [r for r in rows if r["at"].date() == day.date() and (not symptom or r["symptom"] == symptom)]
        days.append({"day": day.strftime("%Y-%m-%d"), "weekday": day.weekday(),
                     "worst": max((r["severity"] for r in hits), default=0), "count": len(hits),
                     "symptoms": sorted({r["symptom"] for r in hits})})
        day += timedelta(days=1)
    return jsonable({"query": "trends", "person": pid, "person_name": d.name(pid), "symptom": symptom,
                     "start": start, "end": end + timedelta(days=1), "series": series, "heatmap": days,
                     "plans": plan_phases(d.plans, pid), "pooled": False,
                     "note": "From this person's diary only. Aggregated on render; nothing stored."})


# ---------------------------------------------------------------- static chart for the doctor export
def severity_svg(points: list[dict], start, end, phases: list[dict] | None = None, color: str = "#b3261e",
                 width: int = 680, height: int = 120, title: str = "") -> str:
    """Self-contained SVG severity curve (1-5 over time) for printable HTML."""
    start, end = _dt(start), _dt(end)
    span = max((end - start).total_seconds(), 1.0)
    L, R, T, B = 28, 8, 14, 18
    X = lambda t: L + (width - L - R) * ((_dt(t) - start).total_seconds() / span)  # noqa: E731
    Y = lambda s: T + (height - T - B) * (5 - s) / 4  # noqa: E731
    e = html.escape
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" '
           f'role="img" aria-label="{e(title or "severity over time")}" style="font: 9px sans-serif">']
    for ph in phases or []:
        x1, x2 = max(X(ph["from"]), L), min(X(ph["to"]), width - R)
        if x2 > x1:
            fill = "#e3f0eb" if ph["phase"] == "cutting" else "#fbece1"
            out.append(f'<rect x="{x1:.1f}" y="{T}" width="{x2 - x1:.1f}" height="{height - T - B}" fill="{fill}"/>'
                       f'<text x="{x1 + 3:.1f}" y="{T + 9}" fill="#555">{e(ph["phase"])}</text>')
    for s in range(1, 6):
        out.append(f'<line x1="{L}" x2="{width - R}" y1="{Y(s):.1f}" y2="{Y(s):.1f}" stroke="#e2e0d8"/>'
                   f'<text x="{L - 6}" y="{Y(s) + 3:.1f}" text-anchor="end" fill="#666">{s}</text>')
    day = start
    while day <= end:
        if (day.weekday() == 0 or day == start) and X(day) < width - 40:
            out.append(f'<text x="{X(day):.1f}" y="{height - 4}" fill="#666">{day:%d %b}</text>')
        day += timedelta(days=1)
    pts = sorted(points, key=lambda p: _dt(p["at"]))
    if len(pts) > 1:
        path = " ".join(f'{"M" if i == 0 else "L"}{X(p["at"]):.1f},{Y(p["severity"]):.1f}' for i, p in enumerate(pts))
        out.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.5"/>')
    for p in pts:
        out.append(f'<circle cx="{X(p["at"]):.1f}" cy="{Y(p["severity"]):.1f}" r="3" fill="{color}">'
                   f'<title>{e(iso(_dt(p["at"]))[:16])} severity {p["severity"]}</title></circle>')
    if title:
        out.append(f'<text x="{L}" y="10" fill="#111" font-weight="600">{e(title)}</text>')
    out.append("</svg>")
    return "".join(out)


def severity_drawing(points: list[dict], start, end, phases: list[dict] | None = None, color: str = "#b3261e",
                     width_mm: float = 184, height_mm: float = 30, title: str = ""):
    """Same chart as a reportlab Drawing (vector, offline) for the one-page PDF."""
    from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    W_, H_ = width_mm * mm, height_mm * mm
    start, end = _dt(start), _dt(end)
    span = max((end - start).total_seconds(), 1.0)
    L, R, T, B = 16, 4, 10, 10
    X = lambda t: L + (W_ - L - R) * ((_dt(t) - start).total_seconds() / span)  # noqa: E731
    Y = lambda s: B + (H_ - T - B) * (s - 1) / 4  # noqa: E731
    dr = Drawing(W_, H_)
    for ph in phases or []:
        x1, x2 = max(X(ph["from"]), L), min(X(ph["to"]), W_ - R)
        if x2 > x1:
            fill = colors.HexColor("#e3f0eb" if ph["phase"] == "cutting" else "#fbece1")
            dr.add(Rect(x1, B, x2 - x1, H_ - T - B, fillColor=fill, strokeColor=None))
            dr.add(String(x1 + 2, H_ - T - 7, ph["phase"], fontSize=5.5, fillColor=colors.HexColor("#555555")))
    for s in range(1, 6):
        dr.add(Line(L, Y(s), W_ - R, Y(s), strokeColor=colors.HexColor("#dddddd"), strokeWidth=0.3))
        dr.add(String(L - 8, Y(s) - 2, str(s), fontSize=5.5, fillColor=colors.HexColor("#666666")))
    day = start
    while day <= end:
        if (day.weekday() == 0 or day == start) and X(day) < W_ - 30:
            dr.add(String(X(day), 2, day.strftime("%d %b"), fontSize=5.5, fillColor=colors.HexColor("#666666")))
        day += timedelta(days=1)
    pts = sorted(points, key=lambda p: _dt(p["at"]))
    c = colors.HexColor(color)
    if len(pts) > 1:
        dr.add(PolyLine([v for p in pts for v in (X(p["at"]), Y(p["severity"]))], strokeColor=c, strokeWidth=1))
    for p in pts:
        dr.add(Circle(X(p["at"]), Y(p["severity"]), 1.8, fillColor=c, strokeColor=None))
    if title:
        dr.add(String(L, H_ - 7, title, fontSize=7, fillColor=colors.black))
    return dr


def chart_for_report(store: Store, pid: str, symptom: str) -> dict:
    t = trends(store, pid, symptom)
    s = t["series"][0] if t["series"] else {"points": [], "color": PALETTE[0]}
    phases = [ph for p in t["plans"] if p["symptom"] == symptom for ph in p["phases"]]
    return {"symptom": symptom, "points": s["points"], "color": s["color"], "start": t["start"],
            "end": t["end"], "phases": phases}

