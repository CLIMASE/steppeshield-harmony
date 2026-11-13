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
| `src/harmony/tools.py` | Read-only AI tools with strict JSON schemas: `get_active_filter`, `query_detections`, `get_coverage`, `get_source_events`, `get_anomaly`, `search_knowledge`. Arguments can only narrow the active filter; max 200 rows. |
| `data/knowledge/` | Copies of `HARMONY_NEXT` `knowledge.json` (17 rules + 146 excerpts) and `golden_questions.json`. |
| `tests/` | `unittest` tests. |

## Commands

```
python -X utf8 oracle/pilot_oracle.py
python -X utf8 -m unittest discover -s tests -v
```

Expected oracle result: 31 hashes, 152 rows, 3395 detections, 98 empty rows, 7 acceptance checks, 0 failures.
CI runs both on `windows-latest` (`.github/workflows/ci.yml`).
