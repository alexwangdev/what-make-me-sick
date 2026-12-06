// What Made Me Sick — browser engine (v2.1 feature 1).
//
// A line-for-line port of src/engine/windows.py, diary.py, scoring.py and the three read-only
// queries (5.1 explain_episode, 5.2 check_meal, 5.3 top_suspects) from src/engine/queries.py.
// The graph work is the same Cypher, executed by Relate compiled to WebAssembly; only the
// arithmetic on the returned rows is JavaScript. tests/test_wasm_demo.py runs this file in Node
// against the Python engine and requires identical answers on the seed diary.
//
// `run(query, params) -> rows` is the only thing the engine needs from the database.

// ---------------------------------------------------------------- windows.py
export const CAP_HOURS = 72;
const WINDOWS = [["immediate", 0, 4, 1.0], ["main", 4, 24, 0.8], ["delayed", 24, 72, 0.5]];
const SYMPTOM_WINDOWS = {
  rash: ["immediate", "main"], bloating: ["immediate", "main"], "stomach pain": ["immediate", "main"],
  diarrhea: ["immediate", "main"], nausea: ["immediate", "main"], reflux: ["immediate"],
  headache: ["immediate", "main", "delayed"], fatigue: ["main", "delayed"],
};
const DEFAULT_WINDOWS = ["immediate", "main"];
const NON_PREFERRED_FACTOR = 0.6;
export const MIN_EPISODES = 3;
const DOSE = { taste: 0.5, small: 0.5, normal: 1.0, large: 1.5 };
const DOSE_TAG = { 0.5: "S", 1: "·", 1.5: "L" };
const CONFOUNDER_WINDOW_HOURS = 24;
const CONFOUNDER_DISCOUNT = 0.7;
const KNOWN_CONFOUNDERS = {
  headache: { sleep: null, stress: null, weather: null, menstrual: null, activity: ["alcohol", "late night"] },
  bloating: { menstrual: null, stress: null },
  "stomach pain": { stress: null, activity: ["illness exposure", "travel"] },
  diarrhea: { stress: null, activity: ["illness exposure", "travel"] },
  reflux: { stress: null, activity: ["alcohol", "late night"] },
  rash: { weather: null, exercise: null },
  nausea: { menstrual: null, activity: ["illness exposure", "travel", "alcohol"] },
  fatigue: { sleep: null, stress: null, exercise: null },
};
const HIGH_GAP = 1.2, HIGH_COVERAGE = 0.75, TIERS = { high: 0, medium: 0, low: 1 };
export const DISCLAIMER = "Correlation is not causation. This does not replace a medical diagnosis; " +
  "severe or recurring symptoms need a clinician.";

const doseFactor = (amt, tier) => (amt && amt !== "normal" && amt in DOSE) ? DOSE[amt] : (DOSE[tier || "normal"] ?? 1.0);
const preferred = (s) => SYMPTOM_WINDOWS[s] || DEFAULT_WINDOWS;
export const attributionLag = (s) => Math.max(...WINDOWS.filter(([n]) => preferred(s).includes(n)).map((w) => w[2]));
export function windowOf(lag) { const w = WINDOWS.find(([, a, b]) => a <= lag && lag <= b); return w ? w[0] : null; }
function timeScore(lag, symptom) {
  const w = windowOf(lag);
  if (w === null) return 0.0;
  let base = WINDOWS.find((x) => x[0] === w)[3];
  if (symptom && !preferred(symptom).includes(w)) base *= NON_PREFERRED_FACTOR;
  return pyRound(base * (1 - lag / CAP_HOURS * 0.3), 4);
}
function highIntensity(c) {
  switch (c.kind) {
    case "sleep": return (c.hours || 99) < 5.5 || c.quality === "poor";
    case "stress": return (c.level || 0) >= 4;
    case "weather": return (c.swing_c || 0) >= 8 || (c.temp_c || 0) >= 30;
    case "exercise": return c.intensity === "high";
    case "menstrual": return (c.cycle_day || 99) <= 3 || c.phase === "menstrual";
    case "activity": return true;
    default: return false;
  }
}
function knownFor(c, symptom) {
  const kinds = KNOWN_CONFOUNDERS[symptom] || {};
  if (!(c.kind in kinds)) return false;
  const sub = kinds[c.kind];
  return sub === null || sub.includes(c.activity);
}

