# What Made Me Sick

**A backward-tracing food and symptom diary: when you already feel sick, it walks a Relate graph back through the last 72 hours and names the suspect ingredient, with the evidence.**

> **Not a diagnosis.** Results are correlation suspects with evidence, never causes. Correlation is not causation. Severe or recurring symptoms need a clinician.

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
  - **Trade-off:** a single-file store is locked by the process that has it open. While the web UI runs, the CLI and MCP server detect the lock and route calls through the UI's local API on `127.0.0.1`.
- **What the graph models:** 12 node types and 14 edge types (spec §3).

```
(:Person)-[:ATE]->(:Meal)-[:INCLUDES]->(:FoodItem)-[:HAS_INGREDIENT]->(:Ingredient)
(:Person)-[:EXPERIENCED]->(:SymptomEpisode)-[:OF_TYPE]->(:Symptom)
(:Person)-[:TOOK {at, dose}]->(:Medication)        (:Person)-[:LOGGED]->(:Confounder {kind})
(:FoodItem)-[:SAME_AS_PRODUCT]->(:Product)         (:EliminationPlan)-[:TARGETS]->(:Ingredient)
(:InteractionRule)  (:Digest)-[:SUMMARIZES]->(:Ingredient|:Symptom)

computed, bulk-deletable, recomputed after every write:
(:Ingredient|:FoodItem)-[:SUSPECT_FOR {lag_hours, window, score, rank}]->(:SymptomEpisode)
(:Ingredient)-[:CO_SUSPECT]->(:Symptom)   (:Symptom)-[:CO_OCCURS {count}]->(:Symptom)
(:Ingredient)-[:INTERACTS_WITH {rule_id, severity}]->(:Medication)
```

The core trace is a Cypher traversal (`src/engine/queries.py`, `TRACE_QUERY`):

```cypher
MATCH (p:Person)-[:EXPERIENCED]->(e:SymptomEpisode {id: $episodeId})-[:OF_TYPE]->(s:Symptom)
MATCH (p)-[:ATE]->(m:Meal)-[:INCLUDES]->(f:FoodItem)-[:HAS_INGREDIENT*0..1]->(i)
WHERE m.at <= e.started_at AND m.at >= e.started_at - duration({hours: 72})
RETURN m.id AS meal, f.name AS food, i.name AS item, labels(i)[0] AS label,
       duration.inSeconds(m.at, e.started_at).seconds AS lag_s
```

## Setup and run

Prerequisites: Python 3.10+ (developed on 3.13). No API key, no server, no network needed after install.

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
| Before eating | `/#/check/grapefruit` | eaten 2 times, plus the grapefruit + atorvastatin interaction |

Other entry points (replace `.venv/bin/python` with `.venv\Scripts\python` on Windows):

```bash
.venv/bin/python -m src.cli build              # rebuild mysick.rl from data/ (idempotent: same counts every time)
.venv/bin/python -m src.cli check_meal m-1124-dinner
.venv/bin/python -m src.mcp.server --db mysick.rl    # MCP server for agents (stdio)
.venv/bin/python -m pytest -q                  # the 20 acceptance tests from the spec + interface tests
```

## Where the data lives

- **Persistent store:** [`mysick.rl`](mysick.rl) at the repo root, a single-file Relate graph with the 14-day demo diary and its computed edges. Override with `--db` or `MYSICK_DB`.
- **Seed it was built from:** [`data/seed_diary.json`](data/seed_diary.json) (generated by `data/build_seed.py`), [`data/food_dictionary.json`](data/food_dictionary.json), [`data/interaction_rules.json`](data/interaction_rules.json), [`data/products.json`](data/products.json).

**Inspect the graph yourself** (stop the web UI first; it holds the file lock):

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

The server exposes these tools: `explain_episode`, `check_meal`, `top_suspects`, `elimination_check`, `safe_history`, `household_compare`, `interaction_check`, `forward_check`, `cross_symptom`, plus `plan_status`, `weekly_digest`, `doctor_export` and `merge_diary`. They run on the same query layer as the UI.

relate-db locks the `.rl` file exclusively while a writer has it open. If the web UI is already running, the MCP server and the CLI detect the lock and send the same calls to the UI's local API at `127.0.0.1` instead. That address is set by `MYSICK_URL` (default `http://127.0.0.1:8000`).

## How scoring works

- **Windows:** immediate (0–4 h, weight 1.0), main (4–24 h, weight 0.8) and delayed (24–72 h, weight 0.5), capped at 72 h. Each symptom prefers some windows (in `src/engine/windows.py`). Rash, bloating and stomach pain prefer 0–24 h, reflux prefers 0–4 h, and headache uses the full 0–72 h.
- **Single trace:** time score = base weight × (1 − lag/72 × 0.3). Candidates are grouped by meal. Long-term history only breaks ties and orders meals. Medications, confounders and interaction pairs appear in three separate panels and are never ranked as food.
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

- **Export:** download `mysick.rl` from *Export & share*, or run `src.cli export_diary out.rl`. You get one file holding the whole diary.
- **Import:** an imported file opens **read-only** until you choose *Adopt*. The previous diary is kept as `mysick.rl.bak`.
- **Merge:** persons, symptoms, ingredients and foods deduplicate by name, and both diaries' meals and episodes are kept.
  - If a meal has the same timestamp and person but different contents, it is reported as a conflict. It is not overwritten.
  - Computed edges are deleted and recomputed after a merge.
- **Doctor export:** a one-page PDF or printable HTML, generated on the device.

## Layout

```
data/          seed diary (+ build_seed.py), food dictionary, interaction rules, barcode product table
src/graph/     schema (12 node / 14 edge types), Store (relate-db on one worker thread), idempotent import
src/engine/    windows, diary snapshot, scoring & confidence, interactions, the 9 queries, computed edges, logging
src/planner/   elimination planner, weekly digest, doctor export, share / merge
src/api/       FastAPI app (serves web/)
src/mcp/       MCP server
src/cli.py     CLI mirroring the MCP tool names
web/           single-page UI (vanilla JS, no build step)
tests/         acceptance tests (spec §9) + interface tests
```

## Notes and limits

- The spec asks for about 12 seed episodes. The diary has 16, because cross-symptom gating needs at least 3 stomach-pain episodes and the household split needs Lily's rash.
- The spec says chili has "0 co-occurrences" for rash. Chili was in the hotpot that preceded the rash, so it honestly has 1, along with 4 quiet exposures. It still ranks far outside the top 5 (#26).
- Voice input uses the browser's speech recognition, which may need a network connection depending on the browser. Typed text and the rule-based parser always work offline.
- Barcode scanning resolves against the bundled `data/products.json`. Type the code or use a USB scanner. Camera scanning is not included.
- Not built: accounts, cloud sync, community features, photo food recognition.
