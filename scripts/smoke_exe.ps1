# Run the built exe offline in --smoke mode from a copy outside the repo and check its report.
# Usage: pwsh scripts/smoke_exe.ps1 [-BlockNetwork]   (-BlockNetwork adds an outbound firewall rule: CI VM only)
param([switch]$BlockNetwork)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
$work = Join-Path ([System.IO.Path]::GetTempPath()) "harmony_smoke"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
New-Item -ItemType Directory $work | Out-Null
Copy-Item -Recurse "$root\build\dist\SteppeShield-HARMONY" $work
$exe = "$work\SteppeShield-HARMONY\SteppeShield-HARMONY.exe"
if ($BlockNetwork) {
    New-NetFirewallRule -DisplayName "harmony-smoke-offline" -Direction Outbound -Program $exe -Action Block | Out-Null
}
$env:HARMONY_DATA = $null
$p = Start-Process -FilePath $exe -ArgumentList "--smoke", "$work\smoke.png" -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "exe exited with $($p.ExitCode)" }
$c = Get-Content "$work\smoke.json" -Raw | ConvertFrom-Json
Write-Output ($c | ConvertTo-Json -Compress)
if ($c.calendar_rows -ne 28 -or $c.empty_rows_labelled -ne 7 -or $c.detections_on_map -ne 3217) {
    throw "unexpected smoke counts"
}
if ($c.window[0] -ge 1900 -and $c.window[1] -ge 1000 -and $c.map_share -lt 0.75) {
    throw "map takes less than 75% of a 1920x1080 window"
}
# Packaged AI path: SDK and keyring load; without a key (CI) or network the answer is a rule card (exit 2).
$a = Start-Process -FilePath $exe -ArgumentList "--ask", "test", "--out", "$work\ask.json", "--db", "$work\ask.sqlite" -PassThru -Wait
$r = Get-Content "$work\ask.json" -Raw | ConvertFrom-Json
Write-Output ("ask: exit=" + $a.ExitCode + " mode=" + $r.mode + " reason=" + $r.reason)
if ($r.mode -eq "error" -or $a.ExitCode -eq 3) { throw "packaged AI path failed: $($r.error)" }
Write-Output "exe smoke ok (offline=$BlockNetwork)"
