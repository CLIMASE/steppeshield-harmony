# Third-party licences

What goes into the Windows build of SteppeShield HARMONY, and under which licence.
Checked 2026-11-14 against:
- the installed packages in `.venv` (`importlib.metadata`: `License-Expression` / `License` / classifiers, and the licence files in each `*.dist-info`);
- what PyInstaller actually packed (`build/work/SteppeShield-HARMONY/PYZ-00.toc` and `build/dist/SteppeShield-HARMONY/_internal`, build of 2026-11-14 16:33, made by `scripts/build.ps1`; re-checked after the Virtual Keyboard removal on the build of 2026-11-14 23:13: 1 035 files, 266 371 230 bytes, 13.9 MB less than before).

**Build of 2026-11-15** (`scripts/build.ps1`, 1 009 files, 138 MB): numpy, pandas and scipy are excluded (HARMONY does not import them; the window was smoke-tested from source with them blocked); the OpenSSL pair from Git for Windows and Qt's OpenSSL TLS plugin (`qopensslbackend.dll`, which would load any libssl-3-x64.dll on the user's PATH) are removed, Qt keeps its Windows TLS backend; the build ships this file (`_internal/THIRD_PARTY_LICENSES.md`), CPython's `LICENSE.txt` (`_internal/licenses/Python`) and the `*.dist-info` folder, with its licence files, of every package in the table below. The script fails if any of that is missing, if a removed file comes back, if a packed package is not in its list, or if a package's dist-info has no licence file. The exe itself was not started: Windows Application Control blocks the unsigned file on this machine.

The licence of HARMONY's own code is not chosen yet. The owner strategy (p. 37) proposes Apache 2.0, but the owner has not decided, and the repository has no `LICENSE` file.

## Needs a decision before public release

| Item | Why it matters | Evidence | Options |
|---|---|---|---|
| Citation text for NASA data | Owner strategy p. 33: FIRMS / NASA data are open "with attribution"; the exact FIRMS citation text is still "to be checked" (сверить текст). | Strategy p. 33, «Лицензии и документы» | Owner adds the official FIRMS citation to the window and the report. |

## Data and fonts shipped in `data/`

