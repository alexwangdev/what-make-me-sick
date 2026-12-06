/* What Made Me Sick — single-page UI. Vanilla JS, no build step, works offline. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const state = { status: null, person: localStorage.getItem("person") || "" };
const DISCLAIMER = "Correlation is not causation. This does not replace a medical diagnosis; severe or recurring symptoms need a clinician.";

// ------------------------------------------------------------------ helpers
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const fmtT = (iso) => (iso ? iso.slice(11, 16) : "");
const fmtD = (iso) => { if (!iso) return ""; const d = new Date(iso); return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }); };
const fmtDT = (iso) => (iso ? `${fmtD(iso)} ${fmtT(iso)}` : "");
const nowLocal = () => { const d = new Date(); d.setSeconds(0, 0); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16); };
const badge = (c) => { const k = (c || "none").split(" ")[0]; return `<span class="badge b-${esc(k)}">${esc(c || "none")}</span>`; };
const sev = (n) => `<span class="sev" title="severity ${n}/5">${[1, 2, 3, 4, 5].map((i) => `<i class="${i <= n ? "on" : ""}"></i>`).join("")}</span>`;
const disclaimer = () => `<div class="disclaimer"><b>Not a diagnosis.</b> ${esc(DISCLAIMER)}</div>`;
// Cypher provenance: every query answer carries the statements that produced it.
const prov = (...results) => {
  const qs_ = results.flatMap((r) => r?.cypher || []);
  if (!qs_.length) return results.some((r) => Array.isArray(r?.cypher))
    ? `<p class="small muted">Scored in Python from the diary snapshot; no per-answer traversal. <a href="#/cypher">Query the graph directly →</a></p>` : "";
  return `<details class="cypher"><summary>Cypher behind this answer (${qs_.length} quer${qs_.length > 1 ? "ies" : "y"})</summary>
    ${qs_.map((q) => `<pre>${esc(q.cypher)}</pre><div class="small muted">params ${esc(JSON.stringify(q.params))} · ${q.rows} row(s) ·
      <a href="#/cypher" onclick='sessionStorage.setItem("cypher", ${esc(JSON.stringify(q.cypher))}); sessionStorage.setItem("cypherParams", ${esc(JSON.stringify(JSON.stringify(q.params)))})'>open in console</a></div>`).join("")}
    <div class="small muted">Scores are then computed over these rows (windows, quiet exposures, lift, confounder discount) — see README › Scoring.</div></details>`;
};
const doseTag = (t) => (t && t !== "·" ? `<span class="dose d-${t}" title="${t === "L" ? "large portion ×1.5" : "small portion / taste ×0.5"}">${t}</span>` : "");
const doseLine = (dw, raw) => (dw && (dw.co_occurrences !== raw.co_occurrences || dw.quiet !== raw.quiet)
  ? `<div class="small muted" title="each exposure weighted by portion: small 0.5, normal 1, large 1.5">dose-weighted: ${dw.co_occurrences} / ${dw.quiet}</div>` : "");
const personName = (id) => (state.status?.persons.find((p) => p.id === id)?.name) || id;
const curPerson = () => state.person || state.status?.persons.find((p) => p.role === "primary")?.id;

async function api(path, opts = {}) {
  const init = { headers: {} , ...opts };
  if (opts.json !== undefined) { init.method = init.method || "POST"; init.body = JSON.stringify(opts.json); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, init);
  const ct = r.headers.get("content-type") || "";
  const body = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body?.error || body?.detail || r.statusText);
  return body;
}
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "")).toString();

function showError(e) { view.insertAdjacentHTML("afterbegin", `<div class="warnbox">${esc(e.message || e)}</div>`); }
function dialog(html) { $("#dlgbody").innerHTML = html; $("#dlg").showModal(); }

// ------------------------------------------------------------------ boot & routing
async function loadStatus() {
  state.status = await api("/api/status");
  const sel = $("#person");
  sel.innerHTML = state.status.persons.map((p) => `<option value="${p.id}">${esc(p.name)} · ${esc(p.role)}</option>`).join("");
  if (!state.person || !state.status.persons.some((p) => p.id === state.person)) state.person = curPerson();
  sel.value = state.person;
  const b = $("#banner");
  if (state.status.read_only) {
    b.innerHTML = `Viewing an imported diary <b>read-only</b>. <button class="btn small" onclick="adoptImport()">Adopt it as my diary</button> <button class="btn small" onclick="closeImport()">Back to my diary</button>`;
    b.classList.remove("hidden");
  } else b.classList.add("hidden");
}
$("#person").addEventListener("change", (e) => { state.person = e.target.value; localStorage.setItem("person", state.person); route(); });
$("#sick").addEventListener("click", () => { location.hash = "#/log/sick"; });

const routes = {
  timeline: pTimeline, log: pLog, trace: pTrace, meal: pMeal, ranking: pRanking, household: pHousehold,
  check: pCheck, planner: pPlanner, digest: pDigest, share: pShare, graph: pGraph, history: pHistory,
  cypher: pCypher, trends: pTrends,
};
async function route() {
  const [, name = "timeline", ...rest] = (location.hash || "#/timeline").split("/");
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === `#/${name}`));
  const more = $("#more"); if (more) { more.open = false; more.classList.toggle("on", !!more.querySelector("a.on")); }
  view.innerHTML = `<p class="muted">Loading…</p>`;
  try { await (routes[name] || pTimeline)(...rest.map(decodeURIComponent)); window.scrollTo(0, 0); }
  catch (e) { view.innerHTML = ""; showError(e); }
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ timeline
async function pTimeline() {
  const showAll = localStorage.getItem("tl-all") === "1";
  const t = await api(`/api/timeline?${qs({ person: showAll ? "" : curPerson() })}`);
  const kinds = JSON.parse(localStorage.getItem("tl-kinds") || '{"meal":1,"episode":1,"medication":1,"confounder":0}');
  const icon = { meal: "🍽", episode: "⚠", medication: "💊", confounder: "◦" };
  const pid = curPerson();
  const [fc, tr, rk, mine] = await Promise.all([
    api(`/api/tomorrow?${qs({ person: pid })}`).catch(() => null),
    api(`/api/trends?${qs({ person: pid })}`).catch(() => null),
    api(`/api/ranking?${qs({ person: pid })}`).catch(() => null),
    showAll ? api(`/api/timeline?${qs({ person: pid })}`) : Promise.resolve(t)]);
  view.innerHTML = `
    ${dashboard(mine, fc, tr, rk)}
    <div class="section-head" id="diary"><h2>Diary</h2><span class="small muted">Tap a meal to ask "was this the culprit?", tap an episode to trace it backward.</span></div>
    <div class="filters">
      <label><input type="checkbox" id="tl-all" ${showAll ? "checked" : ""}> whole household</label>
      ${["meal", "episode", "medication", "confounder"].map((k) => `<label><input type="checkbox" data-k="${k}" ${kinds[k] ? "checked" : ""}> ${k}s</label>`).join("")}
    </div>
    ${t.days.map((d) => `
      <section class="day" id="day-${d.day}"><h3>${fmtD(d.day + "T12:00")}</h3>
      ${d.entries.filter((e) => kinds[e.type]).map((e) => entryHtml(e, icon, showAll)).join("") || `<p class="muted small">Nothing shown for this day.</p>`}
      </section>`).join("")}`;
  view.querySelectorAll(".px[data-day]").forEach((c) => (c.onclick = () => document.getElementById(`day-${c.dataset.day}`)?.scrollIntoView({ behavior: "smooth", block: "start" })));
  $("#tl-all").onchange = (e) => { localStorage.setItem("tl-all", e.target.checked ? "1" : "0"); route(); };
  view.querySelectorAll("[data-k]").forEach((c) => (c.onchange = () => { kinds[c.dataset.k] = c.checked ? 1 : 0; localStorage.setItem("tl-kinds", JSON.stringify(kinds)); route(); }));
}
// ------------------------------------------------------------------ Today dashboard (home)
// Evidence at a glance: filled dots = times it came before the symptom, hollow = eaten with no problem.
const evid = (co, quiet) => `<span class="evid" title="${co} time(s) before the symptom, ${quiet ?? 0} time(s) with no problem">${
  "<i class='co'></i>".repeat(Math.min(co || 0, 8))}${"<i></i>".repeat(Math.min(quiet || 0, 8))}${(quiet || 0) > 8 ? "<small>+</small>" : ""}</span>`;
const SYM_ICON = { rash: "🔴", bloating: "🎈", headache: "🤕", reflux: "🔥", "stomach pain": "🌀", diarrhea: "💧", nausea: "🤢", fatigue: "🔋" };

function dashboard(t, fc, tr, rk) {
  const all = t.days.flatMap((d) => d.entries);
  const meals = all.filter((e) => e.type === "meal").length, eps = all.filter((e) => e.type === "episode");
  const name = rk?.person_name || personName(curPerson());
  const span = t.days.length ? `${fmtD(t.days[t.days.length - 1].day + "T12:00")} – ${fmtD(t.days[0].day + "T12:00")}` : "";
  const groups = (rk?.groups || []);
  const lead = groups.filter((g) => !g.insufficient && g.suspects.length).map((g) => ({ g, s: g.suspects[0] }))
    .sort((a, b) => ({ high: 0, medium: 1, low: 2 }[a.s.confidence] ?? 3) - ({ high: 0, medium: 1, low: 2 }[b.s.confidence] ?? 3))[0];
  const last = eps[0];
  return `
  <section class="hero">
    <div>
      <div class="eyebrow">${esc(name)}'s diary${span ? ` · ${span}` : ""}</div>
      <h1>When you feel sick, trace it back.</h1>
      <p>Walks the last 72 hours of ${esc(name)}'s own meals back to the ingredient behind a symptom, and always shows the evidence for and against.</p>
      <div class="quick">
        <a class="btn danger lg" href="#/log/sick">I feel sick — trace it</a>
        <a class="btn" href="#/log/meal">🍽 Log a meal</a><a class="btn" href="#/log/scan">▥ Scan</a><a class="btn" href="#/log/photo">📸 Photo</a><a class="btn" href="#/log/quick">💬 Say it</a>
      </div>
    </div>
    ${lead ? `<a class="hero-answer" href="#/history/${encodeURIComponent(lead.s.item)}">
      <div class="eyebrow">Strongest pattern</div>
      <div class="big">${esc(cap(lead.s.item))}</div>
      <div>→ ${esc(lead.g.symptom)} ${badge(lead.s.confidence)}</div>
      <div class="small">${evid(lead.s.co_occurrences, lead.s.quiet)}</div>
      <div class="small muted">${lead.s.co_occurrences} of ${lead.g.episodes} ${esc(lead.g.symptom)} episodes followed it · eaten ${lead.s.quiet}× with no problem</div>
    </a>` : ""}
  </section>
  <div class="stats">
    <div class="stat"><b>${t.days.length}</b><span>days logged</span></div>
    <div class="stat"><b>${meals}</b><span>meals</span></div>
    <div class="stat"><b>${eps.length}</b><span>symptom episodes</span></div>
    ${last ? `<a class="stat" href="#/trace/${last.id}"><b>${esc(cap(last.symptom))}</b><span>latest episode · ${fmtDT(last.at)} — trace it →</span></a>` : `<div class="stat"><b>—</b><span>no episodes yet</span></div>`}
  </div>
  <div class="dash2">
    ${tr ? pixels(tr) : ""}
    ${fc ? tomorrowCard(fc) : ""}
  </div>
  ${groups.length ? `<div class="section-head"><h2>What's behind each symptom</h2><a class="small" href="#/ranking">full rankings →</a></div>
  <div class="symcards">${groups.map((g) => {
    const s = g.suspects[0];
    return `<a class="symcard ${g.insufficient ? "dim" : ""}" href="${g.insufficient ? `#/trace/${g.episode_ids.slice(-1)[0]}` : "#/ranking"}">
      <div class="row" style="justify-content:space-between;align-items:center"><b>${SYM_ICON[g.symptom] || "•"} ${esc(cap(g.symptom))}</b><span class="small muted">${g.episodes} ep.</span></div>
      ${g.insufficient || !s ? `<div class="sus muted">not enough history yet</div><div class="small muted">needs 3 episodes for a ranking — trace single episodes instead</div>`
      : `<div class="sus">${esc(s.item)} ${badge(s.confidence)}</div>${evid(s.co_occurrences, s.quiet)}
        <div class="small muted">${s.co_occurrences} before · ${s.quiet} quiet${g.suspects[1] ? ` · next: ${esc(g.suspects[1].item)}` : ""}</div>`}
    </a>`; }).join("")}</div>` : ""}`;
}

// "Days in pixels": one square per day, coloured by the worst episode that day.
function pixels(tr) {
  const days = tr.heatmap || [];
  if (!days.length) return "";
  const pad = (days[0].weekday + 7) % 7;
  return `<div class="card pixels"><div class="row" style="justify-content:space-between"><h3>Your days</h3><span class="small muted">worst symptom per day</span></div>
    <div class="pxgrid">${["M", "T", "W", "T", "F", "S", "S"].map((d) => `<span class="pxh">${d}</span>`).join("")}
    ${"<span></span>".repeat(pad)}${days.map((c) => `<button class="px${c.worst ? "" : " calm"}" data-day="${c.day}" style="--a:${c.worst ? 0.25 + c.worst * 0.15 : 0}"
      title="${fmtD(c.day + "T12:00")}: ${c.count ? `${c.count} episode(s) — ${esc(c.symptoms.join(", "))}, worst ${c.worst}/5` : "no episodes"}">${+c.day.slice(8)}</button>`).join("")}</div>
    <div class="pxlegend small muted"><span class="px calm"></span> calm <span class="px" style="--a:.4"></span> mild <span class="px" style="--a:1"></span> severe · <a href="#/trends">trends →</a></div></div>`;
}

// ------------------------------------------------------------------ v2.1: Tomorrow card + What instead?
function tomorrowCard(fc) {
  const lv = (r) => r.level || "none";
  return `<div class="card tomorrow"><div class="row" style="justify-content:space-between">
      <h3>Tomorrow, for ${esc(fc.person_name)}</h3><span class="small muted">from what was eaten ${fmtD(fc.day + "T12:00")}</span></div>
    ${fc.symptoms.length ? `<div class="fcgrid">${fc.symptoms.map((r) => `<${r.item ? `a href="#/history/${encodeURIComponent(r.item)}"` : "div"} class="fc fc-${lv(r)}">
        <div class="row" style="justify-content:space-between;align-items:center"><b>${SYM_ICON[r.symptom] || "•"} ${esc(cap(r.symptom))}</b>
        ${r.level ? `<span class="lvl">${esc(r.level)}</span>` : `<span class="lvl">no forecast</span>`}</div>
        <div class="small ${r.item ? "" : "muted"}">${esc(r.detail)}</div></${r.item ? "a" : "div"}>`).join("")}</div>`
      : `<p class="muted small">No symptom history yet — nothing to forecast.</p>`}
    ${fc.interactions.length ? `<div class="warnbox small">Live interaction today: ${fc.interactions.map((i) => `<b>${esc(i.ingredient)} + ${esc(i.medication)}</b> ${badge(i.severity)}`).join(", ")} — ${esc("check the rule note, consider telling your doctor")}</div>` : ""}
    <div class="small muted" style="margin-top:.4rem">${esc(fc.note)}</div></div>`;
}

function substitutesHtml(s) {
  const li = (r, cls) => `<li class="${cls}"><b>${esc(r.substitute)}</b> <span class="small muted">${esc(r.note || "")}</span><br>
    <span class="small">${esc(r.class)} — ${esc(r.reason)}${r.eaten ? ` · eaten ${r.eaten}×, ${r.before_target} before ${esc(r.targets.join(" / "))}` : ""}</span></li>`;
  if (!s.recommended.length && !s.other.length && !s.excluded.length) return `<p class="muted small">No swap ideas for ${esc(s.ingredient)} in the graph yet.</p>`;
  return `<ul class="subs">${s.recommended.map((r) => li(r, "rec")).join("")}${s.other.map((r) => li(r, "oth")).join("")}${s.excluded.map((r) => li(r, "exc")).join("")}</ul>
    <div class="small muted">Checked against ${esc(s.person_name)}'s own history for ${esc(s.checked_against.join(", "))}. ${esc(s.note)}</div>`;
}

async function whatInstead(ingredient) {
  const s = await api(`/api/substitutes?${qs({ ingredient, person: curPerson() })}`);
  dialog(`<h2>What instead of ${esc(ingredient)}?</h2>${substitutesHtml(s)}${prov(s)}`);
}

function entryHtml(e, icon, showAll) {
  const who = showAll || e.people.length > 1 ? `<span class="who-tag">${esc(e.people.join(", "))}</span>` : "";
  if (e.type === "meal")
    return `<a class="entry meal" href="#/meal/${e.id}" style="color:inherit"><span class="t">${fmtT(e.at)}</span><span class="ic">${icon.meal}</span>
      <span><b>${esc(cap(e.label))}</b>${who}<br><span class="small muted">${e.foods.map((f) => esc(f) + (e.undecomposed.includes(f) ? " <span class='chip warn' title='ingredients not decomposed'>food-level</span>" : "")).join(" · ")}</span></span></a>`;
  if (e.type === "episode")
    return `<a class="entry episode" href="#/trace/${e.id}" style="color:inherit"><span class="t">${fmtT(e.at)}</span><span class="ic">${icon.episode}</span>
      <span><b>${esc(cap(e.symptom))}</b> ${sev(e.severity)}${who} <span class="small">— trace it →</span>${e.note ? `<br><span class="small muted">${esc(e.note)}</span>` : ""}</span></a>`;
  if (e.type === "medication")
    return `<div class="entry med"><span class="t">${fmtT(e.at)}</span><span class="ic">${icon.medication}</span><span>${esc(e.medication)} ${esc(e.dose)}${who}</span></div>`;
  return `<div class="entry conf"><span class="t">${fmtT(e.at)}</span><span class="ic">${icon.confounder}</span><span>${esc(e.kind)}: ${esc(e.value)}${who}</span></div>`;
}

// ------------------------------------------------------------------ trace result page (6.2)
async function pTrace(id) {
  const t = await api(`/api/episodes/${encodeURIComponent(id)}/trace`);
  const e = t.episode;
  const top = t.top;
  view.innerHTML = `
    <div class="eyebrow">${esc(e.person_name)} · ${esc(e.symptom)} · ${fmtDT(e.started_at)} ${sev(e.severity)}</div>
    <div class="card verdict ${top && top.strong ? "v-strong" : ""}">
      <div class="eyebrow">Top suspect for this episode</div>
      ${t.confounder_heavy ? `<div class="big">No strong food suspect</div>
        <div>Leading context: ${esc(t.panels.confounders.items.filter((c) => c.relevant).slice(0, 3).map((c) => `${c.kind} (${c.value})`).join(", "))}.</div>
        ${top ? `<div class="small muted" style="margin-top:.3rem">Closest food candidate: ${esc(top.item)} ${badge(top.confidence)} — ${esc(top.evidence)}</div>` : ""}`
      : top ? `<div class="big">${esc(cap(top.item))} ${badge(top.confidence)}</div>
        <div>${esc(top.evidence)}</div>
        <div class="path small" style="margin-top:.4rem">${top.path.map((p) => `<span>${esc(p)}</span>`).join("")} <span class="muted">· ${top.lag_h} h before, ${esc(top.window)} window</span></div>`
      : `<div class="big">No meals in the 72 hours before</div>`}
      ${t.confounder_heavy ? `<div class="warnbox">This episode is <b>confounder-heavy</b> (${esc(t.panels.confounders.discount_kinds.join(", "))}). Food suspects are capped at low confidence.</div>` : ""}
      ${t.symptom_data.insufficient ? `<div class="warnbox">${esc(t.symptom_data.label)} (${t.symptom_data.episodes} ${esc(e.symptom)} episode(s)).</div>` : ""}
      <div class="row small" style="margin-top:.5rem"><a href="#/graph/${e.id}">View trace subgraph →</a></div>
      ${top && top.strong && !t.confounder_heavy ? `<div class="instead"><h3 style="margin:.8rem 0 .3rem">What instead?</h3><div id="instead"><span class="muted small">Checking swaps against your history…</span></div></div>` : ""}
    </div>
    <h2>Candidates, grouped by meal</h2>
    ${t.meals.map((g, i) => `
      <div class="card">
        <div class="row" style="justify-content:space-between"><h3>${i === 0 ? "Most suspect meal: " : ""}<a href="#/meal/${g.meal_id}">${esc(cap(g.label))}</a></h3>
        <span class="muted small">${fmtDT(g.at)} · ${g.lag_h} h before · ${esc(g.window)} window</span></div>
        <table><tr><th>ingredient</th><th>via</th><th class="num">lag</th><th>window</th><th class="num">co-occ.</th><th class="num">quiet</th><th>confidence</th></tr>
        ${g.candidates.slice(0, 8).map((c) => `<tr>
          <td><a href="#/history/${encodeURIComponent(c.item)}">${esc(c.item)}</a> ${doseTag(c.dose_tag)}${c.not_decomposed ? ` <span class="chip warn">ingredients not decomposed</span>` : ""}</td>
          <td class="small muted">${esc(c.via.join(", "))}</td><td class="num">${c.lag_h} h</td><td>${esc(c.window)}</td>
          <td class="num">${c.history.co_occurrences ?? 0}</td><td class="num">${c.history.quiet ?? "–"}</td><td>${badge(c.confidence)}</td></tr>`).join("")}
        </table>${g.candidates.length > 8 ? `<div class="small muted">+ ${g.candidates.length - 8} more</div>` : ""}
      </div>`).join("")}
    <h2>Also in the window</h2>
    <div class="grid3">
      <div class="panel"><h3>Confounders</h3><div class="note">${esc(t.panels.confounders.note)}</div>
        <ul>${t.panels.confounders.items.slice(0, 8).map((c) => `<li class="${c.relevant ? "flag" : ""}">${esc(c.kind)}: ${esc(c.value)} <span class="muted small">(${c.lag_h} h before)</span></li>`).join("") || "<li class='muted'>none logged</li>"}</ul></div>
      <div class="panel"><h3>Medications</h3><div class="note">${esc(t.panels.medications.note)}</div>
        <ul>${t.panels.medications.items.map((m) => `<li>${esc(m.medication)} ${esc(m.dose)} <span class="muted small">(${m.closest_lag_h} h before${m.doses_in_window > 1 ? `, ${m.doses_in_window} doses` : ""})</span></li>`).join("") || "<li class='muted'>none</li>"}</ul></div>
      <div class="panel"><h3>Possible interactions</h3><div class="note">${esc(t.panels.interactions.note)}</div>
        <ul>${t.panels.interactions.items.map((x) => `<li><b>${esc(x.ingredient)} + ${esc(x.medication)}</b> ${badge(x.severity)}<br><span class="small">${esc(x.note)}</span></li>`).join("") || "<li class='muted'>none live</li>"}</ul></div>
    </div>
    ${prov(t)}${disclaimer()}`;
  if ($("#instead")) api(`/api/substitutes?${qs({ ingredient: top.item, person: e.person })}`).then((s) => { $("#instead").innerHTML = substitutesHtml(s); }).catch(() => { $("#instead").innerHTML = ""; });
}

// ------------------------------------------------------------------ meal verdict (5.2)
async function pMeal(id) {
  let c;
  try { c = await api(`/api/meals/${encodeURIComponent(id)}/check?${qs({ person: curPerson() })}`); }
  catch { c = await api(`/api/meals/${encodeURIComponent(id)}/check`); }
  const vclass = { "strong match": "v-strong", "partial match": "v-partial" }[c.verdict] || "";
  view.innerHTML = `
    <div class="eyebrow">${fmtDT(c.meal.at)} · eaten by ${esc(c.meal.eaters.join(", "))}</div>
    <h1>${esc(cap(c.meal.label))}</h1>
    <p class="muted">${esc(c.meal.foods.join(" · "))}</p>
    <div class="card verdict ${vclass}">
      <div class="eyebrow">Meal verdict for ${esc(c.person_name)}</div>
      <div class="big">${esc(cap(c.verdict))}</div>
      <div>${esc(c.reason)}</div>
      ${c.named_suspects.length ? `<div style="margin-top:.4rem">${c.named_suspects.map((s) => `<span class="chip">${esc(s.item)} · #${s.rank} · score ${s.score}</span>`).join("")}</div>` : ""}
      ${c.first_time_faces.length ? `<div class="small" style="margin-top:.4rem">First-time faces (no history yet): ${c.first_time_faces.map((f) => `<span class="chip warn">${esc(f.item)} <span class="muted">via ${esc(f.via.join(", "))}</span></span>`).join("")}</div>` : ""}
      <div class="row small" style="margin-top:.6rem"><a href="#/household/${c.meal.id}">Compare the household for this meal →</a></div>
    </div>
    <h2>Episodes in the 72 hours after</h2>
    ${c.episodes_after.length ? `<table><tr><th>symptom</th><th>when</th><th class="num">lag</th><th>verdict</th><th></th></tr>
      ${c.episodes_after.map((e) => `<tr><td>${esc(e.symptom)}</td><td>${fmtDT(e.started_at)}</td><td class="num">${e.lag_h} h</td><td>${esc(e.verdict)}</td><td><a href="#/trace/${e.episode_id}">trace →</a></td></tr>`).join("")}</table>`
      : `<p class="muted">None recorded. That is not proof the meal was safe.</p>`}
    <h2>This meal's ingredients against the long-term ranking</h2>
    <table><tr><th>ingredient</th><th>via</th><th>status</th>${Object.keys(c.ingredients[0]?.per_symptom || {}).map((s) => `<th>${esc(s)}</th>`).join("")}</tr>
    ${c.ingredients.map((it) => `<tr><td><a href="#/history/${encodeURIComponent(it.item)}">${esc(it.item)}</a></td><td class="small muted">${esc(it.via.join(", "))}</td>
      <td>${it.on_suspect_list ? `<span class="chip warn">on suspect list</span>` : it.first_time_face ? `<span class="chip">first-time face</span>` : `<span class="muted small">known</span>`}</td>
      ${Object.values(it.per_symptom).map((h) => `<td class="small">${h.rank ? `#${h.rank} ` : ""}${h.co_occurrences} co-occ / ${h.quiet ?? 0} quiet ${badge(h.confidence)}</td>`).join("")}</tr>`).join("")}
    </table>
    ${prov(c)}${disclaimer()}`;
}

// ------------------------------------------------------------------ ranking (5.3) + cross-symptom (5.9)
async function pRanking() {
  const pid = curPerson();
  const [r, x] = await Promise.all([api(`/api/ranking?${qs({ person: pid })}`), api(`/api/cross-symptom?${qs({ person: pid })}`)]);
  view.innerHTML = `
    <h1>Suspects for ${esc(r.person_name)}</h1>
    <p class="muted">Per symptom, from ${esc(r.person_name)}'s own diary only. Every row shows its evidence: co-occurrences and quiet exposures.</p>
    ${r.groups.length ? "" : `<div class="card muted">No symptom episodes logged — nothing to rank.</div>`}
    <div class="grid2">${r.groups.map((g) => `
      <div class="card"><div class="row" style="justify-content:space-between"><h3>${esc(cap(g.symptom))}</h3>
        <span class="small muted">${g.episodes} episode(s) · ${g.attribution_window_h} h window</span></div>
      ${g.insufficient ? `<p>${badge("insufficient data")} <span class="small muted">${esc(g.note)}</span></p>
        <div class="small">${g.episode_ids.map((id) => `<a href="#/trace/${id}">trace episode →</a>`).join(" · ")}</div>`
      : `<table><tr><th>#</th><th>suspect</th><th>score</th><th class="num">co-occ.</th><th class="num">quiet</th><th class="num">lift</th><th>confidence</th></tr>
        ${g.suspects.map((s, i) => `<tr class="${i === 0 ? "top1" : ""}"><td>${s.rank}</td>
          <td><a href="#/history/${encodeURIComponent(s.item)}" title="safe history">${esc(s.item)}</a>${["medium", "high"].includes(s.confidence) && s.kind !== "food" ? ` <button class="linkbtn small" title="What instead? Swaps checked against your history" onclick="whatInstead('${esc(s.item)}')">instead?</button>` : ""}${s.co_suspect_flag ? ` <span class="chip warn" title="also a suspect for another symptom">×2</span>` : ""}${s.not_decomposed ? ` <span class="chip warn">food-level</span>` : ""}</td>
          <td><div class="bar" title="${s.score}"><i style="width:${Math.min(100, s.score * 100)}%"></i></div></td>
          <td class="num">${s.co_occurrences}${doseLine(s.dose_weighted, s)}</td><td class="num">${s.quiet}<div>${evid(s.co_occurrences, s.quiet)}</div></td><td class="num">${s.lift}</td><td>${badge(s.confidence)}</td></tr>`).join("")}
        </table>${g.discounted_episodes.length ? `<div class="small muted">${g.discounted_episodes.length} episode(s) counted at 0.7 (confounder discount)</div>` : ""}`}
      </div>`).join("")}</div>
    <h2>Cross-symptom patterns</h2>
    <div class="grid2">
      <div class="card"><h3>Shared suspects</h3>
        ${x.shared_suspects.length ? x.shared_suspects.map((s) => `<div style="margin:.3rem 0"><b>${esc(s.item)}</b>: ${s.legs.map((l) => `${esc(l.symptom)} #${l.rank} (${l.co_occurrences} co-occ, ${l.quiet} quiet) ${badge(l.confidence)}`).join(" · ")}</div>`).join("") : `<p class="muted">None.</p>`}
        ${x.insufficient_legs.length ? `<div class="small muted" style="margin-top:.5rem">Insufficient data: ${x.insufficient_legs.map((l) => `${esc(l.item)} for ${esc(l.symptoms.join(" / "))}`).join("; ")}</div>` : ""}
      </div>
      <div class="card"><h3>Symptoms that co-occur (within 24 h)</h3>
        <table><tr><th>pair</th><th class="num">count</th><th class="num">expected</th><th>status</th></tr>
        ${x.co_occurring_pairs.map((p) => `<tr><td>${esc(p.symptoms.join(" + "))}</td><td class="num">${p.count}</td><td class="num">${p.expected}</td><td class="small">${esc(p.status)}</td></tr>`).join("")}</table>
      </div>
    </div>
    ${prov(r, x)}${disclaimer()}`;
}

// ------------------------------------------------------------------ safe history (5.5)
async function pHistory(item) {
  const h = await api(`/api/safe-history?${qs({ item, person: curPerson() })}`);
  view.innerHTML = `
    <h1>Safe history: ${esc(item)}</h1>
    <p class="muted">${esc(h.person_name)} · ${h.appearances} appearance(s) · ${h.quiet} with no episode in 72 h · ${h.followed} followed by an episode. ${esc(h.note)}</p>
    <table><tr><th>when</th><th>meal</th><th>via</th><th>what followed (72 h)</th></tr>
    ${h.rows.map((r) => `<tr><td>${fmtDT(r.at)}</td><td><a href="#/meal/${r.meal_id}">${esc(r.label)}</a></td><td class="small">${esc(r.via.join(", "))}</td>
      <td>${r.followed_by.length ? r.followed_by.map((f) => `<a href="#/trace/${f.episode_id}">${esc(f.symptom)} +${f.lag_h} h</a>`).join(", ") : `<span class="muted">${esc(r.status)}</span>`}</td></tr>`).join("")}
    </table>${prov(h)}${disclaimer()}`;
}

// ------------------------------------------------------------------ household (5.6)
async function pHousehold(mealId) {
  const tl = await api("/api/timeline");
  const shared = tl.days.flatMap((d) => d.entries).filter((e) => e.type === "meal" && e.people.length > 1);
  mealId = mealId || shared.find((m) => /hotpot/i.test(m.label))?.id || shared[0]?.id;
  const ing = new URLSearchParams(location.hash.split("?")[1] || "").get("ingredient");
  const h = ing ? await api(`/api/household?${qs({ ingredient: ing })}`) : await api(`/api/household?${qs({ meal_id: mealId })}`);
  view.innerHTML = `
    <h1>Household compare</h1>
    <p class="muted">Same exposure, different people. Each column is computed from that person's own diary — never pooled.</p>
    <div class="row"><div><label>Shared meal</label><select id="hh-meal">${shared.map((m) => `<option value="${m.id}" ${m.id === mealId && !ing ? "selected" : ""}>${fmtD(m.at)} ${fmtT(m.at)} — ${esc(m.label)}</option>`).join("")}</select></div>
      <div><label>…or an ingredient</label><input id="hh-ing" placeholder="e.g. shrimp" value="${esc(ing || "")}"></div><button class="btn" id="hh-go">Compare</button></div>
    ${h.mode === "meal" ? `
      <div class="card"><h3>${esc(cap(h.meal.label))} <span class="muted small">${fmtDT(h.meal.at)}</span></h3><div class="small muted">${esc(h.meal.foods.join(" · "))}</div></div>
      <div class="grid3">${h.people.map((p) => `
        <div class="card"><h3>${esc(p.name)} <span class="muted small">${esc(p.role)}</span></h3>
          ${p.skipped.length ? `<div class="small muted">skipped: ${esc(p.skipped.join(", "))}</div>` : ""}
          <div style="margin:.3rem 0">${p.episodes_after.length ? p.episodes_after.map((e) => `<a class="chip warn" href="#/trace/${e.episode_id}">${esc(e.symptom)} +${e.lag_h} h</a>`).join("") : `<span class="chip">no episode in 72 h</span>`}</div>
          <table>${p.scores.map((s) => `<tr><td><b>${esc(s.item)}</b> <span class="small muted">for ${esc(s.symptom)}</span></td><td>${esc(s.status)}<div class="small muted">${esc(s.detail || "")}${s.co_occurrences !== undefined && s.status !== "did not eat it" ? ` · ${s.co_occurrences} co-occ / ${s.quiet} quiet` : ""}</div></td></tr>`).join("")}</table>
        </div>`).join("")}</div>`
    : `<div class="grid3">${h.people.map((p) => `<div class="card"><h3>${esc(p.name)}</h3>
        <div class="small">${p.exposures.length} exposure(s) to ${esc(h.ingredient)}</div>
        <ul class="small">${p.exposures.map((x) => `<li>${fmtDT(x.at)} ${esc(x.label)} → ${x.episodes_after.map((e) => esc(e.symptom) + " +" + e.lag_h + "h").join(", ") || "<span class='muted'>nothing</span>"}</li>`).join("")}</ul>
        <table>${p.scores.map((s) => `<tr><td>${esc(s.symptom)}</td><td>${esc(s.status)} <span class="small muted">${esc(s.detail || "")}</span></td></tr>`).join("")}</table></div>`).join("")}</div>`}
    <p class="small muted">${esc(h.note)}</p>${prov(h)}${disclaimer()}`;
  $("#hh-go").onclick = () => {
    const i = $("#hh-ing").value.trim();
    location.hash = i ? `#/household/?ingredient=${encodeURIComponent(i)}` : `#/household/${$("#hh-meal").value}`;
  };
  $("#hh-meal").onchange = () => { $("#hh-ing").value = ""; $("#hh-go").click(); };
}

// ------------------------------------------------------------------ before eating (5.8)
async function pCheck(prefill) {
  view.innerHTML = `
    <h1>Before eating: has this hurt <i>me</i> before?</h1>
    <p class="muted">Checks only ${esc(personName(curPerson()))}'s own history, medications and active plans. It never says "safe".</p>
    <div class="row"><div><label>Food, ingredient or barcode</label><input id="fc-item" list="foods" placeholder="shrimp, steamed rice, 6901234567892…" value="${esc(prefill || "")}" style="min-width:280px"></div>
      <button class="btn primary" id="fc-go">Check</button></div>
    <datalist id="foods">${state.status.foods.map((f) => `<option value="${esc(f)}">`).join("")}</datalist>
    <div id="fc-out"></div>`;
  const go = async () => {
    const item = $("#fc-item").value.trim(); if (!item) return;
    const f = await api(`/api/forward?${qs({ item, person: curPerson() })}`);
    const cls = f.verdict.startsWith("breaks") ? "v-plan" : f.verdict.startsWith("top") ? "v-top" : f.verdict.startsWith("suspect") ? "v-suspect" : "";
    $("#fc-out").innerHTML = `
      <div class="card verdict ${cls}">
        <div class="eyebrow">${esc(f.person_name)} · ${esc(f.item)}${f.product ? ` · ${esc(f.product.brand)} (scanned)` : ""}</div>
        <div class="big">${esc(cap(f.verdict))}</div>
        ${f.plan_warning ? `<div class="warnbox">On an active elimination plan (started ${fmtD(f.plan_warning[0].started_at)}). Eating it breaks the plan.</div>` : ""}
        ${f.interaction_warnings.map((w) => `<div class="warnbox"><b>Possible interaction:</b> ${esc(w.ingredient)} + ${esc(w.medication)} ${badge(w.severity)} — ${esc(w.note)}</div>`).join("")}
        <table style="margin-top:.5rem"><tr><th>ingredient</th><th>verdict</th><th class="num">times eaten</th><th>evidence</th></tr>
        ${f.per_ingredient.map((p) => `<tr><td><a href="#/history/${encodeURIComponent(p.ingredient)}">${esc(p.ingredient)}</a></td><td>${esc(p.verdict)}</td><td class="num">${p.exposures}</td>
          <td class="small">${p.suspect_for.map((s) => `${esc(s.symptom)} #${s.rank}: ${s.co_occurrences} co-occ, ${s.quiet} quiet ${badge(s.confidence)}`).join("<br>") || "—"}</td></tr>`).join("")}</table>
        <div class="small muted" style="margin-top:.4rem">${esc(f.note)}</div>
      </div>${disclaimer()}`;
  };
  $("#fc-go").onclick = go; $("#fc-item").onkeydown = (e) => e.key === "Enter" && go();
  if (prefill) go();
}

// ------------------------------------------------------------------ log page (6.1, 6.3, 6.8)
async function pLog(tab) {
  tab = tab || "meal";
  const persons = state.status.persons;
  const symptoms = state.status.symptoms;
  view.innerHTML = `
    <h1>${tab === "sick" ? "I feel sick" : "Log it"}</h1>
    <div class="tabs">${[["sick", "I feel sick"], ["meal", "Meal"], ["quick", "Quick (text / voice)"], ["scan", "Scan"], ["photo", "Photo"], ["episode", "Episode"], ["med", "Medication"], ["conf", "Context"]]
      .map(([k, l]) => `<button class="${k === tab ? "on" : ""}" onclick="location.hash='#/log/${k}'">${l}</button>`).join("")}</div>
    <div id="logbody" class="card"></div><div id="logout"></div>`;
  const body = $("#logbody");
  const who = curPerson();
  if (tab === "sick") {
    body.innerHTML = `<p class="muted">Creates an episode now and traces it immediately.</p>
      <div class="row"><div><label>Symptom</label><select id="s-sym">${symptoms.map((s) => `<option>${esc(s)}</option>`).join("")}</select></div>
      <div><label>Severity <span id="s-sv">3</span>/5</label><input type="range" id="s-sev" min="1" max="5" value="3"></div>
      <div><label>Started</label><input type="datetime-local" id="s-at" value="${nowLocal()}"></div>
      <button class="btn danger" id="s-go">Trace it</button></div>`;
    $("#s-sev").oninput = (e) => ($("#s-sv").textContent = e.target.value);
    $("#s-go").onclick = async () => {
      const r = await api("/api/feel-sick", { json: { person: who, symptom: $("#s-sym").value, severity: +$("#s-sev").value, started_at: $("#s-at").value } });
      await loadStatus(); location.hash = `#/trace/${r.episode_id}`;
    };
  } else if (tab === "meal" || tab === "scan") {
    const foods = [];
    body.innerHTML = `
      ${tab === "scan" ? `<div class="row"><button class="btn primary" id="bc-cam">📷 Scan with camera</button><div><label>Barcode (type or use a USB scanner)</label><input id="bc" placeholder="6901234567892"></div><button class="btn" id="bc-go">Look up</button></div>
      <div id="bc-view"></div><div id="bc-out"></div><p class="small muted">Decoded on this device; the camera image never leaves the browser and the code is looked up in the bundled offline product table.</p><hr style="border:0;border-top:1px solid var(--line)">` : ""}
      <div class="row">
        <div><label>Who ate</label>${persons.map((p) => `<label style="display:inline-flex;gap:.25rem;margin-right:.6rem;color:var(--ink)"><input type="checkbox" class="m-p" value="${p.id}" ${p.id === who ? "checked" : ""}>${esc(p.name)}</label>`).join("")}</div>
        <div><label>When</label><input type="datetime-local" id="m-at" value="${nowLocal()}"></div>
        <div><label>Meal</label><select id="m-type"><option value="">auto</option><option>breakfast</option><option>lunch</option><option>dinner</option><option>snack</option></select></div>
      </div>
      <label>Foods (press Enter after each)</label>
      <div class="row"><input id="m-food" list="foods2" placeholder="e.g. shrimp dumplings" style="min-width:260px"><button class="btn" id="m-add">Add</button><button class="btn" id="m-reuse">Reuse last meal</button></div>
      <datalist id="foods2">${state.status.foods.map((f) => `<option value="${esc(f)}">`).join("")}</datalist>
      <div id="m-foods" style="margin:.4rem 0"></div>
      <label>Note</label><input id="m-note" style="width:100%">
      <div id="m-warn"></div>
      <div class="row" style="margin-top:.6rem"><button class="btn primary" id="m-save">Save meal</button><span class="small muted">Ingredient level is never required.</span></div>`;
    const render = () => {
      $("#m-foods").innerHTML = foods.map((f, i) => `<span class="chip x" data-i="${i}" title="remove">${esc(f)} ×</span>`).join("") || `<span class="muted small">No foods yet.</span>`;
      $("#m-foods").querySelectorAll(".chip").forEach((c) => (c.onclick = () => { foods.splice(+c.dataset.i, 1); render(); }));
      preview();
    };
    let warnings = [];
    const preview = async () => {
      if (!foods.length) { $("#m-warn").innerHTML = ""; warnings = []; return; }
      const ppl = [...view.querySelectorAll(".m-p:checked")].map((c) => c.value);
      const all = await Promise.all(ppl.map((p) => api("/api/log/meal/preview", { json: { person: p, foods } }).then((r) => r.warnings.map((w) => ({ ...w, who: personName(p) })))));
      warnings = all.flat();
      $("#m-warn").innerHTML = warnings.map((w) => `<div class="warnbox">⚠ <b>${esc(w.who)}:</b> ${esc(w.message)}</div>`).join("");
      $("#m-save").textContent = warnings.length ? "Log anyway" : "Save meal";
    };
    const add = () => { const v = $("#m-food").value.trim().toLowerCase(); if (v) { foods.push(v); $("#m-food").value = ""; render(); } };
    $("#m-add").onclick = add; $("#m-food").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } };
    view.querySelectorAll(".m-p").forEach((c) => (c.onchange = preview));
    $("#m-reuse").onclick = async () => { const m = await api(`/api/log/last-meal?person=${who}`); if (m.foods) { foods.splice(0, foods.length, ...m.foods); render(); } };
    $("#m-save").onclick = async () => {
      const ppl = [...view.querySelectorAll(".m-p:checked")].map((c) => c.value);
      if (!ppl.length || !foods.length) return showError("Pick who ate and at least one food.");
      const r = await api("/api/log/meal", { json: { persons: ppl, foods, at: $("#m-at").value, meal_type: $("#m-type").value || null, note: $("#m-note").value } });
      $("#logout").innerHTML = `<div class="okbox">Saved. ${r.plan_breaks_recorded.length ? `<b>Plan break recorded</b> for the elimination check. ` : ""}<a href="#/meal/${r.meal_id}">Open the meal →</a></div>`;
      foods.length = 0; render(); await loadStatus();
    };
    if (tab === "scan") {
      const out = $("#bc-out");
      const lookup = async (code) => {
        if (!code) return;
        const r = await api(`/api/log/barcode/${encodeURIComponent(code)}`);
        if (r.found) {
          out.innerHTML = `<div class="card confirm"><b>${esc(r.brand)} ${esc(r.food)}</b> <span class="muted small">${esc(code)}</span>
            <div class="small">Ingredients: ${esc(r.ingredients.join(", "))}</div>
            <div class="row" style="margin-top:.4rem"><button class="btn primary" id="bc-ok">Add to meal</button><button class="btn" id="bc-no">Cancel</button></div></div>`;
          $("#bc-ok").onclick = async () => {
            await api("/api/log/scan", { json: { barcode: code } });
            foods.push(r.food); render(); await loadStatus();
            out.innerHTML = `<div class="okbox">${esc(r.food)} added to the meal (ingredients linked).</div>`;
          };
        } else {
          out.innerHTML = `<div class="card confirm"><b>Unknown barcode</b> <span class="muted small">${esc(code)}</span>
            <div class="small">Not in the offline table. Name it and it will trace at food level.</div>
            <div class="row" style="margin-top:.4rem"><input id="bc-name" placeholder="what is it?"><button class="btn primary" id="bc-ok">Add as food</button><button class="btn" id="bc-no">Cancel</button></div></div>`;
          $("#bc-ok").onclick = () => {
            const v = $("#bc-name").value.trim().toLowerCase(); if (!v) return;
            foods.push(v); render(); out.innerHTML = `<div class="okbox">${esc(v)} added (food level, no product record).</div>`;
          };
        }
        $("#bc-no").onclick = () => (out.innerHTML = `<div class="muted small">Cancelled; nothing was saved.</div>`);
      };
      $("#bc-go").onclick = () => lookup($("#bc").value.trim());
      $("#bc").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); lookup($("#bc").value.trim()); } };
      $("#bc-cam").onclick = () => cameraScan($("#bc-view"), (code) => { $("#bc").value = code; lookup(code); });
    }
    render();
  } else if (tab === "photo") {
    photoTab(body, who);
  } else if (tab === "quick") {
    body.innerHTML = `<label>Say or type what happened</label>
      <textarea id="nl" placeholder="noodles and a cola at lunch, bloated by three"></textarea>
      <div class="row"><button class="btn primary" id="nl-go">Make a draft</button><button class="btn" id="nl-mic">🎙 Voice</button>
      <span class="small muted">Parsed locally by rules; nothing is saved until you confirm.</span></div><div id="nl-out"></div>`;
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    $("#nl-mic").onclick = () => {
      if (!SR) return showError("Speech recognition is not available in this browser.");
      const r = new SR(); r.lang = "en-US"; r.onresult = (e) => { $("#nl").value = e.results[0][0].transcript; }; r.start();
    };
    $("#nl-go").onclick = async () => {
      const d = await api("/api/log/parse", { json: { text: $("#nl").value, person: who } });
      $("#nl-out").innerHTML = `<div class="card"><h3>Draft — check before saving</h3>
        ${d.meal ? `<div>🍽 <b>${esc(d.meal.meal_type)}</b> ${fmtDT(d.meal.at)}: ${d.meal.foods.map((f) => `<span class="chip ${f.note ? "warn" : ""}">${esc(f.food)}${f.note ? " · " + esc(f.note) : ""}</span>`).join("")}</div>` : `<div class="muted">No meal found.</div>`}
        ${d.episode ? `<div>⚠ <b>${esc(d.episode.symptom)}</b> at ${fmtDT(d.episode.started_at)}</div>` : ""}
        ${(d.warnings || []).map((w) => `<div class="warnbox">${esc(w.message)}</div>`).join("")}
        <div class="row" style="margin-top:.5rem"><button class="btn primary" id="nl-ok">Confirm and save</button></div></div>`;
      $("#nl-ok").onclick = async () => {
        const r = await api("/api/log/confirm", { json: { draft: d } });
        $("#nl-out").innerHTML = `<div class="okbox">Saved. ${r.episode ? `<a href="#/trace/${r.episode.episode_id}">Trace the episode →</a>` : ""}</div>`;
      };
    };
  } else if (tab === "episode") {
    body.innerHTML = `<div class="row"><div><label>Symptom</label><input id="e-sym" list="syms" value="bloating"><datalist id="syms">${symptoms.map((s) => `<option>${esc(s)}</option>`).join("")}</datalist></div>
      <div><label>Severity <span id="e-sv">3</span>/5</label><input type="range" id="e-sev" min="1" max="5" value="3"></div>
      <div><label>Started</label><input type="datetime-local" id="e-at" value="${nowLocal()}"></div>
      <div><label>Duration (min)</label><input type="number" id="e-dur" style="width:6rem"></div></div>
      <label>Note</label><input id="e-note" style="width:100%"><div class="row" style="margin-top:.6rem"><button class="btn primary" id="e-save">Save episode</button></div>`;
    $("#e-sev").oninput = (e) => ($("#e-sv").textContent = e.target.value);
    $("#e-save").onclick = async () => {
      const r = await api("/api/log/episode", { json: { person: who, symptom: $("#e-sym").value, severity: +$("#e-sev").value, started_at: $("#e-at").value, duration_min: +$("#e-dur").value || null, note: $("#e-note").value } });
      await loadStatus(); $("#logout").innerHTML = `<div class="okbox">Saved. <a href="#/trace/${r.episode_id}">Trace it →</a></div>`;
    };
  } else if (tab === "med") {
    body.innerHTML = `<div class="row"><div><label>Medication</label><input id="d-name" placeholder="ibuprofen"></div><div><label>Dose</label><input id="d-dose" placeholder="400 mg"></div>
      <div><label>Category (optional)</label><input id="d-cat" placeholder="NSAID, statin…"></div><div><label>When</label><input type="datetime-local" id="d-at" value="${nowLocal()}"></div></div>
      <div class="row" style="margin-top:.6rem"><button class="btn primary" id="d-save">Save</button></div>`;
    $("#d-save").onclick = async () => { await api("/api/log/medication", { json: { person: who, medication: $("#d-name").value, dose: $("#d-dose").value, category: $("#d-cat").value || null, at: $("#d-at").value } }); $("#logout").innerHTML = `<div class="okbox">Saved.</div>`; };
  } else if (tab === "conf") {
    const me = persons.find((p) => p.id === who);
    body.innerHTML = `<div class="row"><div><label>Kind</label><select id="c-kind"><option>sleep</option><option>stress</option><option>exercise</option><option>weather</option><option>activity</option>${me?.track_menstrual ? "<option>menstrual</option>" : ""}</select></div>
      <div><label>When</label><input type="datetime-local" id="c-at" value="${nowLocal()}"></div></div><div id="c-fields" class="row"></div>
      <div class="row" style="margin-top:.6rem"><button class="btn primary" id="c-save">Save</button><span class="small muted">Context never enters the food ranking.</span></div>`;
    const F = { sleep: [["hours", "number"], ["quality", ["poor", "ok", "good"]]], stress: [["level", ["1", "2", "3", "4", "5"]], ["note", "text"]],
      exercise: [["intensity", ["low", "medium", "high"]], ["duration_min", "number"]], weather: [["temp_c", "number"], ["swing_c", "number"]],
      activity: [["activity", ["alcohol", "late night", "travel", "illness exposure"]]], menstrual: [["cycle_day", "number"], ["phase", ["menstrual", "follicular", "ovulation", "luteal"]]] };
    const draw = () => { $("#c-fields").innerHTML = F[$("#c-kind").value].map(([k, t]) => `<div><label>${k}</label>${Array.isArray(t) ? `<select data-f="${k}">${t.map((o) => `<option>${o}</option>`).join("")}</select>` : `<input data-f="${k}" type="${t}" step="any">`}</div>`).join(""); };
    $("#c-kind").onchange = draw; draw();
    $("#c-save").onclick = async () => {
      const props = {}; view.querySelectorAll("[data-f]").forEach((el) => { const v = el.value; props[el.dataset.f] = el.type === "number" || /^[0-9.]+$/.test(v) ? +v : v; });
      await api("/api/log/confounder", { json: { person: who, kind: $("#c-kind").value, at: $("#c-at").value, ...props } }); $("#logout").innerHTML = `<div class="okbox">Saved.</div>`;
    };
  }
}

// ------------------------------------------------------------------ planner (6.4) + elimination check (5.4)
async function pPlanner() {
  const pid = curPerson();
  const [s, p] = await Promise.all([api(`/api/plans/suggest?${qs({ person: pid })}`), api(`/api/plans?${qs({ person: pid })}`)]);
  view.innerHTML = `
    <h1>Elimination &amp; reintroduction</h1>
    <p class="muted">One active cut per symptom. Lengths are suggestions, not prescriptions. Breaks are found from the diary itself.</p>
    <h2>Suggestions from the ranking</h2>
    <div class="grid2">${s.suggestions.map((g) => `<div class="card"><h3>Cut ${esc(g.ingredient)} <span class="muted small">for ${esc(g.symptom)}</span></h3>
      <div class="small">${esc(g.why)}</div>
      <div class="row" style="margin-top:.5rem"><div><label>Start</label><input type="date" class="pl-start" value="${nowLocal().slice(0, 10)}"></div><div><label>Days</label><input type="number" class="pl-days" value="${g.suggested_cut_days}" style="width:5rem"></div>
      <button class="btn primary pl-go" data-ing="${esc(g.ingredient)}" data-sym="${esc(g.symptom)}" ${g.blocked ? "disabled title='a cut for this symptom is already active'" : ""}>Start plan</button></div></div>`).join("") || `<p class="muted">No medium-or-better #1 suspects yet.</p>`}</div>
    <h2>Plans</h2>
    ${p.plans.map((x) => `<div class="card"><div class="row" style="justify-content:space-between"><h3>${esc(cap(x.ingredient))} for ${esc(x.symptom)} — <span class="badge">${esc(x.phase)}</span></h3>
      <span class="small muted">started ${fmtD(x.started_at)} · cut ends ${fmtD(x.cut_ends)}</span></div>
      ${x.verdict ? `<div class="okbox"><b>Verdict:</b> ${esc(x.verdict)}</div>` : ""}
      ${x.breaks.length ? `<div class="warnbox">Broken on ${x.breaks.map((b) => fmtDT(b.at)).join(", ")}</div>` : `<div class="small muted">No ${esc(x.ingredient)} found in the diary during the cut.</div>`}
      <table style="margin-top:.4rem"><tr><th>stage</th><th>portion</th><th>due</th><th>logged</th><th>episodes in 72 h</th><th></th></tr>
      ${x.stages.map((st) => `<tr><td>${st.stage}</td><td>${esc(st.portion)}</td><td>${fmtD(st.due)}</td><td>${st.logged_at ? fmtDT(st.logged_at) : "—"}</td>
        <td>${st.attached_episodes.map((e) => `<a href="#/trace/${e.episode_id}">${esc(e.symptom)} +${e.lag_h} h</a>`).join(", ") || "—"}</td>
        <td>${x.status === "active" && !st.logged_meal ? `<button class="btn small st-go" data-plan="${x.id}" data-stage="${st.stage}">Log re-challenge</button>` : ""}</td></tr>`).join("")}</table>
      ${x.status === "active" ? `<div class="row" style="margin-top:.5rem"><button class="btn small pl-close" data-plan="${x.id}">Close plan &amp; get verdict</button>
        <a class="small" href="#" onclick="runElim('${esc(x.ingredient)}','${x.started_at.slice(0, 10)}');return false">Run elimination check →</a></div>` : ""}
    </div>`).join("") || `<p class="muted">No plans yet.</p>`}
    <h2>Elimination check</h2>
    <div class="card"><div class="row"><div><label>Ingredient</label><input id="el-ing" value="shrimp"></div><div><label>Cut since</label><input type="date" id="el-since" value="2026-11-25"></div>
      <button class="btn primary" id="el-go">Did cutting it help?</button></div><div id="el-out"></div></div>
    ${disclaimer()}`;
  view.querySelectorAll(".pl-go").forEach((b) => (b.onclick = async () => {
    const card = b.closest(".card");
    await api("/api/plans", { json: { person: pid, ingredient: b.dataset.ing, symptom: b.dataset.sym, start: $(".pl-start", card).value, cut_days: +$(".pl-days", card).value } });
    route();
  }));
  view.querySelectorAll(".st-go").forEach((b) => (b.onclick = async () => { await api(`/api/plans/${b.dataset.plan}/stage`, { json: { stage: +b.dataset.stage } }); route(); }));
  view.querySelectorAll(".pl-close").forEach((b) => (b.onclick = async () => { try { await api(`/api/plans/${b.dataset.plan}/close`, { method: "POST" }); route(); } catch (e) { showError(e); } }));
  $("#el-go").onclick = () => runElim($("#el-ing").value, $("#el-since").value);
}
async function runElim(ing, since) {
  $("#el-ing").value = ing; $("#el-since").value = since;
  const r = await api(`/api/elimination?${qs({ ingredient: ing, since: since + "T00:00", person: curPerson() })}`);
  $("#el-out").innerHTML = `<div class="card verdict ${r.verdict.startsWith("supports") ? "v-strong" : r.verdict.startsWith("downgraded") ? "v-partial" : ""}">
    <div class="big">${esc(cap(r.verdict))}</div><div>${esc(r.reason)}</div>
    ${r.before ? `<table style="margin-top:.4rem"><tr><th></th><th class="num">${esc(r.symptom)} episodes</th><th class="num">per week</th></tr>
      <tr><td>before (${fmtD(r.before.from)} – ${fmtD(r.before.to)})</td><td class="num">${r.before.episodes}</td><td class="num">${r.before.per_week}</td></tr>
      <tr><td>after (${fmtD(r.after.from)} – ${fmtD(r.after.to)})</td><td class="num">${r.after.episodes}</td><td class="num">${r.after.per_week}</td></tr></table>
      <div class="small muted">Zero intake confirmed from the diary: ${r.zero_intake_confirmed ? "yes" : "no"}</div>` : ""}</div>`;
}
window.runElim = runElim;

// ------------------------------------------------------------------ digest (6.7)
async function pDigest() {
  view.innerHTML = `<h1>Weekly digest</h1><p class="muted">Generated locally and stored in the diary so next week can be compared. Nothing is sent anywhere.</p>
    <button class="btn primary" id="dg-go">Generate this week's digest</button><div id="dg-out"></div>`;
  $("#dg-go").onclick = async () => {
    const d = await api("/api/digest", { json: { person: curPerson() } });
    $("#dg-out").innerHTML = `
      <div class="card"><div class="eyebrow">${esc(d.person_name)} · week of ${fmtD(d.week_start)} · compared with ${esc(d.compared_with)}</div>
      <h2>Suspects that moved</h2>${d.moved.length ? `<ul>${d.moved.map((m) => `<li>${esc(m.text)}</li>`).join("")}</ul>` : `<p class="muted">No movement.</p>`}
      <h2>New faces</h2>${d.new_faces.length ? d.new_faces.map((n) => `<span class="chip">${esc(n.item)} · ${esc(n.symptom)} #${n.rank}</span>`).join("") : `<p class="muted">None.</p>`}
      ${d.closed_plans.length ? `<h2>Plans closed</h2><ul>${d.closed_plans.map((p) => `<li>${esc(p.ingredient)}: ${esc(p.verdict)}</li>`).join("")}</ul>` : ""}
      <h2>Watch next week</h2><ul>${d.watch.map((w) => `<li>${esc(w.text)}</li>`).join("") || "<li class='muted'>Nothing.</li>"}</ul></div>${disclaimer()}`;
  };
}

// ------------------------------------------------------------------ export & share (6.6, 6.9)
async function pShare() {
  const pid = curPerson();
  view.innerHTML = `
    <h1>Export &amp; share</h1>
    <div class="grid2">
      <div class="card"><h3>One-page doctor export</h3><p class="small muted">Top-5 tables, timelines, plans, interactions, confounder notes and the disclaimer. Generated on this device.</p>
        <label style="display:inline-flex;gap:.3rem;color:var(--ink)"><input type="checkbox" id="anon"> anonymous</label>
        <div class="row" style="margin-top:.5rem"><button class="btn primary" id="ex-pdf">Open PDF</button><button class="btn" id="ex-html">Printable HTML</button></div></div>
      <div class="card"><h3>The diary file</h3><p class="small muted">Your whole diary is one <span class="mono">.rl</span> file — hand it to a doctor, a family member or an agent.</p>
        <div class="row"><a class="btn" href="/api/diary/export">Download mysick.rl</a><a class="btn" href="/api/diary/snapshot" title="JSON of the raw diary graph; open it in the zero-install browser demo">Snapshot for the browser demo</a><a class="linkbtn" href="/wasm/" target="_blank">Open the browser demo →</a></div>
        <label>Open someone's .rl (read-only until you adopt it)</label><input type="file" id="imp" accept=".rl">
        <label>Merge another .rl into mine</label><input type="file" id="mrg" accept=".rl"><div id="mrg-out"></div></div>
      <div class="card"><h3>Agent access</h3><p class="small">Run <span class="mono">python -m src.mcp.server</span> and ask, for example, "what was last week's top suspect for bloating?". Every tool works offline on the same file.</p></div>
    </div>`;
  const exp = (fmt) => window.open(`/api/export?${qs({ person: pid, fmt, anonymous: $("#anon").checked ? "true" : "" })}`, "_blank");
  $("#ex-pdf").onclick = () => exp("pdf"); $("#ex-html").onclick = () => exp("html");
  $("#imp").onchange = async (e) => { const f = e.target.files[0]; if (!f) return; await api("/api/diary/import", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream" } }); await loadStatus(); location.hash = "#/timeline"; };
  $("#mrg").onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const r = await api("/api/diary/merge", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream" } });
    $("#mrg-out").innerHTML = `<div class="okbox">Merged: ${r.meals.added} meal(s) added, ${r.meals.already_present} already present, ${r.episodes_added} episode(s) added. Persons matched by name: ${r.persons.matched_by_name}.</div>
      ${r.conflicts.map((c) => `<div class="warnbox">Conflict at ${fmtDT(c.at)}: mine has ${esc(c.target_foods.join(", "))}; theirs has ${esc(c.source_foods.join(", "))}. ${esc(c.resolution)}</div>`).join("")}`;
    await loadStatus();
  };
}
window.adoptImport = async () => { await api("/api/diary/adopt", { method: "POST" }); await loadStatus(); route(); };
window.closeImport = async () => { await api("/api/diary/close-import", { method: "POST" }); await loadStatus(); route(); };

// ------------------------------------------------------------------ read-only trace subgraph view
async function pGraph(id) {
  const g = await api(`/api/episodes/${encodeURIComponent(id)}/graph`);
  const cols = { Person: 0, Medication: 0, Meal: 1, FoodItem: 2, Ingredient: 3, SymptomEpisode: 4, Symptom: 4 };
  const colors = { Person: "#6b7a75", Medication: "#7b5ea7", Meal: "#c47a12", FoodItem: "#1f6f5c", Ingredient: "#2a7ab0", SymptomEpisode: "#b3261e", Symptom: "#b3261e" };
  const byCol = [[], [], [], [], []];
  g.nodes.forEach((n) => byCol[cols[n.type]].push(n));
  byCol[3].sort((a, b) => (a.rank || 99) - (b.rank || 99));
  const W = 1040, colW = W / 5, rowH = 30;
  const H = Math.max(...byCol.map((c) => c.length)) * rowH + 60;
  const pos = {};
  byCol.forEach((c, ci) => c.forEach((n, i) => { const off = (H - c.length * rowH) / 2; pos[n.id] = { x: ci * colW + 20, y: off + i * rowH + 15 }; }));
  const edges = g.edges.filter((e) => pos[e.from] && pos[e.to]).map((e) => {
    const a = pos[e.from], b = pos[e.to]; const x1 = a.x + 150, x2 = b.x - 4;
    return `<path class="edge ${e.type === "SUSPECT_FOR" ? "s" : ""}" d="M${x1},${a.y} C${(x1 + x2) / 2},${a.y} ${(x1 + x2) / 2},${b.y} ${x2},${b.y}"><title>${esc(e.type)}${e.score ? " " + e.score : ""}</title></path>`;
  }).join("");
  const nodes = g.nodes.map((n) => { const p = pos[n.id]; return `<g><circle cx="${p.x}" cy="${p.y}" r="5" fill="${colors[n.type]}"/><text x="${p.x + 9}" y="${p.y + 4}">${esc(n.label.length > 26 ? n.label.slice(0, 25) + "…" : n.label)}${n.rank ? ` (#${n.rank})` : ""}</text><title>${esc(n.type)}: ${esc(n.label)}</title></g>`; }).join("");
  view.innerHTML = `<h1>Trace subgraph</h1><p class="muted">Read-only view of one trace's candidate subgraph: ${esc(g.episode.person_name)}'s ${esc(g.episode.symptom)} on ${fmtDT(g.episode.started_at)}. Red edges are computed SUSPECT_FOR edges. Never the full graph.</p>
    <div class="row small muted">${["Person / Medication", "Meal", "FoodItem", "Ingredient", "Episode"].map((l) => `<span style="width:${colW - 12}px">${l}</span>`).join("")}</div>
    <div class="card" style="overflow-x:auto"><svg class="graph" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${edges}${nodes}</svg></div>
    <p><a href="#/trace/${g.episode.id}">← back to the trace</a></p>${prov(g)}`;
}

// ------------------------------------------------------------------ trends (v2.1 §10)
function severityChart(t, onlySym) {
  const series = t.series.filter((s) => !onlySym || s.symptom === onlySym);
  const W = 1000, H = 230, L = 34, R = 12, T = 16, B = 26;
  const t0 = new Date(t.start).getTime(), t1 = new Date(t.end).getTime(), span = Math.max(t1 - t0, 1);
  const X = (iso) => L + (W - L - R) * ((new Date(iso).getTime() - t0) / span);
  const Y = (s) => T + (H - T - B) * (5 - s) / 4;
  let g = "";
  t.plans.filter((p) => !onlySym || p.symptom === onlySym).forEach((p) => p.phases.forEach((ph) => {
    const x1 = Math.max(X(ph.from), L), x2 = Math.min(X(ph.to), W - R);
    if (x2 > x1) g += `<rect class="ph ph-${ph.phase}" x="${x1}" y="${T}" width="${x2 - x1}" height="${H - T - B}"><title>${esc(p.ingredient)} plan: ${ph.phase}</title></rect><text class="phl" x="${x1 + 4}" y="${T + 12}">${esc(p.ingredient)} · ${ph.phase}</text>`;
  }));
  for (let s = 1; s <= 5; s++) g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(s)}" y2="${Y(s)}"/><text class="ax" x="${L - 8}" y="${Y(s) + 4}" text-anchor="end">${s}</text>`;
  t.heatmap.forEach((d) => { if (d.weekday === 0) g += `<text class="ax" x="${X(d.day + "T00:00")}" y="${H - 6}">${fmtD(d.day + "T12:00")}</text>`; });
  series.forEach((s) => {
    const pts = s.points;
    if (pts.length > 1) g += `<path fill="none" stroke="${s.color}" stroke-width="2" d="${pts.map((p, i) => `${i ? "L" : "M"}${X(p.at)},${Y(p.severity)}`).join(" ")}"/>`;
    pts.forEach((p) => { g += `<a href="#/trace/${p.id}"><circle cx="${X(p.at)}" cy="${Y(p.severity)}" r="5" fill="${s.color}"><title>${esc(s.symptom)} · ${fmtDT(p.at)} · severity ${p.severity}</title></circle></a>`; });
  });
  return `<svg class="trend" viewBox="0 0 ${W} ${H}" role="img" aria-label="severity over time">${g}</svg>
    <div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.symptom)} (${s.episodes})</span>`).join("")}</div>`;
}

function heatmap(t, metric) {
  const max = metric === "count" ? Math.max(1, ...t.heatmap.map((d) => d.count)) : 5;
  const first = t.heatmap[0]?.weekday ?? 0;
  const cells = Array(first).fill(`<div class="hm empty"></div>`).concat(t.heatmap.map((d) => {
    const v = metric === "count" ? d.count : d.worst;
    return `<div class="hm" style="--a:${v ? 0.18 + 0.82 * v / max : 0}" title="${d.day}: ${d.count} episode(s), worst severity ${d.worst}${d.symptoms.length ? " — " + d.symptoms.join(", ") : ""}"><span>${+d.day.slice(8)}</span>${v ? `<b>${v}</b>` : ""}</div>`;
  }));
  return `<div class="hmgrid">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((x) => `<div class="hmh">${x}</div>`).join("")}${cells.join("")}</div>`;
}

async function pTrends(sym) {
  const pid = curPerson();
  const t = await api(`/api/trends?${qs({ person: pid })}`);
  const metric = sessionStorage.getItem("hm") || "worst";
  sym = sym && t.series.some((s) => s.symptom === sym) ? sym : "";
  view.innerHTML = `
    <h1>Trends for ${esc(t.person_name)}</h1>
    <p class="muted">${esc(t.note)} Shaded bands are elimination-plan phases, so "did cutting it help?" is visible at a glance. Click a dot to trace that episode.</p>
    <div class="row"><div><label>Symptom</label><select id="tr-sym"><option value="">all symptoms</option>${t.series.map((s) => `<option ${s.symptom === sym ? "selected" : ""}>${esc(s.symptom)}</option>`).join("")}</select></div></div>
    <div class="card">${t.series.length ? severityChart(t, sym) : `<p class="muted">No episodes logged.</p>`}</div>
    <div class="row" style="justify-content:space-between"><h2>Calendar</h2>
      <div class="tabs" style="border:0;margin:0"><button class="${metric === "worst" ? "on" : ""}" data-m="worst">worst severity</button><button class="${metric === "count" ? "on" : ""}" data-m="count">episode count</button></div></div>
    <div class="card">${heatmap(sym ? { ...t, heatmap: t.heatmap.map((d) => ({ ...d, count: d.symptoms.includes(sym) ? d.count : 0, worst: d.symptoms.includes(sym) ? d.worst : 0 })) } : t, metric)}</div>
    ${prov(t)}${disclaimer()}`;
  $("#tr-sym").onchange = (e) => { location.hash = `#/trends/${encodeURIComponent(e.target.value)}`; };
  view.querySelectorAll("[data-m]").forEach((b) => b.onclick = () => { sessionStorage.setItem("hm", b.dataset.m); pTrends(sym); });
}

// ------------------------------------------------------------------ read-only Cypher console
async function pCypher() {
  const ex = await api("/api/cypher/examples");
  const pre = sessionStorage.getItem("cypher") || ex.examples[0].cypher;
  const preParams = sessionStorage.getItem("cypherParams") || "{}";
  sessionStorage.removeItem("cypher"); sessionStorage.removeItem("cypherParams");
  view.innerHTML = `
    <h1>Ask the graph</h1>
    <p class="muted">Read-only Cypher against this diary's Relate graph (write clauses are refused; first ${ex.row_cap} rows shown).
      Every answer elsewhere in the app has a "Cypher behind this answer" panel that opens here.</p>
    <div class="row">${ex.examples.map((e, i) => `<button class="btn small" data-ex="${i}">${esc(e.title)}</button>`).join("")}</div>
    <label>Cypher</label><textarea id="cy-q" rows="8" spellcheck="false" class="mono">${esc(pre)}</textarea>
    <label>Parameters (JSON)</label><input id="cy-p" class="mono" value="${esc(preParams)}">
    <div class="row" style="margin-top:.5rem"><button class="btn primary" id="cy-go">Run</button><span class="small muted">Ctrl+Enter</span></div>
    <div id="cy-out"></div>`;
  view.querySelectorAll("[data-ex]").forEach((b) => b.onclick = () => { $("#cy-q").value = ex.examples[+b.dataset.ex].cypher; $("#cy-p").value = "{}"; go(); });
  const cell = (v) => esc(typeof v === "object" && v !== null ? JSON.stringify(v) : v);
  const go = async () => {
    const out = $("#cy-out");
    try {
      const r = await api("/api/cypher", { json: { cypher: $("#cy-q").value, params: JSON.parse($("#cy-p").value || "{}") } });
      out.innerHTML = `<p class="small muted">${r.row_count} row(s)${r.truncated ? `, first ${r.rows.length} shown` : ""}</p>` + (r.rows.length
        ? `<div style="overflow-x:auto"><table><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${r.rows.map((row) => `<tr>${r.columns.map((c) => `<td class="small">${cell(row[c])}</td>`).join("")}</tr>`).join("")}</table></div>`
        : `<p class="muted">No rows.</p>`);
    } catch (e) { out.innerHTML = `<div class="warnbox">${esc(e.message)}</div>`; }
  };
  $("#cy-go").onclick = go;
  $("#cy-q").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) go(); });
  go();
}

// ------------------------------------------------------------------ start
loadStatus().then(route).catch((e) => showError(e));

// ---------------------------------------------------------------- v2.1: camera barcode scanning
let camStream = null;
function stopCamera() { if (camStream) { camStream.getTracks().forEach((t) => t.stop()); camStream = null; } }
function beep() {
  try { const a = new (window.AudioContext || window.webkitAudioContext)(); const o = a.createOscillator(); o.frequency.value = 1200; o.connect(a.destination); o.start(); o.stop(a.currentTime + 0.12); } catch (e) { /* silent */ }
  if (navigator.vibrate) navigator.vibrate(80);
}
async function cameraScan(box, onCode) {
  stopCamera();
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices?.getUserMedia) {
    box.innerHTML = `<div class="warnbox">Camera scanning isn't available in this browser (it needs the built-in BarcodeDetector, e.g. Chrome or Edge on Android, ChromeOS or macOS). Type the number or use a USB scanner instead.</div>`;
    return;
  }
  const det = new BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e", "code_128"] });
  try { camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }); }
  catch (e) { box.innerHTML = `<div class="warnbox">No camera access (${esc(e.message)}). Type the number instead.</div>`; return; }
  box.innerHTML = `<div class="viewfinder"><video autoplay playsinline muted></video><span class="aim"></span></div><button class="btn" id="cam-stop">Stop camera</button>`;
  const v = box.querySelector("video"); v.srcObject = camStream;
  box.querySelector("#cam-stop").onclick = () => { stopCamera(); box.innerHTML = ""; };
  const tick = async () => {
    if (!camStream) return;
    try {
      if (v.readyState >= 2) {
        const hit = (await det.detect(v))[0];
        if (hit) { beep(); stopCamera(); box.innerHTML = ""; return onCode(hit.rawValue); }
      }
    } catch (e) { /* frame not ready */ }
    setTimeout(tick, 250);
  };
  tick();
}
window.addEventListener("hashchange", stopCamera);

