# What Made Me Sick

**I already feel sick. What did I eat, take, or do in the 4–72 hours before, and what is the evidence?**

What Made Me Sick is a backward-tracing food and symptom diary. You log meals, symptoms, medication and context such as sleep and stress. The app keeps the diary as a temporal graph in one local `.rl` file ([relate-db](https://pypi.org/project/relate-db/)). When a symptom appears, it walks back through time windows and returns ranked suspects down to the ingredient. Every suspect comes with its evidence: how often it came before an episode and how often it was eaten with no problem.

> **Not a diagnosis.** Results are correlation suspects with evidence, never causes. Correlation is not causation. Severe or recurring symptoms need a clinician.

- Works fully offline. There are no accounts, no cloud and no external services.
- **No API key is needed** for any core feature: logging, tracing, rankings, planning, the digest, the doctor export, sharing and merging. Natural-language logging uses a local rule-based parser. No LLM is required, and the parser doesn't call one.
- The same `.rl` file opens in the web UI, the CLI and the MCP server.

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m src.cli build        # one command: (re)build mysick.rl from data/ (idempotent)
.venv\Scripts\python -m src.api              # web UI at http://127.0.0.1:8000
```

The repo includes a prebuilt `mysick.rl` holding the demo diary. `build` recreates it from `data/`. Developed on Python 3.13; requires 3.10+.

Run the tests (the 20 acceptance tests from the spec, plus interface tests):

```powershell
.venv\Scripts\python -m pytest -q
```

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

Each command name matches an MCP tool name. Output is JSON.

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