| Item | Path | Licence / terms | Evidence |
|---|---|---|---|
| NASA FIRMS active fire detections (MODIS C6.1, VIIRS 375 m; country archive 2023 and NRT 02–09.11.2026) | `data/pilot_v1/data/*.csv` | Open NASA data, used with attribution | Owner strategy p. 33 |
| Oblast boundaries, OpenStreetMap (Overpass, admin_level 4) | `data/boundaries/kz_oblasts.json` | ODbL 1.0, "© OpenStreetMap contributors" (shown on the map) | `license` and `attribution` fields in the file |
| Shaded relief from Copernicus DEM GLO-90 (90 m), heights exaggerated 10x | `data/relief/*.jpg`, `relief.json` | Copernicus DEM licence (free use with attribution): "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved" (shown on the map and in «О программе») | `source` field in `data/relief/relief.json`; built by `scripts/build_relief.py` from tiles fetched by `scripts/fetch_dem.py` (AWS Open Data bucket `copernicus-dem-90m`) |
| Settlements (96, names in Russian), rivers and lakes for Kazakhstan, Natural Earth 5.1.2 (1:10m populated places, rivers + lake centerlines, lakes; downloaded 2026-11-15 from the GitHub tag `v5.1.2` of `nvkelso/natural-earth-vector`) | `data/basemap/vector_v1.json` | Public domain ("No permission is needed to use Natural Earth"); credited on the map as "© Natural Earth" | `source`, `license` fields in the file; built by `scripts/build_basemap.py vector`; three city names updated (Астана, Алматы, Конаев), listed in the file's `renamed` field |
| True-colour summer image of Kazakhstan (lon 46–88, lat 40.3–55.7): MODIS MCD43A4 v061 Nadir BRDF-Adjusted Reflectance, bands 1/4/3, per-pixel median of 4 dates (2024 DOY 185, 201, 217, 234), COG overview ~926 m read 2026-11-15 from Microsoft Planetary Computer (collection `modis-43A4-061`), resampled to the map projection at 1 km, fixed stretch, JPEG | `data/basemap/imagery_v1.jpg`, `imagery_v1.json` | NASA EOSDIS Data Use Guidance: no restrictions on use (NASA-mission data CC0 unless marked); cite Schaaf, C., Wang, Z. (2021). MODIS/Terra+Aqua BRDF/Albedo Nadir BRDF Adjusted Ref Daily L3 Global 500m V061. NASA LP DAAC. doi:10.5067/MODIS/MCD43A4.061. Credited on the map as "снимок NASA MODIS MCD43A4, лето 2024" when the layer is on | `source`, `license` fields in `imagery_v1.json`; built by `scripts/build_basemap.py imagery`. The Planetary Computer STAC labels the collection "proprietary"; the NASA policy above governs the data |
| Forest: share of "Tree cover" pixels per 2 km cell inside Kazakhstan, from ESA WorldCover 10 m 2021 v200 (read 2026-11-15 from Microsoft Planetary Computer, collection `esa-worldcover`, COG overview ~150 m); clipped by the Natural Earth admin-0 outline | `data/basemap/forest_v1.png`, `forest_v1.json` | CC BY 4.0: "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium" (short form on the map when the layer is on) | `source`, `license` fields in `forest_v1.json`; collection licence `CC-BY-4.0` in the Planetary Computer STAC; built by `scripts/build_basemap.py forest`. ESA CCI Land Cover was not used: its CDS licence page allows scientific use and asks approval for commercial promotion, redistribution of derived maps is not stated |
| IBM Plex Mono (Regular, SemiBold) | `data/fonts/*.ttf` | SIL Open Font License 1.1, © 2017 IBM Corp., Reserved Font Name "Plex" | `data/fonts/OFL.txt` |
| Knowledge base and golden questions | `data/knowledge/*.json` | Project's own text (built from the research package, `HARMONY_NEXT`) | `data/knowledge/knowledge.json` header |
| ML layer | `data/ml/layer_v1.json` | Project's own model output from NASA FIRMS data | `ml/export_layer.py` |
| Observed satellite passes | `data/passes/passes_v1.json` | Project's own derivation from NASA FIRMS data | `data/passes/README.md` |
| Static heat source mask | `data/static_mask/` | Project's own derivation from NASA FIRMS data | `data/static_mask/README.md` |

Not shipped, downloaded by scripts with the user's own NASA Earthdata login: NASA AppEEARS point samples (MOD13Q1, MCD64A1, MCD12Q1, VNP13A1, SRTM; `scripts/fetch_recovery.py`, `ml/veg/fetch_veg.py`) and NASA POWER daily weather (`ml/veg/fetch_veg.py`). Terms: open NASA data with attribution (owner strategy p. 33).

## Runtime and native libraries