// ---------------------------------------------------------------- v2.1: log by photo (draft only)
const AMOUNTS = ["taste", "small", "normal", "large"];
function shrink(file, max = 1280) {
  return new Promise((ok, bad) => {
    const img = new Image();
    img.onload = () => {
      const k = Math.min(1, max / Math.max(img.width, img.height));
      const c = document.createElement("canvas"); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(img.src);
      ok(c.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = bad; img.src = URL.createObjectURL(file);
  });
}
async function photoTab(body, who) {
  const st = await api("/api/log/photo");
  const consented = () => localStorage.getItem("photoConsent") === "yes";
  body.innerHTML = `<p class="muted">Take or pick a photo of the meal. You get an editable draft; nothing is saved until you press Save.</p>
    ${st.vision ? `<div class="infobox small" id="ph-privacy">🔒 ${esc(st.privacy)}
       ${consented() ? "" : `<label style="display:block;margin-top:.3rem;color:var(--ink)"><input type="checkbox" id="ph-ok"> I understand — send my photos for recognition</label>`}</div>`
      : `<div class="infobox small">No vision key is configured, so the photo stays in your browser and you fill in the foods yourself. (Set <code>ANTHROPIC_API_KEY</code> and install <code>anthropic</code> to get suggestions.)</div>`}
    <div class="row" style="margin-top:.5rem"><label class="btn primary" style="cursor:pointer">📸 Log by photo<input type="file" id="ph-file" accept="image/*" capture="environment" hidden></label>
    <div><label>When</label><input type="datetime-local" id="ph-at" value="${nowLocal()}"></div></div>
    <div id="ph-draft"></div>`;
  $("#ph-ok") && ($("#ph-ok").onchange = (e) => { if (e.target.checked) localStorage.setItem("photoConsent", "yes"); });
  $("#ph-file").onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return;
    const url = await shrink(file);
    const send = st.vision && consented();
    $("#ph-draft").innerHTML = `<div class="muted small">${send ? "Recognising…" : "Preparing a blank draft…"}</div>`;
    const d = await api("/api/log/photo", { json: { person: who, at: $("#ph-at").value, media_type: "image/jpeg", image: send ? url : null } });
    editDraft(d, url);
  };
  const editDraft = (d, url) => {
    const foods = d.meal.foods;
    const draw = () => {
      $("#ph-draft").innerHTML = `<div class="card"><h3>Draft — check before saving</h3>
        <div class="photo-draft"><img src="${url}" alt="meal photo (kept in the browser only)">
        <div>
          <div class="small muted">${esc(d.parser)}${d.error ? ` · ${esc(d.error)}` : ""} · photo not stored</div>
          ${foods.map((f, i) => `<div class="draft-row" data-i="${i}">
            <input class="f-name" value="${esc(f.food)}" placeholder="food">
            <span class="stepper"><button class="btn small" data-d="-1">−</button><b>${esc(f.amount)}</b><button class="btn small" data-d="1">+</button></span>
            <input class="f-ings" value="${esc((f.ingredients || []).join(", "))}" placeholder="ingredients (optional)">
            ${f.confidence ? `<span class="tag">${esc(f.confidence)}</span>` : ""}<button class="btn small" data-x>×</button></div>`).join("") || `<div class="muted small">No foods yet — add what you ate.</div>`}
          <button class="linkbtn" id="ph-add">+ add a food</button>
          ${(d.warnings || []).map((w) => `<div class="warnbox">${esc(w.message)}</div>`).join("")}
          <div class="row" style="margin-top:.5rem"><button class="btn primary" id="ph-save">Save meal</button><button class="btn" id="ph-discard">Discard</button></div>
        </div></div></div>`;
      $("#ph-draft").querySelectorAll(".draft-row").forEach((row) => {
        const f = foods[+row.dataset.i];
        row.querySelector(".f-name").oninput = (e) => (f.food = e.target.value.trim().toLowerCase());
        row.querySelector(".f-ings").oninput = (e) => (f.ingredients = e.target.value.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean));
        row.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => { f.amount = AMOUNTS[Math.max(0, Math.min(3, AMOUNTS.indexOf(f.amount) + +b.dataset.d))]; draw(); }));
        row.querySelector("[data-x]").onclick = () => { foods.splice(+row.dataset.i, 1); draw(); };
      });
      $("#ph-add").onclick = () => { foods.push({ food: "", amount: "normal", ingredients: [] }); draw(); };
      $("#ph-discard").onclick = () => ($("#ph-draft").innerHTML = `<div class="muted small">Discarded; nothing was saved.</div>`);
      $("#ph-save").onclick = async () => {
        d.meal.foods = foods.filter((f) => f.food);
        if (!d.meal.foods.length) return showError("Add at least one food.");
        d.meal.at = $("#ph-at").value || d.meal.at;
        const r = await api("/api/log/confirm", { json: { draft: d } });
        await loadStatus();
        $("#ph-draft").innerHTML = `<div class="okbox">Saved. <a href="#/meal/${r.meal.meal_id}">Open the meal →</a></div>`;
      };
    };
    draw();
  };
}
