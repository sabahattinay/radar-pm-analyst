# Remove (per user). Runs from Windows "Apps" (Settings > Apps > <APP_NAME> > Uninstall).
# Removes the program, its shortcuts and the Apps entry. Your data (packages, notes, effort, test cases,
# Jira token) in %LOCALAPPDATA%\<APP_NAME> (or the older %LOCALAPPDATA%\<LEGACY_NAME>) is kept unless you
# answer "Y" or pass -Purge.
param([string]$Target, [switch]$Purge, [switch]$Yes)

$ErrorActionPreference = "Stop"
$AppName, $LegacyName, $AppId = "Radar", "Clearance", "preflight-desk"
if (-not $Target) { $Target = Join-Path $env:LOCALAPPDATA "Programs\$AppName" }
$init = Join-Path $Target "preflight\__init__.py"
if (Test-Path $init) {   # the installed copy says its own names
    $text = Get-Content -Raw -Encoding UTF8 $init
    if ($text -match '(?m)^APP_NAME\s*=\s*"([^"]+)"') { $AppName = $Matches[1] }
    if ($text -match '(?m)^LEGACY_NAME\s*=\s*"([^"]+)"') { $LegacyName = $Matches[1] }
    if ($text -match '(?m)^APP_ID\s*=\s*"([^"]+)"') { $AppId = $Matches[1] }
}
$DataDir = Join-Path $env:LOCALAPPDATA $AppName
if (-not (Test-Path $DataDir)) { $DataDir = Join-Path $env:LOCALAPPDATA $LegacyName }   # never opened after the rename

Write-Host ""
Write-Host "  $AppName - Uninstall" -ForegroundColor White
Write-Host ""

# stop a running copy started from this folder
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$Target*.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500

foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    foreach ($n in @("$AppName.lnk", "$AppName Notes.lnk", "$LegacyName.lnk", "$LegacyName Notes.lnk")) {
        $lnk = Join-Path $dir $n
        if (Test-Path $lnk) { Remove-Item $lnk -Force }
    }
}
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"
if (Test-Path $key) { Remove-Item $key -Recurse -Force }
if (Test-Path $Target) { Remove-Item $Target -Recurse -Force }
Write-Host "Program, shortcuts and Apps entry removed." -ForegroundColor Green

if (Test-Path $DataDir) {
    $wipe = $Purge
    if (-not $wipe -and -not $Yes) {
        $a = Read-Host "Also delete packages, notes, tasks, test cases and the Jira token? (Y/N)"
        $wipe = $a -match '^[EeYy]'
    }
    if ($wipe) { Remove-Item $DataDir -Recurse -Force; Write-Host "Data deleted." -ForegroundColor Green }
    else { Write-Host "Your data is kept: $DataDir (reinstalling picks up where you left off)." }
}
Write-Host ""
if (-not $Yes) { Read-Host "Press Enter to close" | Out-Null }