// ---------------------------------------------------------------- helpers (Python semantics)
// Python's round(): round-half-even on the exact binary value.
export function pyRound(x, n = 0) {
  if (!Number.isFinite(x) || x === 0) return x;
  const neg = x < 0, s = Math.abs(x).toFixed(Math.min(100, n + 60)); // exact decimal expansion of the double
  const [ip, fp] = s.split(".");
  const keep = ip + fp.slice(0, n), rest = fp.slice(n);
  let up = rest[0] > "5" || (rest[0] === "5" && /[1-9]/.test(rest.slice(1)));
  if (rest[0] === "5" && !/[1-9]/.test(rest.slice(1))) up = Number(keep.slice(-1)) % 2 === 1; // tie: half to even
  let v = Number(keep) + (up ? 1 : 0);
  v = v / 10 ** n;
  return neg ? -v : v;
}
const H = 3600 * 1000;
export const parseDT = (s) => {
  if (typeof s !== "string") return s;
  const [d, t = "00:00:00"] = s.split("T");
  const [Y, M, D] = d.split("-").map(Number); const [h, mi, se = 0] = t.split(":").map(Number);
  return Date.UTC(Y, M - 1, D, h, mi, Math.floor(se));
};
export const iso = (ms) => new Date(ms).toISOString().slice(0, 16);
const hours = (a, b) => (b - a) / H;
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const byKeys = (...fs) => (a, b) => { for (const f of fs) { const c = f(a, b); if (c) return c; } return 0; };
const sortedStr = (xs) => [...xs].sort(cmp);
const g = (x) => String(x); // Python's {:g} for the one-decimal lags used here
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();

