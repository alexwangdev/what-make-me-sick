# What Made Me Sick

**A backward-tracing food and symptom diary: when you already feel sick, it walks a Relate graph back through the last 72 hours and names the suspect ingredient, with the evidence.**

**Try it in your browser, no install:** [`web/wasm/`](web/wasm/) runs Relate compiled to WebAssembly on the seed diary — trace an episode, ask whether a meal was the culprit, see the suspect ranking. Serve the `web/` folder from any static host (locally: `python -m http.server 8010 --directory web`, then open <http://127.0.0.1:8010/wasm/>). No backend, nothing uploaded.

> **Not a diagnosis.** Results are correlation suspects with evidence, never causes. Correlation is not causation. Severe or recurring symptoms need a clinician.

| "Was Tuesday's hotpot the culprit?" | One rash, traced backward |
|---|---|
| ![Meal verdict: strong match, names shrimp via shrimp paste](docs/meal-verdict.jpg) | ![Single-episode trace: shrimp, high confidence, 5 h before](docs/trace.jpg) |
| **The trace's subgraph** (computed `SUSPECT_FOR` edges in red) | **Every answer shows its Cypher; ask the graph directly** |
| ![Trace subgraph: person, meals, foods, ingredients, episode](docs/trace-subgraph.jpg) | ![Read-only Cypher console with example queries](docs/cypher-console.jpg) |

## Use case

People with recurring, unexplained bloating, rashes, reflux or migraines keep food diaries, but a diary alone can't answer the real question: *what did I eat, take or do in the 4–72 hours before this, and which ingredient did it?* The same audience includes people on an elimination diet, parents logging for a child, and households where everyone ate the same dinner but only one person reacted.

You log meals, symptoms, medication and context (sleep, stress, cycle, weather). When a symptom appears, the app traces backward and answers:

- "Was Tuesday's hotpot the culprit?" → **strong match**, and it names **shrimp** (via shrimp paste, 5 h before), not "hotpot".
- "Every time I bloat, is it milk or wheat?" → milk is #1, but only **medium** confidence, because it was eaten twice with no problem.
- "We all ate the same dinner, why only me?" → a side-by-side comparison, each person scored on their own diary only.
- "I'm about to eat this. Has it hurt *me* before?" → checked against your own history, medication and elimination plan. It never says "safe".

**The relationships that matter**

- **Meal → food → ingredient.** The suspect is rarely a dish. Decomposing two hops lets evidence merge across meals: three different dinners whose only common point is shrimp.
- **Time-lag paths from an episode back to meals.** Every candidate is reached by traversing from a symptom episode to the meals eaten 0–72 h before it, weighted by window.
- **Person ↔ shared meal.** One `Meal` node eaten by several `Person` nodes, with different outcomes.
- **Ingredient ↔ medication.** Drug–food interaction edges (grapefruit + statin), kept separate from the food ranking.
- **Ingredient → several symptoms, symptom ↔ symptom.** Cross-symptom patterns are two-hop traversals.

The answer is never a bare score: every suspect shows how often it came before an episode *and* how often it was eaten with no problem. That negative evidence is what separates a real suspect from a daily staple.

## How it uses Relate

- **Mode: single file.** The whole diary is one file, [`mysick.rl`](mysick.rl), opened with `relate.connect("mysick.rl")`.
- **Why this mode:**
  - **Privacy.** A health diary (symptoms, medication, menstrual cycle) should stay on the user's device. One local, offline file is the privacy story: no server, no account, no upload.
  - **Portability is the sharing feature.** You hand the file to a doctor, merge it with a partner's diary, or point an agent at it. Export, import and merge all work on whole `.rl` files.
  - **Embedded.** Tracing works in airplane mode or in a clinic with no network. The web UI, CLI and MCP server all embed Relate in-process.
  - **Inspectable.** Judges, doctors and agents can open the same file and query it with Cypher.
  - **Trade-off, measured:** relate-db locks a single-file store exclusively while a writer has it open, even against `read_only=True` opens. We tested the alternative, Relate's **directory layout** (any path without the `.rl` suffix, e.g. `MYSICK_DB=mysick.d`). It admits read-only readers beside a live writer, each seeing the snapshot from when it opened. So:
    - **Shipped default:** `mysick.rl`, because one file is what you hand to a doctor or merge with a partner.
    - **Directory stores are fully supported:** `build`, export, adopt and every interface work on them. A read-only reader reopens its snapshot (about 50 ms) before each answer, so it sees the writer's latest commits (`tests/test_graph_native.py`).
    - **Agents connect in this order:** open the diary writable, else read-only (directory layout), else route the call through the running UI's local API on `127.0.0.1`.
- **What the graph models:** 12 node types and 15 edge types (spec §3, plus v2.1's `SUBSTITUTES`). Dashed edges are computed. They are rebuilt after every write, can be deleted in bulk, and always derive from the raw diary edges.

```mermaid
flowchart LR
  P((Person)) -->|ATE skip| M[Meal]
  M -->|INCLUDES| F[FoodItem]
  F -->|HAS_INGREDIENT| I[Ingredient]
  F -->|SAME_AS_PRODUCT| PR[Product]
  P -->|EXPERIENCED| E[SymptomEpisode]
  E -->|OF_TYPE| S[Symptom]
  P -->|TOOK at, dose| MED[Medication]
  P -->|LOGGED| C[Confounder]
  EP[EliminationPlan] -->|TARGETS| I
  D[Digest] -->|SUMMARIZES| I
  R[InteractionRule]
  I -->|SUBSTITUTES note| I2[Ingredient]
  I -.->|SUSPECT_FOR lag, window, score, rank| E
  I -.->|CO_SUSPECT rank, confidence| S
  S -.->|CO_OCCURS count| S
  I -.->|INTERACTS_WITH rule, severity| MED
```

**Graph work is done by Cypher, and every answer shows it.** Each query tool returns a `cypher` field listing the statements it ran, with parameters and row counts. The UI shows this under "Cypher behind this answer", with a one-click "open in console". The traversals:

| Question | Traversal |
|---|---|
| What came before this episode? (`explain_episode`) | `Person-EXPERIENCED->Episode`, then `Person-ATE->Meal-INCLUDES->FoodItem-HAS_INGREDIENT*0..1->` within 72 h |
| Has this item been safe for me? (`safe_history`) | meals containing the item via `HAS_INGREDIENT`, each with `OPTIONAL MATCH` episodes in the next 72 h |
| Who reacted after this shared meal? (`household_compare`) | every `Person-ATE->Meal{id}`, each with their own episodes in the next 72 h |
| Drug–food interactions (`interaction_check`) | `InteractionRule` ingredients ⨝ `Person-ATE->…->Ingredient` ⨝ `Person-TOOK->Medication` inside the rule's window |
| Elimination compliance (`elimination_check`) | intake confirmed through `HAS_INGREDIENT`, never self-report |
| Trace subgraph view | persisted `SUSPECT_FOR` edges into the episode |
| What could I eat instead? (`safe_substitutes`) | `Ingredient-SUBSTITUTES->Ingredient`, then each swap through the same `safe_history` traversal |
| Severity over time (`trends`) | `Person-EXPERIENCED->SymptomEpisode-OF_TYPE->Symptom`, aggregated on render |

Scoring (time windows, quiet exposures, lift, confidence) then runs in Python over those rows. The read-only **Cypher console** (`#/cypher`, `src.cli cypher "…"`, MCP tool `run_cypher`, `POST /api/cypher`) refuses write clauses and has six example queries.

The core trace (`src/engine/queries.py`, `TRACE_QUERY`):

```cypher
MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode {id: $episodeId})-[:OF_TYPE]->(s:Symptom)
MATCH (p)-[:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT*0..1]->(i)
WHERE m.at <= e.started_at AND m.at >= e.started_at - duration({hours: 72})
RETURN m.id AS meal, f.name AS food, i.name AS item, labels(i)[0] AS label,
       duration.inSeconds(m.at, e.started_at).seconds AS lag_s
```

## New in v2.1

All of these are computed from one person's own diary, never pooled across people, and nothing forecast or charted is stored.

- **Zero-install browser demo** (`web/wasm/`). The official `@relate/relate-wasm` 1.5.0 build (Apache-2.0, vendored unmodified in `web/wasm/relate/`) runs in the tab with an in-memory graph. The page loads the bundled seed diary and runs three read-only flows: the single-episode trace (5.1), the meal verdict (5.2) and the long-term ranking (5.3). It uses the same Cypher as the local app; `TRACE_QUERY` is byte-identical. The scoring arithmetic is a line-for-line JS port (`web/wasm/engine.js`). `tests/test_wasm_demo.py` runs those exact files in Node and requires every episode trace, meal verdict and ranking on the seed to match the Python engine. You can drop in your own diary; it is read in the tab, never uploaded, and a reload discards it. If WebAssembly cannot start, the page falls back to precomputed seed answers plus local run instructions.
  - **Why a snapshot, not the `.rl` file:** Relate's WebAssembly build keeps its graph in memory or in OPFS (a catalog plus 64 slot files) and has no way to open a `.rl` container. So the page reads a JSON snapshot of the same raw graph: *Share → Snapshot for the browser demo*, or `python -m src.cli export_snapshot mysick.snapshot.json`. Dropping a `.rl` file explains this and reads nothing. Computed edges are left out of the snapshot and re-derived in the browser.
  - After changing the seed, rebuild the page's data with `python -m src.cli build_wasm_assets` (a test fails if the bundled snapshot drifts).
- **Portion sizes count (dose-response).** A meal item can be `taste`, `small`, `normal` or `large` (×0.5 / 0.5 / 1.0 / 1.5). A large portion before a rash strengthens the hit; a large portion with no problem clears the item more than a taste does. Raw counts stay on screen beside the dose-weighted ones, and **confidence still uses raw counts**, so a big portion can't manufacture confidence. Trace rows carry an `S` / `L` tag.
- **Tomorrow card.** The timeline opens with a per-symptom heads-up for the day's meals: *high* when a high-confidence top-3 suspect was eaten at a normal or large portion, *medium* for other medium+ top-5 suspects (or a small portion of a high one), otherwise low. Symptoms with fewer than 3 episodes say "not enough history to forecast". Labelled "From your own diary history — not a medical prediction."
- **What instead?** `SUBSTITUTES` edges (`data/substitutes.json`, or add your own) suggest swaps for a suspect, and each swap is checked against your own history before it is shown: *clean history* (recommended), *no personal history*, *mixed history*, *too little history*, or excluded as *also a suspect* / *breaks a plan or interacts*. Shrimp → chicken is excluded for Sam because chicken is their #2 bloating suspect; fish is recommended.
- **Trends.** A severity curve per symptom and a calendar heatmap (`#/trends`), with elimination-plan phases shaded. The doctor export now carries the top symptom's curve, still on one page and generated offline.
- **Camera barcode scanning.** *Log → Scan → Scan with camera* uses the browser's built-in `BarcodeDetector`, so decoding happens on the device and works offline. A confirm card shows the product and ingredients first; *Cancel* writes nothing. Unknown codes ask for a name and log at food level, with no product record. Where the browser lacks `BarcodeDetector` (e.g. desktop Windows Chrome), it says so and typed / USB-scanner entry keeps working.
- **Log by photo.** *Log → Photo* turns a meal photo into an **editable draft** with portion steppers; it is saved only when you press *Save*, and the image is never written to the diary. With no vision key (the default) nothing is sent anywhere and you fill the draft in by hand. To get suggestions, `pip install anthropic` and set `ANTHROPIC_API_KEY` (or sign in with `ant auth login` and set `MYSICK_VISION=1`). The photo alone is then sent once to the Claude API (`claude-opus-5-5`, with server-side refusal fallbacks), behind a one-time privacy notice. `MYSICK_VISION=off` disables it.

```powershell
.venv\Scripts\python -m src.cli safe_substitutes shrimp --person Sam
.venv\Scripts\python -m src.cli tomorrow_risk --person Sam --day 2026-11-29
.venv\Scripts\python -m src.cli trends --person Sam --symptom rash
```

## Setup and run

Prerequisites: Python 3.11–3.13 (CI runs 3.11, 3.12 and 3.13 on Linux and 3.13 on Windows; `requirements.txt` is pinned). No API key, no server, no network needed after install.

macOS / Linux:

```bash
git clone https://github.com/alexwangdev/what-make-me-sick.git
cd what-make-me-sick
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m src.api                  # web UI at http://127.0.0.1:8000
```

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m src.api
```

**First result:** open http://127.0.0.1:8000/#/meal/m-1124-dinner. The Tuesday hotpot shows **Strong match** and names shrimp. Then try:

| Page | URL | What you should see |
|---|---|---|
| Trace the hotpot rash | `/#/trace/e-1124-2330-sam` | top suspect shrimp, path hotpot → shrimp paste → shrimp, 5 h lag |
| Suspect ranking | `/#/ranking` | rash: shrimp #1 (3 co-occurrences, 1 quiet, high); bloating: milk #1, medium |
| Household compare | `/#/household` | Sam reacts; Jordan ate the same hotpot and is fine; Lily: insufficient data |
| Confounder-heavy headache | `/#/trace/e-1126-1000-sam` | "No strong food suspect"; sleep and stress lead |
| Trace subgraph | `/#/graph/e-1124-2330-sam` | the candidate subgraph with computed `SUSPECT_FOR` edges |
| Ask the graph | `/#/cypher` | read-only Cypher console; every other page links its own queries here |
| Before eating | `/#/check/grapefruit` | eaten 2 times, plus the grapefruit + atorvastatin interaction |

Other entry points (replace `.venv/bin/python` with `.venv\Scripts\python` on Windows):

```bash
.venv/bin/python -m src.cli build              # rebuild mysick.rl from data/ (idempotent: same counts every time)
.venv/bin/python -m src.cli check_meal m-1124-dinner
.venv/bin/python -m src.mcp.server --db mysick.rl    # MCP server for agents (stdio)
.venv/bin/python -m src.cli cypher "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n"
.venv/bin/python -m pytest -q                  # the 20 acceptance tests from the spec, interface and graph tests
```

## Where the data lives

- **Persistent store:** [`mysick.rl`](mysick.rl) at the repo root, a single-file Relate graph with the 14-day demo diary and its computed edges. Override with `--db` or `MYSICK_DB`.
- **Seed it was built from:** [`data/seed_diary.json`](data/seed_diary.json) (generated by `data/build_seed.py`), [`data/food_dictionary.json`](data/food_dictionary.json), [`data/interaction_rules.json`](data/interaction_rules.json), [`data/products.json`](data/products.json).

**Inspect the graph yourself:** use the in-app console at `/#/cypher`, or stop the web UI (it holds the file lock) and run:

```python
import relate
db = relate.connect("mysick.rl", read_only=True)

# Top computed suspect for each of Sam's rash episodes
for r in db.execute("""
    MATCH (:Person {name:'Sam'})-[:EXPERIENCED]->(e:SymptomEpisode)-[:OF_TYPE]->(:Symptom {name:'rash'})
    MATCH (i:Ingredient)-[s:SUSPECT_FOR]->(e) WHERE s.rank = 1
    RETURN e.started_at AS episode, i.name AS top_suspect, s.lag_hours AS lag_h ORDER BY episode"""):
    print(r)        # shrimp, shrimp, shrimp (lags 3, 2, 5 h)

# Same hotpot, different people
for r in db.execute("""
    MATCH (p:Person)-[:ATE]->(m:Meal {id:'m-1124-dinner'})-[:INCLUDES]->(f:FoodItem)
          -[:HAS_INGREDIENT]->(:Ingredient {name:'shrimp'})
    OPTIONAL MATCH (p)-[:EXPERIENCED]->(e:SymptomEpisode)
      WHERE e.started_at > m.at AND e.started_at <= m.at + duration({hours: 72})
    RETURN p.name AS person, f.name AS via, collect(e.id) AS episodes_after"""):
    print(r)        # Jordan: [] — personal, not "the restaurant was bad"

# Ingredients suspected for more than one symptom
print(db.execute("MATCH (i:Ingredient)-[:CO_SUSPECT]->(s:Symptom) "
                 "RETURN i.name AS ingredient, collect(s.name) AS symptoms").fetchall())
db.close()
```

Features at a glance: offline, **no API key needed** for anything (logging, tracing, rankings, planning, digest, doctor export, sharing, merging). Natural-language logging uses a local rule-based parser and never calls an LLM.

## The demo diary

The diary covers 14 days (Mon 16 to Sun 29 Nov 2026) for three people: **Sam** (primary), **Jordan** (partner) and **Lily** (child). It has 46 meals, 16 episodes and daily sleep, stress and weather logs. Known patterns are buried in it:

| Pattern | What the app returns |
|---|---|
| Shrimp → rash (Sam) | #1 for rash, **high** confidence: 3 co-occurrences, 1 quiet exposure |
| Milk → bloating | #1 for bloating, but only **medium**: 2 quiet exposures, and 2 bloating episodes with no milk |
| Tuesday hotpot | `check_meal` gives **strong match** and names shrimp via shrimp paste (5 h lag), not "hotpot"; beer is a first-time face |
| Ibuprofen + chocolate headache | ibuprofen appears in the medication panel, never in the food ranking |
| Household split | Sam: shrimp suspect · Jordan: ate the same hotpot, no suspect · Lily: 1 co-occurrence, insufficient data |
| Grapefruit + atorvastatin | both overlaps flagged as a live interaction, separate from any food score |
| Headache after 4 h sleep and stress 5/5 | flagged confounder-heavy; sleep and stress lead the panel; no food suspect above low |
| Shrimp ↔ stomach pain | shared suspect for rash and stomach pain; the two symptoms co-occur more than baseline |

Useful ids: hotpot meal `m-1124-dinner`, hotpot rash `e-1124-2330-sam`, ibuprofen headache `e-1121-1600-sam`, confounder-heavy headache `e-1126-1000-sam`.

## Query examples (CLI)

Each command name matches an MCP tool name. Output is JSON. (PowerShell paths shown; use `.venv/bin/python` on macOS / Linux.)

```powershell
.venv\Scripts\python -m src.cli explain_episode e-1124-2330-sam          # who did this one?
.venv\Scripts\python -m src.cli check_meal m-1124-dinner                 # was Tuesday's hotpot the culprit?
.venv\Scripts\python -m src.cli top_suspects --person Sam --symptom bloating
.venv\Scripts\python -m src.cli elimination_check shrimp 2026-11-25 --person Sam
.venv\Scripts\python -m src.cli safe_history rice --person Sam
.venv\Scripts\python -m src.cli household_compare --meal_id m-1124-dinner
.venv\Scripts\python -m src.cli interaction_check --person Sam --ingredient grapefruit
.venv\Scripts\python -m src.cli forward_check shrimp --person Sam         # before eating
.venv\Scripts\python -m src.cli cross_symptom --person Sam
.venv\Scripts\python -m src.cli plan_status --person Sam
.venv\Scripts\python -m src.cli weekly_digest --person Sam
.venv\Scripts\python -m src.cli doctor_export --person Sam --fmt pdf --out summary.pdf
.venv\Scripts\python -m src.cli parse "noodles and a cola at lunch, bloated by three"
.venv\Scripts\python -m src.cli merge_diary other.rl
```

## MCP server (agents)

```powershell
.venv\Scripts\python -m src.mcp.server --db mysick.rl
```

The repo ships an [`.mcp.json`](.mcp.json), so Claude Code and other MCP clients opened in this folder pick the server up automatically.

The server exposes these tools: `explain_episode`, `check_meal`, `top_suspects`, `elimination_check`, `safe_history`, `household_compare`, `interaction_check`, `forward_check`, `cross_symptom`, plus `plan_status`, `weekly_digest`, `doctor_export`, `merge_diary`, `run_cypher` (read-only), and v2.1's `safe_substitutes`, `tomorrow_risk` and `trends`. They run on the same query layer as the UI. Every answer carries the Cypher it ran, so an agent can cite it or re-run it.

relate-db locks a `.rl` file exclusively while a writer has it open. If the web UI is already running, the MCP server and the CLI fall back in this order:

1. Open the diary read-only. This works for a directory-layout diary.
2. Otherwise, send the same calls to the UI's local API at `MYSICK_URL` (default `http://127.0.0.1:8000`).

If nothing answers there, the error says which of these to fix.

## How scoring works

- **Windows:** immediate (0–4 h, weight 1.0), main (4–24 h, weight 0.8) and delayed (24–72 h, weight 0.5), capped at 72 h. Each symptom prefers some windows (in `src/engine/windows.py`). Rash, bloating and stomach pain prefer 0–24 h, reflux prefers 0–4 h, and headache uses the full 0–72 h.
- **Single trace:** time score = base weight × (1 − lag/72 × 0.3). Candidates are grouped by meal. Long-term history only breaks ties and orders meals. Medications, confounders and interaction pairs appear in three separate panels and are never ranked as food.
- **Portions:** each exposure is weighted by its portion (taste/small ×0.5, normal ×1.0, large ×1.5) from `INCLUDES.amount`, or from a food's own `HAS_INGREDIENT.amount` (e.g. the soy in miso soup is small). The trace score is multiplied by it; the long-term rate and negative-evidence factor use dose-weighted counts. Confidence uses raw counts.
- **Long-term score** (per person, per symptom) = (co-occurrence rate × 0.4 + coverage × 0.3 + normalized lift × 0.3) × negative-evidence factor (1 − 0.15 per quiet exposure, floor 0.2).
  - If an episode follows a high-intensity confounder of a kind known for that symptom, it counts at 0.7 weight.
  - A meal whose 72 h follow-up window is still open is "pending". Pending meals are not counted as quiet.
- **Confidence:**
  - **High:** at least 3 co-occurrences, quiet ≤ co-occurrences, coverage ≥ 75 %, and a score at least 1.2 × the runner-up. The coverage rule is what keeps milk at medium.
  - **Medium:** 2 co-occurrences, or at least 3 with many quiet exposures.
  - **Low:** 1 co-occurrence. A low item can never top a ranking.
  - **Insufficient data:** fewer than 3 episodes of the symptom. There is no ranking, only single-episode traces.
- **Computed edges:** `SUSPECT_FOR`, `CO_SUSPECT`, `CO_OCCURS` and the materialized `INTERACTS_WITH` are rebuilt after every write. They can be bulk-deleted (`src.cli delete_computed`) and recomputed with identical scores, because scores are always derived from raw diary edges.

## Interaction rules are illustrative

`data/interaction_rules.json` holds seven example drug–food rules, such as grapefruit + statins, alcohol + metronidazole, and vitamin K foods + warfarin. **It is an illustrative set, not a complete or authoritative clinical database.** Adding a rule is a data change only.

## Sharing

- **Export:** download `mysick.rl` from *Share*, or run `src.cli export_diary out.rl`. You get one file holding the whole diary.
- **Import:** an imported file opens **read-only** until you choose *Adopt*. The previous diary is kept as `mysick.rl.bak`.
- **Merge:** persons, symptoms, ingredients and foods deduplicate by name, and both diaries' meals and episodes are kept.
  - If a meal has the same timestamp and person but different contents, it is reported as a conflict. It is not overwritten.
  - Computed edges are deleted and recomputed after a merge.
- **Doctor export:** a one-page PDF or printable HTML, generated on the device.

## Layout

```
data/          seed diary (+ build_seed.py), food dictionary, interaction rules, barcode product table
src/graph/     schema (12 node / 15 edge types), Store (relate-db on one worker thread, Cypher provenance log), idempotent import
src/engine/    windows & portions, diary snapshot, scoring & confidence, interactions, the 9 queries + read-only Cypher console, computed edges, logging, substitutes & tomorrow forecast (advice.py), photo drafts (photo.py)
src/planner/   elimination planner, weekly digest, trends & charts, doctor export, share / merge, browser snapshot
src/api/       FastAPI app (serves web/)
src/mcp/       MCP server
src/cli.py     CLI mirroring the MCP tool names
web/           single-page UI (vanilla JS, no build step)
web/wasm/      zero-install browser demo: Relate WASM (vendored), engine.js port, seed snapshot, static fallback
tests/         acceptance tests (spec §9 and v2.1 §13), interface tests, graph-vs-snapshot agreement tests, WASM-vs-Python parity (needs Node)
docs/          README screenshots
.github/       CI: pytest on Python 3.11-3.13
```

## Notes and limits

- The spec asks for about 12 seed episodes. The diary has 16, because cross-symptom gating needs at least 3 stomach-pain episodes and the household split needs Lily's rash.
- The spec says chili has "0 co-occurrences" for rash. Chili was in the hotpot that preceded the rash, so it honestly has 1, along with 4 quiet exposures. It still ranks far outside the top 5 (#26).
- Voice input uses the browser's speech recognition, which may need a network connection depending on the browser. Typed text and the rule-based parser always work offline.
- Barcode scanning resolves against the bundled `data/products.json`; there is no online product lookup. Camera scanning needs a browser with `BarcodeDetector`.
- v2.1 seed changes: Sam's 19 Nov lunch is a cucumber roll (was a sushi roll), so fish has a clean rash history for the substitute demo, and some portions are set (small shrimp fried rice on 17 Nov, large shrimp dumplings on 19 Nov). Every v2.0 pattern above still holds. Milk stays at normal portions: making one bloating meal large dropped milk to #2, so test 22 adds its large quiet latte on a copy of the diary instead.
- `safe_history` is a graph traversal that matches a name as a food *or* as an ingredient. So "milk" also counts the milk inside a latte. An earlier snapshot-only version missed those, and `tests/test_graph_native.py` now guards this.
- Not built: accounts, cloud sync, community features. Photo recognition is optional and off without a key.
