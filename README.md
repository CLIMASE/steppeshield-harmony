# SteppeShield HARMONY

Offline Windows desktop GIS for MODIS/VIIRS active-fire detections over Kazakhstan.
Strategy and technical spec live outside this repo (owner's `HARMONY_Strategy_and_Spec.pdf`). Research report: `data/pilot_v1/SteppeShield_HARMONY.pdf`.

An empty calendar row means "no records in the snapshot, observability unknown" — never zero, never "no fires".

## Layout

| Path | What |
|---|---|
| `data/pilot_v1/` | Frozen copy of `HARMONY_CLAUDE_HANDOFF/research` (31 files + `SHA256SUMS.txt`). Read-only: do not run `completion/build_pilot_fixture.py` here, it overwrites files next to it. |
| `oracle/pilot_oracle.py` | Data oracle. Recomputes the pilot from raw CSVs, manifests and the contract, compares every field of calendar CSV/JSON and trace, stdlib only, never imports `harmony`. The hash of `SHA256SUMS.txt` is pinned in the oracle. |
| `src/harmony/` | Application package (empty skeleton). |
| `tests/` | `unittest` tests. |

## Commands

```
python -X utf8 oracle/pilot_oracle.py
python -X utf8 -m unittest discover -s tests -v
```

Expected oracle result: 31 hashes, 152 rows, 3395 detections, 98 empty rows, 7 acceptance checks, 0 failures.
CI runs both on `windows-latest` (`.github/workflows/ci.yml`).