// ---------------------------------------------------------------- diary.py
export function loadDiary(run) {
  const persons = {};
  for (const r of run("MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.role AS role, p.track_menstrual AS track_menstrual ORDER BY p.id")) persons[r.id] = r;
  const foods = {}, tiers = {};
  for (const r of run("MATCH (f:FoodItem) OPTIONAL MATCH (f)-[h:HAS_INGREDIENT]->(i:Ingredient) " +
    "RETURN f.name AS f, collect(i.name) AS ings, " +
    "collect(CASE WHEN h.amount IS NULL OR h.amount = 'normal' THEN NULL ELSE [i.name, h.amount] END) AS tiers")) {
    foods[r.f] = sortedStr(r.ings.filter(Boolean));
    for (const t of r.tiers) if (t) tiers[`${r.f}\u0000${t[0]}`] = t[1];
  }
  const meals = new Map();
  for (const r of run("MATCH (m:Meal) RETURN m.id AS id, m.at AS at, m.meal_type AS t, m.note AS note, m.plan_id AS plan_id, m.plan_stage AS plan_stage"))
    meals.set(r.id, { id: r.id, at: parseDT(r.at), meal_type: r.t, note: r.note || "", eaters: new Map(), foods: [] });
  for (const r of run("MATCH (p:Person)-[a:ATE]->(m:Meal) RETURN p.id AS p, m.id AS m, a.portion AS portion, a.skip AS skip"))
    if (meals.has(r.m)) meals.get(r.m).eaters.set(r.p, { portion: r.portion, skip: r.skip || [] });
  for (const r of run("MATCH (m:Meal)-[i:INCLUDES]->(f:FoodItem) RETURN m.id AS m, f.name AS f, i.amount AS amount ORDER BY f"))
    if (meals.has(r.m)) meals.get(r.m).foods.push([r.f, r.amount]);
  const episodes = run("MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(s:Symptom) " +
    "RETURN e.id AS id, p.id AS p, s.name AS s, e.started_at AS at, e.severity AS sev, e.duration_min AS dur, e.note AS note")
    .map((r) => ({ id: r.id, person: r.p, symptom: r.s, at: parseDT(r.at), severity: r.sev, duration_min: r.dur, note: r.note || "" }));
  const doses = run("MATCH (p:Person)-[t:TOOK]->(m:Medication) RETURN p.id AS p, t.at AS at")
    .map((r) => ({ person: r.p, at: parseDT(r.at) }));
  const confounders = run("MATCH (p:Person)-[:LOGGED]->(c:Confounder) RETURN p.id AS p, properties(c) AS c")
    .map((r) => ({ ...r.c, at: parseDT(r.c.at), person: r.p }));
  const d = { persons, foods, tiers, itemKind: {}, cache: {}, exposuresBy: {} };
  d.meals = [...meals.values()].sort((a, b) => a.at - b.at);
  d.episodes = episodes.sort((a, b) => a.at - b.at);
  d.doses = doses; d.confounders = confounders.sort((a, b) => a.at - b.at);
  for (const m of d.meals) {
    for (const [pid, ate] of m.eaters) {
      const items = new Map(), dose = {};
      for (const [food, amt] of m.foods) {
        if ((ate.skip || []).includes(food)) continue;
        const ings = foods[food] || [];
        if (ings.length) {
          for (const i of ings) {
            if (!items.has(i)) items.set(i, []);
            items.get(i).push(food); d.itemKind[i] = "ingredient";
            dose[i] = Math.max(dose[i] ?? 0, doseFactor(amt, tiers[`${food}\u0000${i}`]));
          }
        } else {
          if (!items.has(food)) items.set(food, []);
          items.get(food).push(food); if (!(food in d.itemKind)) d.itemKind[food] = "food";
          dose[food] = Math.max(dose[food] ?? 0, doseFactor(amt));
        }
      }
      (d.exposuresBy[pid] ||= []).push({ meal: m, person: pid, at: m.at, items, dose });
    }
  }
  const stamps = [...d.meals.map((m) => m.at), ...d.episodes.map((e) => e.at), ...d.doses.map((x) => x.at), ...d.confounders.map((c) => c.at)];
  d.end = stamps.length ? Math.max(...stamps) : Date.now();
  d.exposures = (pid) => d.exposuresBy[pid] || [];
  d.personEpisodes = (pid, s = null) => d.episodes.filter((e) => e.person === pid && (s === null || e.symptom === s));
  d.personSymptoms = (pid) => sortedStr(new Set(d.personEpisodes(pid).map((e) => e.symptom)));
  d.meal = (id) => d.meals.find((m) => m.id === id) || null;
  d.episode = (id) => d.episodes.find((e) => e.id === id) || null;
  d.name = (pid) => (d.persons[pid] || {}).name || pid;
  d.resolvePerson = (ref) => {
    if (ref == null) return Object.keys(d.persons).find((p) => d.persons[p].role === "primary") || Object.keys(d.persons)[0];
    if (ref in d.persons) return ref;
    const hit = Object.keys(d.persons).find((p) => (d.persons[p].name || "").toLowerCase() === String(ref).toLowerCase());
    if (!hit) throw new Error(`unknown person: ${ref}`);
    return hit;
  };
  return d;
}

// ---------------------------------------------------------------- scoring.py
export function episodeConfounders(d, e) {
  const lo = e.at - CONFOUNDER_WINDOW_HOURS * H;
  const hits = d.confounders.filter((c) => c.person === e.person && lo <= c.at && c.at <= e.at && highIntensity(c) && knownFor(c, e.symptom));
  const kinds = sortedStr(new Set(hits.map((c) => c.kind)));
  return { discounted: hits.length > 0, weight: hits.length ? CONFOUNDER_DISCOUNT : 1.0, heavy: kinds.length >= 2, kinds };
}
const followed = (d, pid, s, at, lag) => d.personEpisodes(pid, s).filter((e) => at <= e.at && e.at <= at + lag * H);

