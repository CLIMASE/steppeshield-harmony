# Owner decisions

Resolved conflicts between the strategy tab and the technical spec (T1–T12) of `HARMONY_Strategy_and_Spec.pdf`.

| Date | Topic | Strategy | Spec | Decision |
|---|---|---|---|---|
| 2026-11-13 | AI tools | `get_active_filter`, `get_calendar_rows`, `compare_platforms`, `get_observation_sources`, `search_research` | T4: `query_detections`, `get_coverage`, `get_source_events`, `get_anomaly`, `search_knowledge` | T4 set, plus `get_active_filter` for `filter_snapshot` |
| 2026-11-13 | Tool calls per answer | up to 6 | T4/T7: up to 4 | up to 6 (overrides T4/T7) |
| 2026-11-13 | ML training years | 2012–2024 | T9: 2022–2024 | 2012–2024, 2025 held out; MODIS 6.03 and 61.03 kept as separate branches |
| 2026-11-13 | ML unit | area × UTC date × D/N | T9: 10 km cell × ISO week × platform group | 10 km cell × ISO week × platform group |
