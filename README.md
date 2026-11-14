# SteppeShield HARMONY

Offline Windows desktop GIS for MODIS/VIIRS active-fire detections over Kazakhstan.
Strategy and technical spec live outside this repo (owner's `HARMONY_Strategy_and_Spec.pdf`). Research report: `data/pilot_v1/SteppeShield_HARMONY.pdf`.

An empty calendar row means "no records in the snapshot, observability unknown" — never zero, never "no fires".

## Layout

| Path | What |
|---|---|
| `data/pilot_v1/` | Frozen copy of `HARMONY_CLAUDE_HANDOFF/research` (31 files + `SHA256SUMS.txt`). Read-only: do not run `completion/build_pilot_fixture.py` here, it overwrites files next to it. |
| `oracle/pilot_oracle.py` | Data oracle. Recomputes the pilot from raw CSVs, manifests and the contract, compares every field of calendar CSV/JSON and trace, stdlib only, never imports `harmony`. The hash of `SHA256SUMS.txt` is pinned in the oracle. |
| `src/harmony/db.py` | SQLite schema (T2 + `DECISIONS.md`), R*Tree probe with fallback, WAL. |
| `src/harmony/ingest.py` | `ingest_pilot(conn, dir)`: validates manifest hashes, headers and every record before writing, then one transaction. |
| `src/harmony/filters.py` | `FilterState` (T3) and `digest()` for `filter_snapshot`. |
| `src/harmony/tools.py` | Read-only AI tools with strict JSON schemas: `get_active_filter`, `query_detections`, `get_coverage`, `get_source_events`, `get_anomaly`, `get_recovery`, `search_knowledge` (7). Arguments can only narrow the active filter; max 200 rows. |
| `src/harmony/prompts/analyst_v1.md` | Strict analyst instruction v1 + 12 examples in `analyst_v1_examples.json` (generated from train splits only). |
| `src/harmony/validator.py` | Code check of every AI answer: JSON shape, `filter_snapshot`, evidence returned by tools, numbers present in tool output, forbidden statements, required limitations, ≤6 tool calls. |
| `src/harmony/analyst.py` | `ExplainService`: tool loop, one retry, rule-based card offline or on rejection, `ai_log`. |
| `src/harmony/ai_provider.py` | The only OpenAI code: GPT-6.1 Sol via Responses API, `reasoning.effort=low`, strict JSON schema, key from Windows Credential Manager. |
| `evals/build_datasets.py` | Generates D1 (300) and D2 (150) with reference answers from real tool output; all references pass the validator. |
| `evals/run_golden.py` | Live release gate on G01–G17; writes a report to `evals/runs/`. |
| `data/knowledge/` | Copies of `HARMONY_NEXT` `knowledge.json` (17 rules + 146 excerpts) and `golden_questions.json`. |
| `tests/` | `unittest` tests. |

## Commands

```
python -X utf8 oracle/pilot_oracle.py
python -X utf8 -m unittest discover -s tests -v
```

AI analyst (needs network and your own OpenAI key; the key is typed hidden and stored only in Windows Credential Manager):

```
python -m venv .venv && .venv\Scripts\pip install -e .[ai]
.venv\Scripts\python -m harmony.keys set
.venv\Scripts\python -m harmony.keys check
.venv\Scripts\python -X utf8 evals\run_golden.py --effort low
```

Desktop window and standalone build (PySide6 6.12, PyInstaller 6.22.3):

```
.venv\Scripts\pip install -e .[gui] pyinstaller==6.22.3
.venv\Scripts\python -m harmony.app
pwsh scriptsuild.ps1          # -> build\dist\SteppeShield-HARMONY\SteppeShield-HARMONY.exe
pwsh scripts\smoke_exe.ps1      # runs the exe in --smoke mode from a copy outside the repo
```

Analyst tab: type a question (or select a calendar row and press Ctrl+I). A rule card from the DB appears at once;
the GPT-6.1 Sol answer replaces it after the validator passes it (links in "Основание" select calendar rows). An answer
for a filter that changed meanwhile is marked as stale. Without a key or network the card stays, with the reason.
Headless check of the packaged AI: `SteppeShield-HARMONY.exe --ask "question" --out r.json` (exit 0 AI, 2 card, 3 error).

The CI `package` job builds the exe on a clean windows-latest VM, runs it with outbound network blocked and uploads it as an artifact. An unsigned exe can be blocked by Windows App Control / SmartScreen until code signing (T10).

Expected oracle result: 31 hashes, 152 rows, 3395 detections, 98 empty rows, 7 acceptance checks, 0 failures.
CI runs both on `windows-latest` (`.github/workflows/ci.yml`).