export function longTerm(d, pid, symptom) {
  const key = `lt\u0000${pid}\u0000${symptom}`;
  if (d.cache[key]) return d.cache[key];
  const lag = attributionLag(symptom);
  const eps = d.personEpisodes(pid, symptom), n = eps.length, exps = d.exposures(pid);
  const disc = {}, weight = {};
  for (const e of eps) { disc[e.id] = episodeConfounders(d, e); weight[e.id] = disc[e.id].weight; }
  const mealFollow = {};
  for (const x of exps) {
    const f = followed(d, pid, symptom, x.at, lag);
    mealFollow[x.meal.id] = [f, !f.length && x.at + lag * H > d.end];
  }
  const counted = Object.values(mealFollow).filter((v) => !v[1]);
  const baseline = counted.length ? counted.filter(([f]) => f.length).length / counted.length : 0.0;
  const stats = new Map();
  for (const x of exps) {
    const [f, pending] = mealFollow[x.meal.id];
    for (const [item, via] of x.items) {
      if (!stats.has(item)) stats.set(item, { item, kind: d.itemKind[item] || "ingredient", exposures: 0, followed: 0, followed_w: 0, quiet: 0,
        pending: 0, episodes: new Set(), via: new Set(), exposures_d: 0, followed_d: 0, quiet_d: 0 });
      const s = stats.get(item);
      via.forEach((v) => s.via.add(v));
      if (pending) { s.pending += 1; continue; }
      const dose = x.dose[item] ?? 1.0;
      s.exposures += 1; s.exposures_d += dose;
      if (f.length) {
        s.followed += 1; s.followed_d += dose;
        s.followed_w += dose * Math.max(...f.map((e) => weight[e.id]));
        f.forEach((e) => s.episodes.add(e.id));
      } else { s.quiet += 1; s.quiet_d += dose; }
    }
  }
  const totalW = Object.values(weight).reduce((a, b) => a + b, 0) || 1.0;
  const rows = [];
  for (const s of stats.values()) {
    if (!s.episodes.size) continue;
    const cooc = s.episodes.size;
    const coocW = [...s.episodes].reduce((a, e) => a + weight[e], 0);
    const rate = s.exposures_d ? s.followed_w / s.exposures_d : 0.0;
    const coverage = coocW / totalW;
    const lift = baseline ? rate / baseline : 0.0;
    const liftNorm = Math.min(Math.max(lift - 1.0, 0.0) / 2.0, 1.0);
    const neg = Math.max(0.2, 1.0 - 0.15 * s.quiet_d);
    const score = (rate * 0.4 + coverage * 0.3 + liftNorm * 0.3) * neg;
    rows.push({ item: s.item, kind: s.kind, via: sortedStr(s.via), not_decomposed: s.kind === "food",
      co_occurrences: cooc, quiet: s.quiet, exposures: s.exposures,
      dose_weighted: { co_occurrences: pyRound(s.followed_d, 1), quiet: pyRound(s.quiet_d, 1), exposures: pyRound(s.exposures_d, 1) },
      pending: s.pending, discounted_episodes: sortedStr([...s.episodes].filter((e) => weight[e] < 1)), episodes: sortedStr(s.episodes),
      rate: pyRound(rate, 3), coverage: pyRound(coverage, 3), lift: pyRound(lift, 2), lift_norm: pyRound(liftNorm, 3),
      neg_factor: pyRound(neg, 2), score: pyRound(score, 4) });
  }
  rows.sort(byKeys((a, b) => b.score - a.score, (a, b) => cmp(a.item, b.item)));
  for (const r of rows) {
    const others = rows.filter((o) => o !== r && o.co_occurrences >= 2).map((o) => o.score);
    const runnerUp = others.length ? Math.max(...others) : 0.0;
    const c = r.co_occurrences;
    r.confidence = (c >= 3 && r.quiet <= c && r.coverage >= HIGH_COVERAGE && r.score >= HIGH_GAP * runnerUp) ? "high" : c >= 2 ? "medium" : "low";
  }
  rows.sort(byKeys((a, b) => TIERS[a.confidence] - TIERS[b.confidence], (a, b) => b.score - a.score, (a, b) => cmp(a.item, b.item)));
  const insufficient = n < MIN_EPISODES;
  rows.forEach((r, i) => { r.rank = insufficient ? null : i + 1; if (insufficient) r.confidence = "insufficient data"; });
  const res = { person: pid, person_name: d.name(pid), symptom, episodes: n, attribution_window_h: lag, baseline_rate: pyRound(baseline, 3),
    insufficient, label: insufficient ? "insufficient data" : null,
    discounted_episodes: sortedStr(Object.keys(disc).filter((k) => disc[k].discounted)), rows, top: insufficient ? [] : rows.slice(0, 5) };
  d.cache[key] = res;
  return res;
}
const itemRow = (d, pid, s, item) => longTerm(d, pid, s).rows.find((r) => r.item === item) || null;
const isSuspect = (row, topN = 5) => Boolean(row && row.rank && row.rank <= topN && ["medium", "high"].includes(row.confidence));

