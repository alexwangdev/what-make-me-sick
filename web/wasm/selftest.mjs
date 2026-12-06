// Node harness for tests/test_wasm_demo.py: loads a snapshot into Relate WASM and runs the
// browser engine. Usage: node web/wasm/selftest.mjs <snapshot.json> <jobs.json>  -> JSON on stdout
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { initSync, RelateDb } from "./relate/relate.js";
import { loadSnapshot, loadDiary, explainEpisode, checkMeal, topSuspects } from "./engine.js";

const here = dirname(fileURLToPath(import.meta.url));
initSync({ module: readFileSync(join(here, "relate", "relate_bg.wasm")) });
const db = new RelateDb();
const loaded = loadSnapshot(db, JSON.parse(readFileSync(process.argv[2], "utf8")));
const run = (q, p) => { const r = JSON.parse(db.execute(q, p ? JSON.stringify(p) : null)); if (r.error) throw new Error(r.error); return r.rows; };
const d = loadDiary(run);
const out = { loaded, episodes: d.episodes.map((e) => e.id), meals: d.meals.map((m) => m.id), persons: Object.keys(d.persons), results: [] };
for (const job of JSON.parse(readFileSync(process.argv[3], "utf8"))) {
  try {
    if (job.q === "explain_episode") out.results.push(explainEpisode(run, d, job.id));
    else if (job.q === "check_meal") out.results.push(checkMeal(d, job.id, job.symptom || null, job.person || null));
    else if (job.q === "top_suspects") out.results.push(topSuspects(d, job.person || null, job.symptom || null));
  } catch (e) { out.results.push({ error: String(e.message || e) }); }
}
process.stdout.write(JSON.stringify(out));
