# Owner decisions

Resolved conflicts between the strategy tab and the technical spec (T1–T12) of `HARMONY_Strategy_and_Spec.pdf`.

| Date | Topic | Strategy | Spec | Decision |
|---|---|---|---|---|
| 2026-11-13 | AI tools | `get_active_filter`, `get_calendar_rows`, `compare_platforms`, `get_observation_sources`, `search_research` | T4: `query_detections`, `get_coverage`, `get_source_events`, `get_anomaly`, `search_knowledge` | T4 set, plus `get_active_filter` for `filter_snapshot` |
| 2026-11-13 | Tool calls per answer | up to 6 | T4/T7: up to 4 | up to 6 (overrides T4/T7) |
| 2026-11-13 | ML training years | 2012–2024 | T9: 2022–2024 | 2012–2024, 2025 held out; MODIS 6.03 and 61.03 kept as separate branches |
| 2026-11-13 | `observation_row` schema | — | T2: no `daynight`, `n_detections NOT NULL`, no cells/flags | Follow the pilot contract: add `daynight`, `product`, nullable `n_detections`/`n_cells` with `CHECK > 0` (empty row = NULL, never 0), delivery/partial flags, source refs, record versions. Extra table `detection_source(det_id, source, line)` for "open source row". |
| 2026-11-13 | Map share of the window | map >= 75% of the window | inspector 300 px always on the right | Map >= 75% in the default state (inspector hidden until the first selection); with the inspector open about 64% at 1920x1080, as in the strategy layout. Revisit if the 75% rule must hold in every state (overlay inspector). |
| 2026-11-13 | ML unit | area × UTC date × D/N | T9: 10 km cell × ISO week × platform group | 10 km cell × ISO week × platform group |
| 2026-11-13 | Packager | pyside6-deploy (Nuitka), fallback PyInstaller | T10: same | PyInstaller onedir for now (`scripts/build.ps1`): Nuitka 4.1.1 failed locally because its downloaded MinGW 15.2 lacks `structuredquerycondition.h`. Retry Nuitka with MSVC Build Tools or `--zig`. The exe is checked in CI (`scripts/smoke_exe.ps1 -BlockNetwork`): local Windows App Control blocks unsigned executables until code signing is in place. |
| 2026-11-14 | MODIS product versions in the archive | ML on 2012–2024, versions not mixed | T9: same | Archive has MODIS 6.2 (2001–2017), 6.03 (2018–2022), 61.03 (2023–2025); VIIRS S-NPP and NOAA-20 are version 2 throughout. Seasonal norm and ML are built on VIIRS S-NPP v2 (2012–2024) and NOAA-20 v2 (2018–2024) as the primary series; MODIS (Aqua) is modelled separately per version branch, and the 6.03→61.03 transition gets its own check before anything is joined. |
| 2026-11-14 | Anomaly flag without coverage masks | — | T9: anomaly requires coverage not coverage_unknown | No coverage masks yet (science branch), so `is_anomaly` stays false. The experimental ML layer computes the norm, interval and source_sensitive per protocol and labels weeks above the 95th percentile as "above the norm, coverage unknown", never as an anomaly. |
| 2026-11-14 | ML pre-registration | — | T9: PREREG frozen by hash before looking at 2025 | `ml/PREREG.md` approved (positive-only counts, 5–95 % interval with 88–92 % coverage, 1°×1° blocks) and frozen: SHA-256 `44991a649bd9c0f8e833c5ce915d7e370848654456ee481cb21e8a475f4c8177` (LF line endings). |