// ---------------------------------------------------------------- queries.py (5.1 - 5.3)
export const TRACE_QUERY = `MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode {id: $episodeId})-[:OF_TYPE]->(s:Symptom)
MATCH (p)-[:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT*0..1]->(i)
WHERE m.at <= e.started_at
  AND m.at >= e.started_at - duration({hours: 72})
RETURN m.id AS meal, f.name AS food, i.name AS item, labels(i)[0] AS label,
       duration.inSeconds(m.at, e.started_at).seconds AS lag_s
ORDER BY lag_s`;

const mealLabel = (m) => m.note || m.meal_type;
function hist(lt, item) {
  const r = lt.rows.find((x) => x.item === item);
  if (!r) return { co_occurrences: 0, quiet: null, exposures: null, score: 0.0, rank: null, confidence: lt.insufficient ? "insufficient data" : "none" };
  const { co_occurrences, quiet, exposures, score, rank, confidence, lift, coverage, dose_weighted } = r;
  return { co_occurrences, quiet, exposures, score, rank, confidence, lift, coverage, dose_weighted };
}
function itemLags(d, pid, item, episodeIds) {
  const lags = [];
  for (const eid of episodeIds) {
    const e = d.episode(eid); let best = null;
    for (const x of d.exposures(pid)) {
      if (x.items.has(item) && x.at <= e.at) { const lag = hours(x.at, e.at); if (lag <= CAP_HOURS && (best === null || lag < best)) best = lag; }
    }
    if (best !== null) lags.push(pyRound(best, 1));
  }
  return lags;
}
export function evidenceLine(d, pid, symptom, item, lagNow = null) {
  const lt = longTerm(d, pid, symptom), r = lt.rows.find((x) => x.item === item), name = cap(item);
  if (lt.insufficient || !r) {
    const lag = lagNow !== null ? `${g(lagNow)} h` : "shortly";
    return `${name}: eaten ${lag} before this episode; not enough ${symptom} history (${lt.episodes} episode${lt.episodes !== 1 ? "s" : ""}) for a long-term claim.`;
  }
  const lags = itemLags(d, pid, item, r.episodes);
  const within = lags.length ? `within ${g(Math.max(...lags))} hours ` : "";
  return `${name}: present ${within}before ${r.co_occurrences} of ${lt.episodes} recent ${symptom} episodes; eaten ${r.quiet} time${r.quiet !== 1 ? "s" : ""} with no problem.`;
}

