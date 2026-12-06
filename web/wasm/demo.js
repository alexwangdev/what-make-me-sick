// Browser demo page: Relate (WebAssembly) + the ported engine. Read-only, in-memory, no network
// beyond this page's own static files. A dropped diary is parsed in this tab and never uploaded.
import init, { RelateDb } from "./relate/relate.js";
import { loadSnapshot, loadDiary, explainEpisode, checkMeal, topSuspects } from "./engine.js";

const SEED = "./seed.snapshot.json";      // the bundled seed diary (same graph as mysick.rl)
const FALLBACK = "./seed-results.json";   // precomputed answers, shown if WASM cannot start

const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const badge = (c) => `<span class="badge b-${esc((c || "none").split(" ")[0])}">${esc(c || "none")}</span>`;
const doseTag = (t) => (t && t !== "·" ? `<span class="dose d-${t}">${t}</span>` : "");
const fmtDT = (iso) => (iso ? `${new Date(iso + "Z").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" })} ${iso.slice(11, 16)}` : "");

const st = { db: null, d: null, run: null, seed: null, source: "", tab: "trace", person: null, sel: {} };

async function boot() {
  try {
    const t0 = performance.now();
    await init();
    const seed = await (await fetch(SEED)).json();
    st.seed = seed;
    open(seed, "seed diary (bundled)");
    $("#engine").textContent = `Relate 1.5.0 · WebAssembly · in-memory · ready in ${Math.round(performance.now() - t0)} ms`;
  } catch (err) {
    console.error(err);
    return fallback(err);
  }
  $("#tabs").onclick = (e) => { const b = e.target.closest("button"); if (b) { st.tab = b.dataset.tab; render(); } };
  $("#who").onchange = (e) => { st.person = e.target.value; st.sel = {}; render(); };
  $("#reset").onclick = () => { open(st.seed, "seed diary (bundled)"); };
  const drop = $("#drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); readFile(e.dataTransfer.files[0]); };
  $("#file").onchange = (e) => readFile(e.target.files[0]);
}

function open(snap, label) {
  if (st.db) st.db.free();
  const db = new RelateDb();               // in-memory only: nothing persists past this tab
  const t0 = performance.now();
  const n = loadSnapshot(db, snap);
  st.db = db;
  st.run = (q, p) => { const r = JSON.parse(db.execute(q, p ? JSON.stringify(p) : null)); if (r.error) throw new Error(r.error); return r.rows; };
  st.d = loadDiary(st.run);
  st.source = `${label} · ${n.nodes} nodes, ${n.relationships} relationships · loaded in ${Math.round(performance.now() - t0)} ms`;
  const ids = Object.keys(st.d.persons);
  st.person = ids.includes(st.person) ? st.person : st.d.resolvePerson(null);
  st.sel = {};
  $("#who").innerHTML = ids.map((p) => `<option value="${esc(p)}" ${p === st.person ? "selected" : ""}>${esc(st.d.name(p))} · ${esc(st.d.persons[p].role || "")}</option>`).join("");
  render();
}

async function readFile(file) {
  if (!file) return;
  if (/\.rl$/i.test(file.name)) {
    return note(`<b>${esc(file.name)}</b> is a Relate container file. Relate's WebAssembly build (1.5.0) keeps its graph in memory or OPFS and cannot open a <code>.rl</code> container, so this page reads a <b>snapshot</b> of the same graph instead. In the local app, use <i>Share → Snapshot for the browser demo</i> (or <code>python -m src.cli export_snapshot mysick.snapshot.json</code>) and drop that file here. Nothing was read or sent.`);
  }
  try {
    const snap = JSON.parse(await file.text());   // read locally; never uploaded
    open(snap, `your file ${file.name} (read-only, in this tab only)`);
  } catch (err) {
    note(`Could not open ${esc(file.name)}: ${esc(err.message)}`);
  }
}
const note = (html) => { $("#source").innerHTML = `<div class="warnbox">${html}</div>`; };

// ---------------------------------------------------------------- views
function render() {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === st.tab));
  $("#source").textContent = `Diary: ${st.source}`;
  const v = $("#view");
  try { v.innerHTML = st.tab === "trace" ? viewTrace() : st.tab === "meal" ? viewMeal() : viewRank(); }
  catch (err) { v.innerHTML = `<div class="warnbox">${esc(err.message)}</div>`; return; }
  v.querySelectorAll("[data-sel]").forEach((el) => (el.onchange = () => { st.sel[el.dataset.sel] = el.value; if (el.dataset.sel === "symptom") delete st.sel.episode; render(); }));
}

