# Build the standalone Windows app (onedir) with PyInstaller — spec T10 fallback packager.
# Nuitka (pyside6-deploy) is the primary packager; see DECISIONS.md for why it is not used yet.
# Usage: pwsh scripts/build.ps1   (from the repo root, inside a venv with PySide6 and PyInstaller)
# No "Stop" here: PyInstaller logs to stderr, which Windows PowerShell 5.1 would treat as an error.
$root = (Resolve-Path "$PSScriptRoot\..").Path
# Licence notices ship with the program (LGPL / MIT / BSD require it): every shipped package's .dist-info (licence
# files inside), CPython's LICENSE.txt and THIRD_PARTY_LICENSES.md. Keep this list in step with that file.
$shipped = @("PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "openai", "anyio", "h11", "httpcore2",
    "httpx2", "idna", "jiter", "pydantic", "pydantic_core", "sniffio", "typing_extensions", "annotated-types",
    "typing-inspection", "truststore", "keyring", "jaraco.classes", "jaraco.context", "jaraco.functools",
    "more-itertools", "pywin32-ctypes", "tzdata", "click", "packaging", "setuptools")
$meta = $shipped | ForEach-Object { "--copy-metadata"; $_ }
$pyLicense = (python -c "import sys, os; print(os.path.join(sys.base_prefix, 'LICENSE.txt'))")
# numpy / pandas / scipy are not imported by HARMONY (only by ml/ research scripts): keep them out of the build
python -m PyInstaller "$root\main.py" --name SteppeShield-HARMONY --noconfirm --clean --onedir --windowed `
    --paths "$root\src" --collect-submodules harmony `
    --exclude-module numpy --exclude-module pandas --exclude-module scipy @meta `
    --add-data "$root\THIRD_PARTY_LICENSES.md;." --add-data "$pyLicense;licenses\Python" `
    --hidden-import keyring.backends.Windows --hidden-import openai `
    --add-data "$root\data\pilot_v1;data\pilot_v1" --add-data "$root\data\knowledge;data\knowledge" --add-data "$root\data\ml;data\ml" `
    --add-data "$root\data\boundaries;data\boundaries" --add-data "$root\data\fonts;data\fonts" `
    --add-data "$root\data\passes;data\passes" --add-data "$root\data\static_mask;data\static_mask" `
    --add-data "$root\data\relief;data\relief" --add-data "$root\data\basemap;data\basemap" `
    --add-data "$root\data\recovery;data\recovery" `
    --add-data "$root\src\harmony\prompts;harmony\prompts" `
    --distpath "$root\build\dist" --workpath "$root\build\work" --specpath "$root\build"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
# Qt Virtual Keyboard is GPL-3.0-only (not LGPL like the rest of Qt) and HARMONY has no on-screen keyboard.
# PyInstaller collects every platforminputcontexts plugin with no option to skip one, so drop it here, with the Qt
# libraries only it pulls in (plugin -> Qt6VirtualKeyboard -> Qt6Quick -> Qt6Qml*; checked with bindepend 2026-11-14).
# Moving to pyside6-deploy (Nuitka) needs the same exclusion.
$dist = "$root\build\dist\SteppeShield-HARMONY"
$qt = "$dist\_internal\PySide6"
if (-not (Test-Path -LiteralPath $qt)) { Write-Output "no $qt (PyInstaller layout changed?)"; exit 1 }
$gpl = @("plugins\platforminputcontexts", "Qt6VirtualKeyboard*.dll", "Qt6Quick.dll", "Qt6Qml*.dll")
foreach ($p in $gpl) { Remove-Item -Path "$qt\$p" -Recurse -Force -ErrorAction SilentlyContinue }
$left = @(Get-ChildItem -Path $dist -Recurse -File | Where-Object { $_.Name -match "VirtualKeyboard|^Qt6Quick|^Qt6Qml" })
if ($left.Count -gt 0) { Write-Output "still in the build: $($left.FullName -join ', ')"; exit 1 }
# PyInstaller's QtNetwork hook picks up OpenSSL from PATH (Git for Windows: libssl-3-x64.dll, libcrypto-3-x64.dll),
# a copy that depends on the build machine. HARMONY does no Qt networking (HTTPS goes through Python's own _ssl with
# CPython's libssl-3.dll). Drop the stray pair and Qt's OpenSSL TLS plugin, which would load whatever
# libssl-3-x64.dll the user's PATH has; Qt keeps its Windows (schannel) TLS backend.
Remove-Item -Path "$dist\_internal\libssl-3-x64.dll", "$dist\_internal\libcrypto-3-x64.dll", "$qt\plugins\tls\qopensslbackend.dll" `
    -Force -ErrorAction SilentlyContinue
$check = @(Get-ChildItem -Path $dist -Recurse -File | Where-Object { $_.Name -match "-3-x64\.dll$|^qopensslbackend|^numpy|^scipy|^pandas" }) +
    @(Get-ChildItem -Path $dist -Recurse -Directory | Where-Object { $_.Name -match "^(numpy|scipy|pandas)(\.libs)?$" })
if ($check.Count -gt 0) { Write-Output "should not be in the build: $($check.FullName -join ', ')"; exit 1 }
foreach ($f in @("$dist\_internal\THIRD_PARTY_LICENSES.md", "$dist\_internal\licenses\Python\LICENSE.txt")) {
    if (-not (Test-Path -LiteralPath $f)) { Write-Output "licence file missing: $f"; exit 1 }
}
# dist-info names vary ("jaraco.classes-3.4.0", "jaraco_context-6.1.2", "pyside6_addons-6.12.0"): compare normalised
$infos = @(Get-ChildItem -Path "$dist\_internal" -Directory -Filter "*.dist-info")
$norm = { param($n) ($n -replace '-[^-]+\.dist-info$', '') -replace '[-_.]', '_' }
$have = $infos | ForEach-Object { & $norm $_.Name }
$want = $shipped | ForEach-Object { $_ -replace '[-_.]', '_' }
$noMeta = @($shipped | Where-Object { ($_ -replace '[-_.]', '_') -notin $have })
if ($noMeta.Count -gt 0) { Write-Output "no licence metadata for: $($noMeta -join ', ')"; exit 1 }
# a package PyInstaller picked up on its own (as click was) must be added to $shipped and THIRD_PARTY_LICENSES.md
$extra = @($infos | Where-Object { (& $norm $_.Name) -notin $want } | ForEach-Object { $_.Name })
if ($extra.Count -gt 0) { Write-Output "not listed in `$shipped / THIRD_PARTY_LICENSES.md: $($extra -join ', ')"; exit 1 }
$noText = @($infos | Where-Object { -not (Get-ChildItem -Path $_.FullName -Recurse -File |
    Where-Object { $_.Name -match '^(LICEN[CS]E|COPYING|NOTICE|AUTHORS)' }) } | ForEach-Object { $_.Name })
if ($noText.Count -gt 0) { Write-Output "no licence file inside: $($noText -join ', ')"; exit 1 }
Write-Output "built: $root\build\dist\SteppeShield-HARMONY\SteppeShield-HARMONY.exe"