export function explainEpisode(run, d, episodeId) {
  const e = d.episode(episodeId);
  if (!e) throw new Error(`unknown episode: ${episodeId}`);
  const pid = e.person, sym = e.symptom, lt = longTerm(d, pid, sym), conf = episodeConfounders(d, e);
  const rows = run(TRACE_QUERY, { episodeId });
  const meals = new Map();
  for (const r of rows) {
    const m = d.meal(r.meal);
    if (!m || ((m.eaters.get(pid) || {}).skip || []).includes(r.food)) continue;
    let kind;
    if (r.label === "FoodItem") { if ((d.foods[r.food] || []).length) continue; kind = "food"; } else kind = "ingredient";
    const lag = pyRound(r.lag_s / 3600.0, 2);
    if (!meals.has(m.id)) meals.set(m.id, { meal_id: m.id, at: iso(m.at), label: mealLabel(m), meal_type: m.meal_type, lag_h: lag, window: windowOf(lag), candidates: new Map() });
    const grp = meals.get(m.id);
    const x = d.exposures(pid).find((x) => x.meal.id === m.id);
    if (!grp.candidates.has(r.item)) grp.candidates.set(r.item, { item: r.item, kind, via: [], not_decomposed: kind === "food", dose: x ? (x.dose[r.item] ?? 1.0) : 1.0 });
    const c = grp.candidates.get(r.item);
    if (!c.via.includes(r.food)) c.via.push(r.food);
  }
  const flat = [];
  for (const grp of meals.values()) {
    const cands = [];
    for (const c of grp.candidates.values()) {
      const ts = timeScore(grp.lag_h, sym), h = hist(lt, c.item);
      const bonus = (!lt.insufficient && ["medium", "high"].includes(h.confidence)) ? h.score : 0.0;
      let cconf = lt.insufficient ? "low" : (["high", "medium", "low"].includes(h.confidence) ? h.confidence : "low");
      if (conf.heavy && ["high", "medium"].includes(cconf)) cconf = "low";
      cands.push({ ...c, lag_h: grp.lag_h, window: grp.window, time_score: ts, history: h, confidence: cconf,
        trace_score: pyRound((ts + bonus) * c.dose, 4), dose_tag: DOSE_TAG[c.dose] || "·",
        path: c.kind === "ingredient" ? [grp.label, ...c.via, c.item] : [grp.label, c.item], meal_id: grp.meal_id });
    }
    cands.sort(byKeys((a, b) => b.trace_score - a.trace_score, (a, b) => cmp(a.item, b.item)));
    grp.candidates = cands; grp.suspicion = cands.length ? cands[0].trace_score : 0.0;
    flat.push(...cands);
  }
  const groups = [...meals.values()].sort(byKeys((a, b) => b.suspicion - a.suspicion, (a, b) => a.lag_h - b.lag_h));
  const best = new Map();
  for (const c of flat) if (!best.has(c.item) || c.trace_score > best.get(c.item).trace_score) best.set(c.item, c);
  const ranking = [...best.values()].sort(byKeys((a, b) => b.trace_score - a.trace_score, (a, b) => a.lag_h - b.lag_h, (a, b) => cmp(a.item, b.item)));
  ranking.forEach((c, i) => (c.trace_rank = i + 1));
  let top = null;
  if (ranking.length) {
    const t = ranking[0];
    top = { item: t.item, confidence: t.confidence, lag_h: t.lag_h, window: t.window, path: t.path, meal_id: t.meal_id,
      evidence: evidenceLine(d, pid, sym, t.item, t.lag_h), strong: ["medium", "high"].includes(t.confidence) };
  }
  return { query: "explain_episode",
    episode: { id: e.id, person: pid, person_name: d.name(pid), symptom: sym, started_at: iso(e.at), severity: e.severity, duration_min: e.duration_min, note: e.note },
    symptom_data: { episodes: lt.episodes, insufficient: lt.insufficient, label: lt.insufficient ? "insufficient data — single-episode trace only" : null },
    confounder_heavy: conf.heavy, confounder_discount: conf.discounted ? conf.weight : null,
    top, meals: groups, ranking, cypher: [{ cypher: TRACE_QUERY, params: { episodeId }, rows: rows.length }], disclaimer: DISCLAIMER };
}

