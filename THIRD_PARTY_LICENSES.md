# Third-party licences

What goes into the Windows build of SteppeShield HARMONY, and under which licence.
Checked 2026-11-14 against:
- the installed packages in `.venv` (`importlib.metadata`: `License-Expression` / `License` / classifiers, and the licence files in each `*.dist-info`);
- what PyInstaller actually packed (`build/work/SteppeShield-HARMONY/PYZ-00.toc` and `build/dist/SteppeShield-HARMONY/_internal`, build of 2026-11-14 16:33, made by `scripts/build.ps1`; re-checked after the Virtual Keyboard removal on the build of 2026-11-14 23:13: 1 035 files, 266 371 230 bytes, 13.9 MB less than before).

The licence of HARMONY's own code is not chosen yet. The owner strategy (p. 37) proposes Apache 2.0, but the owner has not decided, and the repository has no `LICENSE` file.

## Needs a decision before public release

| Item | Why it matters | Evidence | Options |
|---|---|---|---|
| numpy, pandas, scipy (with OpenBLAS, LAPACK, GCC runtime) are in the build | HARMONY's code does not import them (`src/harmony/`: no `numpy`/`pandas`/`scipy` imports), so they add size and licence notices for nothing. All are permissive; the GCC runtime has the GCC runtime library exception. | `PYZ-00.toc`; `_internal/numpy.libs`, `_internal/scipy.libs` | Exclude them from the build, or keep and ship their notices. |
| OpenSSL DLLs come from two places | The build has `libssl-3.dll` / `libcrypto-3.dll` from CPython **and** `libssl-3-x64.dll` / `libcrypto-3-x64.dll` from `C:\Program Files\Git\mingw64\bin` (Git for Windows, found on PATH). The second pair depends on the build machine; its version is not recorded. | `build/work/SteppeShield-HARMONY/COLLECT-00.toc` | Exclude the Git copies in the build, or record their source and version. |
| Licence texts are not shipped | `THIRD_PARTY_LICENSES.md` and most licence files (Qt LGPL, MIT/BSD packages) are not copied into `build/dist`: only 5 `*.dist-info` folders are there (httpcore2, httpx2, keyring, numpy, pydantic). LGPL and MIT/BSD require the notices to ship with the program. | `scripts/build.ps1` (no `--add-data` for them); `build/dist/SteppeShield-HARMONY/_internal` | Add this file and the licence texts with `--add-data` / `--copy-metadata`. |
| Citation text for NASA data | Owner strategy p. 33: FIRMS / NASA data are open "with attribution"; the exact FIRMS citation text is still "to be checked" (сверить текст). | Strategy p. 33, «Лицензии и документы» | Owner adds the official FIRMS citation to the window and the report. |

## Data and fonts shipped in `data/`

| Item | Path | Licence / terms | Evidence |
|---|---|---|---|
| NASA FIRMS active fire detections (MODIS C6.1, VIIRS 375 m; country archive 2023 and NRT 02–09.11.2026) | `data/pilot_v1/data/*.csv` | Open NASA data, used with attribution | Owner strategy p. 33 |
| Oblast boundaries, OpenStreetMap (Overpass, admin_level 4) | `data/boundaries/kz_oblasts.json` | ODbL 1.0, "© OpenStreetMap contributors" (shown on the map) | `license` and `attribution` fields in the file |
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
| OpenSSL 3 (`libssl-3-x64.dll`, `libcrypto-3-x64.dll`, from Git for Windows) | Apache-2.0 for OpenSSL 3; build of this copy not checked | `COLLECT-00.toc`; see "Needs a decision" |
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
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0; bundled OpenBLAS (BSD-3-Clause), LAPACK (BSD-3-Clause-Open-MPI), GCC runtime (GPL-3.0-or-later WITH GCC-exception-3.1) | not imported by HARMONY |
| pandas | 3.1.1 | BSD-3-Clause | not imported by HARMONY |
| scipy | 1.18.1 | BSD-3-Clause (classifier "BSD License"); bundled OpenBLAS, LAPACK, GCC runtime as numpy | not imported by HARMONY |
| python-dateutil | 4.0.0 | BSD-3-Clause | pandas dependency |
| tzdata | 2026.6 | Apache-2.0 | time zone data |
| threadpoolctl | 3.8.0 | BSD-3-Clause | scipy dependency |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | build-time helper picked up by PyInstaller |
| setuptools | 84.2.1 | MIT | picked up by PyInstaller |

## Development only, not in the build

Not shipped to users: PyInstaller 6.22.3 (GPL-2.0-or-later with the bootloader exception), pyinstaller-hooks-contrib (Apache-2.0 / GPL-2.0), Nuitka 4.1.1 (AGPL-3.0-or-later; the build failed, so it is unused, see DECISIONS.md), lightgbm 4.7.0 (MIT), scikit-learn 1.9.1, statsmodels 0.15.0, joblib, patsy, formulaic, narwhals, cloudpickle, wrapt, interface_meta (`ml/` research scripts), pip, altgraph, pefile.

The OpenAI API itself is used under OpenAI's terms of use, with the user's own key (owner strategy p. 33).