const select = (key, opts, cur) => `<select data-sel="${key}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
const cypherBox = (t) => (t.cypher || []).map((c) => `<details class="cypher"><summary>Cypher behind this answer · ran in Relate WASM · ${c.rows} rows</summary><pre>${esc(c.cypher)}</pre><div class="small muted">params ${esc(JSON.stringify(c.params))}</div></details>`).join("");

function viewTrace() {
  const d = st.d, pid = st.person;
  const syms = d.personSymptoms(pid);
  if (!syms.length) return `<div class="card muted">${esc(d.name(pid))} has no episodes in this diary.</div>`;
  const sym = syms.includes(st.sel.symptom) ? st.sel.symptom : (syms.includes("rash") ? "rash" : syms[0]);
  const eps = d.personEpisodes(pid, sym);
  const def = eps.find((e) => e.id === "e-1124-2330-sam") || eps[eps.length - 1];
  const eid = eps.some((e) => e.id === st.sel.episode) ? st.sel.episode : def.id;
  const t = explainEpisode(st.run, d, eid), e = t.episode, top = t.top;
  return `<div class="row pickers"><div><label>Symptom</label>${select("symptom", syms.map((s) => [s, s]), sym)}</div>
      <div><label>Episode</label>${select("episode", eps.map((x) => [x.id, `${fmtDT(new Date(x.at).toISOString().slice(0, 16))} · severity ${x.severity}`]), eid)}</div></div>
    <div class="card verdict ${top && top.strong ? "v-strong" : ""}">
      <div class="eyebrow">${esc(e.person_name)} · ${esc(e.symptom)} · ${fmtDT(e.started_at)} · top suspect for this episode</div>
      ${top ? `<div class="big">${esc(cap(top.item))} ${badge(top.confidence)}</div><div>${esc(top.evidence)}</div>
        <div class="path small" style="margin-top:.4rem">${top.path.map((p) => `<span>${esc(p)}</span>`).join("")}</div><div class="small muted">${top.lag_h} h before, ${esc(top.window)} window</div>`
      : `<div class="big">No meals in the 72 hours before</div>`}
      ${t.confounder_heavy ? `<div class="warnbox">This episode is <b>confounder-heavy</b>. Food suspects are capped at low confidence.</div>` : ""}
      ${t.symptom_data.insufficient ? `<div class="warnbox">${esc(t.symptom_data.label)} (${t.symptom_data.episodes} ${esc(e.symptom)} episode(s)).</div>` : ""}
    </div>
    <h2>Candidates, grouped by meal</h2>
    ${t.meals.map((g, i) => `<div class="card"><div class="row" style="justify-content:space-between"><h3>${i === 0 ? "Most suspect meal: " : ""}${esc(cap(g.label))}</h3>
      <span class="muted small">${fmtDT(g.at)} · ${g.lag_h} h before · ${esc(g.window)} window</span></div>
      <table><tr><th>ingredient</th><th>via</th><th class="num">lag</th><th class="num">co-occ.</th><th class="num">quiet</th><th>confidence</th></tr>
      ${g.candidates.slice(0, 8).map((c) => `<tr><td>${esc(c.item)} ${doseTag(c.dose_tag)}${c.not_decomposed ? ` <span class="chip warn">not decomposed</span>` : ""}</td>
        <td class="small muted">${esc(c.via.join(", "))}</td><td class="num">${c.lag_h} h</td><td class="num">${c.history.co_occurrences ?? 0}</td>
        <td class="num">${c.history.quiet ?? "–"}</td><td>${badge(c.confidence)}</td></tr>`).join("")}</table>
      ${g.candidates.length > 8 ? `<div class="small muted">+ ${g.candidates.length - 8} more</div>` : ""}</div>`).join("")}
    ${cypherBox(t)}`;
}

function viewMeal() {
  const d = st.d, pid = st.person;
  const meals = d.exposures(pid).map((x) => x.meal);
  if (!meals.length) return `<div class="card muted">${esc(d.name(pid))} has no meals in this diary.</div>`;
  const def = meals.find((m) => m.id === "m-1124-dinner") || meals[meals.length - 1];
  const mid = meals.some((m) => m.id === st.sel.meal) ? st.sel.meal : def.id;
  const r = checkMeal(d, mid, null, pid);
  const cls = { "strong match": "v-strong", "partial match": "v-partial" }[r.verdict] || "";
  return `<div class="row pickers"><div><label>Meal</label>${select("meal", meals.map((m) => [m.id, `${fmtDT(new Date(m.at).toISOString().slice(0, 16))} · ${m.note || m.meal_type}`]), mid)}</div></div>
    <div class="card verdict ${cls}"><div class="eyebrow">${esc(r.person_name)} · ${esc(cap(r.meal.label))} · ${fmtDT(r.meal.at)}</div>
      <div class="big">${esc(cap(r.verdict))}</div><div>${esc(r.reason)}</div>
      ${r.named_suspects.length ? `<div style="margin-top:.4rem">${r.named_suspects.map((s) => `<span class="chip">#${s.rank} ${esc(s.item)} via ${esc(s.via.join(", "))} · ${s.co_occurrences} co-occ., ${s.quiet} quiet ${badge(s.confidence)}</span>`).join(" ")}</div>` : ""}
      ${r.first_time_foods.length ? `<div class="small muted" style="margin-top:.4rem">First time in the diary: ${esc(r.first_time_foods.join(", "))}</div>` : ""}</div>
    <div class="card"><h3>Foods: ${esc(r.meal.foods.join(" · "))}</h3>
      <table><tr><th>ingredient</th><th>via</th><th>on a suspect list</th></tr>
      ${r.ingredients.map((it) => `<tr><td>${esc(it.item)}${it.first_time_face ? ` <span class="chip warn">first time</span>` : ""}</td><td class="small muted">${esc(it.via.join(", "))}</td>
        <td>${Object.entries(it.per_symptom).filter(([, v]) => v.on_suspect_list).map(([s, v]) => `${esc(s)} #${v.rank} ${badge(v.confidence)}`).join(" ") || "<span class='muted'>–</span>"}</td></tr>`).join("")}</table></div>
    ${r.episodes_after.length ? `<div class="card"><h3>Episodes in the 72 h after</h3><ul>${r.episodes_after.map((e) => `<li>${esc(e.symptom)} ${e.lag_h} h later — ${esc(e.verdict)}</li>`).join("")}</ul></div>` : ""}`;
}

function viewRank() {
  const r = topSuspects(st.d, st.person);
  return r.groups.map((g) => `<div class="card"><h3>${esc(cap(g.symptom))} <span class="muted small">· ${g.episodes} episodes · baseline ${Math.round(g.baseline_rate * 100)} % of meals</span></h3>
    ${g.insufficient ? `<div class="warnbox">${esc(g.note)}</div>` : `<table><tr><th class="num">#</th><th>suspect</th><th class="num">co-occ.</th><th class="num">quiet</th><th class="num">score</th><th>confidence</th></tr>
      ${g.suspects.map((s) => `<tr><td class="num">${s.rank}</td><td>${esc(s.item)} <span class="small muted">${esc(s.via.slice(0, 3).join(", "))}</span></td>
        <td class="num">${s.co_occurrences}</td><td class="num">${s.quiet}</td><td class="num">${s.score.toFixed(3)}</td><td>${badge(s.confidence)}</td></tr>`).join("")}</table>`}</div>`).join("");
}

// ---------------------------------------------------------------- fallback: degrade to documentation
async function fallback(err) {
  $("#engine").textContent = "WebAssembly unavailable — showing precomputed results";
  $("#tabs").style.display = "none"; $(".controls").style.display = "none";
  $("#intro").textContent = "Relate's WebAssembly build could not start in this browser, so the answers below are the seed diary's results, precomputed by the local app.";
  let pre = null;
  try { pre = await (await fetch(FALLBACK)).json(); } catch { /* opened from file:// or offline */ }
  const t = pre?.trace, m = pre?.meal, r = pre?.ranking;
  $("#view").innerHTML = `<div class="warnbox">This browser could not start Relate's WebAssembly build (${esc(err.message || err)}). Below are the seed diary's answers, precomputed by the local app, so you can still check the claims.</div>
    ${t ? `<div class="card verdict v-strong"><div class="eyebrow">${esc(t.episode.person_name)} · ${esc(t.episode.symptom)} · ${fmtDT(t.episode.started_at)} · single-episode trace</div>
      <div class="big">${esc(cap(t.top.item))} ${badge(t.top.confidence)}</div><div>${esc(t.top.evidence)}</div>
      <div class="path small">${t.top.path.map((p) => `<span>${esc(p)}</span>`).join("")}</div><div class="small muted">${t.top.lag_h} h before</div></div>` : ""}
    ${m ? `<div class="card verdict v-strong"><div class="eyebrow">Was ${esc(m.meal.label)} the culprit?</div><div class="big">${esc(cap(m.verdict))}</div><div>${esc(m.reason)}</div></div>` : ""}
    ${r ? r.groups.filter((g) => !g.insufficient).map((g) => `<div class="card"><h3>${esc(cap(g.symptom))} · ${esc(r.person_name)}</h3><table><tr><th>#</th><th>suspect</th><th>co-occ.</th><th>quiet</th><th>confidence</th></tr>
      ${g.suspects.map((s) => `<tr><td>${s.rank}</td><td>${esc(s.item)}</td><td>${s.co_occurrences}</td><td>${s.quiet}</td><td>${badge(s.confidence)}</td></tr>`).join("")}</table></div>`).join("") : ""}
    <div class="card"><h3>Run it locally</h3><pre>git clone https://github.com/alexwangdev/what-make-me-sick
cd what-make-me-sick
python -m venv .venv &amp;&amp; .venv/bin/pip install -r requirements.txt
.venv/bin/python -m src.api       # then open http://127.0.0.1:8000</pre></div>`;
}

boot();