const VERDICT_ORDER = ["strong match", "partial match", "insufficient data", "no supporting evidence"];
export function checkMeal(d, mealId, symptom = null, person = null) {
  const m = d.meal(mealId);
  if (!m) throw new Error(`unknown meal: ${mealId}`);
  const eaters = [...m.eaters.keys()];
  const pid = person ? d.resolvePerson(person) : (eaters.find((p) => d.persons[p].role === "primary") || eaters[0]);
  const x = d.exposures(pid).find((x) => x.meal.id === mealId);
  if (!x) throw new Error(`${d.name(pid)} did not eat ${mealId}`);
  const after = d.personEpisodes(pid, symptom).filter((e) => m.at < e.at && e.at <= m.at + CAP_HOURS * H);
  const syms = symptom ? [symptom] : sortedStr(new Set(after.map((e) => e.symptom)));
  const prior = d.exposures(pid).filter((y) => y.at < m.at);
  const seenItems = new Set(prior.flatMap((y) => [...y.items.keys()]));
  const seenFoods = new Set(prior.flatMap((y) => [...y.items.values()].flat()));
  const items = [];
  for (const [item, via] of [...x.items].sort((a, b) => cmp(a[0], b[0]))) {
    const per = {};
    for (const s of syms) { const lt = longTerm(d, pid, s); per[s] = { ...hist(lt, item), on_suspect_list: !lt.insufficient && isSuspect(itemRow(d, pid, s, item), 5) }; }
    items.push({ item, via, kind: d.itemKind[item] ?? null, first_time_face: !seenItems.has(item), per_symptom: per, on_suspect_list: Object.values(per).some((v) => v.on_suspect_list) });
  }
  const firstTimeFoods = sortedStr(new Set([...x.items.values()].flat().filter((f) => !seenFoods.has(f))));
  const perEpisode = [];
  for (const e of after) {
    const lt = longTerm(d, pid, e.symptom), lag = pyRound(hours(m.at, e.at), 1), inWindow = lag <= lt.attribution_window_h;
    const suspects = [];
    for (const it of items) {
      const h = it.per_symptom[e.symptom] || hist(lt, it.item);
      if (h.on_suspect_list) suspects.push({ item: it.item, via: it.via, rank: h.rank, score: h.score, confidence: h.confidence, co_occurrences: h.co_occurrences, quiet: h.quiet });
    }
    suspects.sort((a, b) => a.rank - b.rank);
    let v;
    if (lt.insufficient) v = "insufficient data";
    else if (inWindow && suspects.some((s) => s.rank <= 3)) v = "strong match";
    else if (suspects.length || items.some((it) => ((it.per_symptom[e.symptom] || {}).co_occurrences || 0) >= 2)) v = "partial match";
    else v = "no supporting evidence";
    perEpisode.push({ episode_id: e.id, symptom: e.symptom, started_at: iso(e.at), lag_h: lag, within_attribution_window: inWindow, verdict: v, suspects });
  }
  let verdict, reason, named = [];
  if (!after.length) {
    verdict = "no supporting evidence";
    reason = `No ${symptom || "symptom"} episode recorded within 72 hours after this meal. That is not proof the meal is safe — only that the diary holds no evidence against it.`;
  } else {
    const best = perEpisode.reduce((a, b) => (VERDICT_ORDER.indexOf(b.verdict) < VERDICT_ORDER.indexOf(a.verdict) ? b : a));
    verdict = best.verdict; named = best.suspects;
    if (verdict === "strong match") {
      const s = named[0];
      reason = `${cap(best.symptom)} ${g(best.lag_h)} h later; ${s.item} (via ${s.via.join(", ")}) is your #${s.rank} long-term suspect for ${best.symptom} (${s.co_occurrences} co-occurrences, ${s.quiet} quiet, ${s.confidence} confidence).`;
    } else if (verdict === "partial match") {
      reason = `${cap(best.symptom)} ${g(best.lag_h)} h later, but no ingredient of this meal is a top-3 suspect inside the symptom's window.`;
    } else if (verdict === "insufficient data") {
      reason = `${cap(best.symptom)} followed, but there are fewer than ${MIN_EPISODES} ${best.symptom} episodes — only a single-episode trace is possible.`;
    } else reason = "Episodes followed, but none of this meal's ingredients has supporting history.";
  }
  return { query: "check_meal",
    meal: { id: m.id, at: iso(m.at), label: mealLabel(m), meal_type: m.meal_type, foods: m.foods.map(([f]) => f), eaters: eaters.map((p) => d.name(p)) },
    person: pid, person_name: d.name(pid), symptom, episodes_after: perEpisode, ingredients: items,
    first_time_faces: items.filter((it) => it.first_time_face).map((it) => ({ item: it.item, via: it.via })),
    first_time_foods: firstTimeFoods, verdict, named_suspects: named, reason, disclaimer: DISCLAIMER };
}