| Component | Licence | Evidence |
|---|---|---|
| CPython 3.12.10 (`python312.dll`, standard library in `base_library.zip` and PYZ) | PSF License 2.0 (docs: Zero-Clause BSD) | `Python312/LICENSE.txt` |
| bzip2 1.0.8 (`_bz2.pyd`) | bzip2 licence (BSD-like) | `Python312/LICENSE.txt` |
| libffi (`libffi-8.dll`) | MIT | `Python312/LICENSE.txt` |
| OpenSSL 3 (`libssl-3.dll`, `libcrypto-3.dll`, from CPython) | Apache-2.0 | `Python312/LICENSE.txt` (Apache License 2.0 section after libffi) |
| Other libraries inside CPython (expat, mpdecimal, liblzma) | listed in `Python312/LICENSE.txt` and CPython docs; not checked one by one | — |
| SQLite (`sqlite3.dll`) | Public domain | Not in `Python312/LICENSE.txt`; sqlite.org states public domain (not re-checked here) |
| Microsoft Visual C++ runtime (`VCRUNTIME140*.dll`, `MSVCP140*.dll`) | Microsoft Distributable Code, redistribution allowed under the conditions quoted in `Python312/LICENSE.txt` | `Python312/LICENSE.txt` |
| Qt 6.12 libraries (`Qt6Core`, `Qt6Gui`, `Qt6Widgets`, `Qt6Network`, `Qt6Svg`, `Qt6Pdf`, `Qt6OpenGL`) | LGPL-3.0-only (or GPL-2.0/3.0, or commercial) | PySide6 metadata |
| Third-party code inside Qt (PDFium in Qt Pdf, FreeType, HarfBuzz, libjpeg, libtiff, libwebp image plugins) | own permissive licences, listed in Qt's attribution files; not checked here | — |
| Qt Virtual Keyboard — **removed from the build** | GPL-3.0-only or commercial (`SPDX-License-Identifier: LicenseRef-Qt-Commercial OR GPL-3.0-only` in `PySide6/qml/QtQuick/VirtualKeyboard/**/*.qml`) | `scripts/build.ps1` deletes `plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll`, `Qt6VirtualKeyboard.dll` and the libraries only it pulls in: `Qt6Quick.dll`, `Qt6Qml.dll`, `Qt6QmlMeta.dll`, `Qt6QmlModels.dll`, `Qt6QmlWorkerScript.dll` (dependency chain checked with PyInstaller `bindepend`, 2026-11-14). The build fails if any of them is left. |
| `opengl32sw.dll` (Qt software OpenGL) | Not checked here | — |

## Python packages in the build

Version and licence from the installed metadata; licence file inside the package's `.dist-info`.

| Package | Version | Licence | Used for |
|---|---|---|---|
| PySide6_Pdf (`Qt6Pdf.dll`) | 6.12.0.140 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | PDF report |
| PySide6, PySide6_Essentials, PySide6_Addons, shiboken6 | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | window, map, PDF |
| openai | 3.50.0 | Apache-2.0 | AI analyst (Responses API) |
| anyio | 4.16.0 | MIT | openai dependency |
| h11 | 0.16.0 | MIT | openai dependency |
| httpcore2 | 2.16.0 | BSD-3-Clause | openai dependency |
| httpx2 | 2.16.0 | BSD-3-Clause | openai dependency |
| idna | 3.20 | BSD-3-Clause | openai dependency |
| jiter | 0.19.0 | MIT | openai dependency |
| pydantic | 2.14.3 | MIT | openai dependency |
| pydantic_core | 2.50.4 | MIT | openai dependency |
| sniffio | 1.3.1 | MIT OR Apache-2.0 | openai dependency |
| typing_extensions | 4.16.0 | PSF-2.0 | openai dependency |
| annotated-types | 0.8.0 | MIT | openai dependency |
| typing-inspection | 0.4.5 | MIT | openai dependency |
| truststore | 0.10.5 | MIT | system certificates for HTTPS |
| keyring | 25.7.0 | MIT | keys in Windows Credential Manager |
| jaraco.classes | 3.4.0 | MIT | keyring dependency |
| jaraco.context | 6.1.2 | MIT | keyring dependency |
| jaraco.functools | 4.6.0 | MIT | keyring dependency |
| more-itertools | 11.2.1 | MIT | keyring dependency |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause | keyring Windows backend |
| click | 8.5.1 | BSD-3-Clause | picked up by PyInstaller through a dependency (in `PYZ-00.toc` of 2026-11-15) |
| tzdata | 2026.6 | Apache-2.0 | time zone data |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | build-time helper picked up by PyInstaller |
| setuptools | 84.2.1 | MIT | picked up by PyInstaller |

## Development only, not in the build

Not shipped to users: PyInstaller 6.22.3 (GPL-2.0-or-later with the bootloader exception), pyinstaller-hooks-contrib (Apache-2.0 / GPL-2.0), Nuitka 4.1.1 (AGPL-3.0-or-later; the build failed, so it is unused, see DECISIONS.md), lightgbm 4.7.0 (MIT), scikit-learn 1.9.1, statsmodels 0.15.0, joblib, patsy, formulaic, narwhals, cloudpickle, wrapt, interface_meta (`ml/` research scripts), pip, altgraph, pefile.

The OpenAI API itself is used under OpenAI's terms of use, with the user's own key (owner strategy p. 33).
