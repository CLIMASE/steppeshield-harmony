# Build the standalone Windows app (onedir) with PyInstaller — spec T10 fallback packager.
# Nuitka (pyside6-deploy) is the primary packager; see DECISIONS.md for why it is not used yet.
# Usage: pwsh scripts/build.ps1   (from the repo root, inside a venv with PySide6 and PyInstaller)
# No "Stop" here: PyInstaller logs to stderr, which Windows PowerShell 5.1 would treat as an error.
$root = (Resolve-Path "$PSScriptRoot\..").Path
python -m PyInstaller "$root\main.py" --name SteppeShield-HARMONY --noconfirm --clean --onedir --windowed `
    --paths "$root\src" --collect-submodules harmony `
    --hidden-import keyring.backends.Windows --copy-metadata keyring --hidden-import openai `
    --add-data "$root\data\pilot_v1;data\pilot_v1" --add-data "$root\data\knowledge;data\knowledge" --add-data "$root\data\ml;data\ml" `
    --add-data "$root\data\boundaries;data\boundaries" --add-data "$root\data\fonts;data\fonts" `
    --add-data "$root\data\passes;data\passes" --add-data "$root\data\static_mask;data\static_mask" `
    --add-data "$root\src\harmony\prompts;harmony\prompts" `
    --distpath "$root\build\dist" --workpath "$root\build\work" --specpath "$root\build"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output "built: $root\build\dist\SteppeShield-HARMONY\SteppeShield-HARMONY.exe"