const PUBLIC_KEYS = ["rank", "item", "kind", "via", "not_decomposed", "co_occurrences", "quiet", "exposures", "pending", "rate",
  "coverage", "lift", "neg_factor", "score", "confidence", "discounted_episodes", "dose_weighted"];
export function topSuspects(d, person = null, symptom = null, n = 5) {
  const pid = d.resolvePerson(person);
  const syms = symptom ? [symptom] : d.personSymptoms(pid);
  const groups = syms.map((s) => {
    const lt = longTerm(d, pid, s);
    const grp = { symptom: s, episodes: lt.episodes, insufficient: lt.insufficient, label: lt.label, baseline_rate: lt.baseline_rate,
      attribution_window_h: lt.attribution_window_h, discounted_episodes: lt.discounted_episodes };
    if (lt.insufficient) {
      grp.suspects = [];
      grp.note = `Only ${lt.episodes} episode(s) — insufficient data. No rank or confidence; use the single-episode trace.`;
      grp.episode_ids = d.personEpisodes(pid, s).map((e) => e.id);
    } else grp.suspects = lt.rows.slice(0, n).map((r) => Object.fromEntries(PUBLIC_KEYS.filter((k) => k in r).map((k) => [k, r[k]])));
    return grp;
  });
  groups.sort(byKeys((a, b) => Number(a.insufficient) - Number(b.insufficient), (a, b) => b.episodes - a.episodes));
  return { query: "top_suspects", person: pid, person_name: d.name(pid), groups, disclaimer: DISCLAIMER };
}

// ---------------------------------------------------------------- loading a snapshot into Relate
export const SNAPSHOT_FORMAT = "mysick-snapshot/1";
const IDENT = /^[A-Za-z_][A-Za-z0-9_]*$/;
export function loadSnapshot(db, snap) {
  if (!snap || snap.format !== SNAPSHOT_FORMAT) throw new Error("not a What Made Me Sick snapshot (expected format mysick-snapshot/1)");
  const exec = (q, p) => { const r = JSON.parse(db.execute(q, p ? JSON.stringify(p) : null)); if (r.error) throw new Error(r.error); return r; };
  const plain = (props) => { const p = {}, t = {}; for (const [k, v] of Object.entries(props || {})) (v && typeof v === "object" && "$dt" in v ? t : p)[k] = v && v.$dt ? v.$dt : v; return [p, t]; };
  const byLabel = {};
  for (const nd of snap.nodes) { if (!IDENT.test(nd.label)) throw new Error(`bad label ${nd.label}`); (byLabel[nd.label] ||= []).push(nd); }
  const label = {};
  for (const [lab, list] of Object.entries(byLabel)) {
    const rows = list.map((nd) => { const [p, t] = plain(nd.p); label[nd.k] = lab; return { k: nd.k, p, t }; });
    exec(`UNWIND $rows AS r CREATE (n:${lab}) SET n = r.p, n._k = r.k WITH n, r UNWIND keys(r.t) AS tk SET n[tk] = localdatetime(r.t[tk])`, { rows });
  }
  const byType = {};
  for (const rel of snap.relationships) {
    if (!IDENT.test(rel.type)) throw new Error(`bad type ${rel.type}`);
    const key = `${rel.type}|${label[rel.a]}|${label[rel.b]}`;
    (byType[key] ||= []).push(rel);
  }
  for (const [key, list] of Object.entries(byType)) {
    const [type, la, lb] = key.split("|");
    const rows = list.map((r) => { const [p, t] = plain(r.p); return { a: r.a, b: r.b, p, t }; });
    exec(`UNWIND $rows AS r MATCH (a:${la} {_k: r.a}), (b:${lb} {_k: r.b}) CREATE (a)-[x:${type}]->(b) SET x = r.p WITH x, r UNWIND keys(r.t) AS tk SET x[tk] = localdatetime(r.t[tk])`, { rows });
  }
  exec("MATCH (n) REMOVE n._k");
  return { nodes: snap.nodes.length, relationships: snap.relationships.length };
}
