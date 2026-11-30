# Install / update (per user, no admin).
# Copies the app to %LOCALAPPDATA%\Programs\<APP_NAME>, prepares Python packages, adds Desktop and
# Start Menu shortcuts with the app icon and registers it under Windows "Apps" so it can be removed
# like any other program. User data is never touched here: the app itself moves %LOCALAPPDATA%\<LEGACY_NAME>
# to %LOCALAPPDATA%\<APP_NAME> on its first start (one rename, nothing copied). The old program folder
# (%LOCALAPPDATA%\Programs\<LEGACY_NAME>) and its shortcuts are removed when the old version is not open.
# APP_NAME, LEGACY_NAME and APP_ID are read from preflight\__init__.py; the entry file is <APP_NAME>.pyw.
# Setup.cmd runs this file as a script block (immune to execution policy) and passes -Source.
param([string]$Source, [string]$InstallDir, [switch]$NoShortcut, [switch]$NoRegister, [switch]$NoLaunch)

$ErrorActionPreference = "Stop"
if (-not $Source) { $Source = Split-Path -Parent $PSScriptRoot }
$Source = (Resolve-Path $Source).Path
$init = Get-Content -Raw -Encoding UTF8 (Join-Path $Source "preflight\__init__.py")
function Get-InitValue($name, $default) {
    if ($init -match "(?m)^$name\s*=\s*`"([^`"]+)`"") { return $Matches[1] }
    return $default
}
$AppName = Get-InitValue "APP_NAME" "Radar"
$LegacyName = Get-InitValue "LEGACY_NAME" ""
$AppId = Get-InitValue "APP_ID" "preflight-desk"   # taskbar icon grouping + "is it running" check
if (-not $InstallDir) { $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\$AppName" }
$OldInstallDir = if ($LegacyName) { Join-Path $env:LOCALAPPDATA "Programs\$LegacyName" } else { "" }

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
Write-Host ""
Write-Host "  $AppName - Setup" -ForegroundColor White
Write-Host ""

# ---- a running copy keeps old code in memory; tell the user to reopen it afterwards
$running = $false
foreach ($port in 5180..5189) {
    try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/health" -TimeoutSec 1
        if ($r.app -eq $AppId) { $running = $true }
    } catch {}
}

# ---- python
function Find-Python {
    $probe = "import sys;print(sys.executable if sys.version_info>=(3,10) else '')"
    foreach ($launcher in @("py", "python")) {
        if (-not (Get-Command $launcher -ErrorAction SilentlyContinue)) { continue }
        try {
            if ($launcher -eq "py") { $exe = & py -3 -c $probe 2>$null } else { $exe = & python -c $probe 2>$null }
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe.Trim())) { return $exe.Trim() }
        } catch {}
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host "Python 3.10+ not found. Install it from https://www.python.org/downloads/ (with Add to PATH ticked)." -ForegroundColor Red
    exit 1
}
Step "Python: $py"

# ---- copy the app (the .venv of the installed copy is kept between updates)
if ($Source.TrimEnd('\') -ine $InstallDir.TrimEnd('\')) {
    Step "Copying the app: $InstallDir"
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    $null = & robocopy $Source $InstallDir /MIR /NFL /NDL /NJH /NJS /NP `
        /XD .venv .git .claude .test-tmp .demo-home* __pycache__ tests `
        /XF *.pyc .icon-preview.png
    if ($LASTEXITCODE -ge 8) { throw "Could not copy the files (robocopy $LASTEXITCODE)" }
}

# ---- python packages
$venvPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Step "Creating the virtual environment"
    & $py -m venv (Join-Path $InstallDir ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Could not create the venv" }
}
Step "Installing packages"
& $venvPy -m pip install --disable-pip-version-check --no-cache-dir -q -r (Join-Path $InstallDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

$ico = Join-Path $InstallDir "web\assets\app.ico"
if (-not (Test-Path $ico)) { & $venvPy (Join-Path $InstallDir "tools\make_icon.py") | Out-Null }
$pythonw = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
$entry = Join-Path $InstallDir "$AppName.pyw"

# ---- shortcuts (Desktop + Start Menu) carrying the AppUserModelID
if (-not $NoShortcut) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class PfShortcut {
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit)]
    struct PropVariant {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr p;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore {
        void GetCount(out uint c);
        void GetAt(uint i, out PropertyKey k);
        void GetValue(ref PropertyKey k, out PropVariant v);
        void SetValue(ref PropertyKey k, ref PropVariant v);
        void Commit();
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr bind, int flags, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);

    public static void SetAppId(string lnk, string appId) {
        Guid iid = typeof(IPropertyStore).GUID;
        IPropertyStore store;
        SHGetPropertyStoreFromParsingName(lnk, IntPtr.Zero, 2, ref iid, out store);
        var key = new PropertyKey { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
        var val = new PropVariant { vt = 31, p = Marshal.StringToCoTaskMemUni(appId) };
        try { store.SetValue(ref key, ref val); store.Commit(); }
        finally { Marshal.FreeCoTaskMem(val.p); Marshal.ReleaseComObject(store); }
    }
}
'@
    $shell = New-Object -ComObject WScript.Shell
    foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
        if ($LegacyName) {
            $old = Join-Path $dir "$LegacyName.lnk"   # name before the rename
            if (Test-Path $old) { Remove-Item $old -Force }
        }
        $lnkPath = Join-Path $dir "$AppName.lnk"
        $lnk = $shell.CreateShortcut($lnkPath)
        $lnk.TargetPath = $pythonw
        $lnk.Arguments = "`"$entry`""
        $lnk.WorkingDirectory = $InstallDir
        $lnk.IconLocation = "$ico,0"
        $lnk.Description = "$AppName - analyst desk"
        $lnk.Save()
        try { [PfShortcut]::SetAppId($lnkPath, $AppId) } catch { Write-Host "WARNING: could not set the shortcut id: $_" -ForegroundColor Yellow }
    }
    # "<APP_NAME> Notes": same app, opens straight on the notes screen (no second process if already open)
    if ($LegacyName) {
        $oldNotes = Join-Path ([Environment]::GetFolderPath("Programs")) "$LegacyName Notes.lnk"
        if (Test-Path $oldNotes) { Remove-Item $oldNotes -Force }
    }
    $notesIco = Join-Path $InstallDir "web\assets\notes.ico"
    if (-not (Test-Path $notesIco)) { $notesIco = $ico }
    $lnkPath = Join-Path ([Environment]::GetFolderPath("Programs")) "$AppName Notes.lnk"
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = "`"$entry`" --view=notes"
    $lnk.WorkingDirectory = $InstallDir
    $lnk.IconLocation = "$notesIco,0"
    $lnk.Description = "$AppName - Notes"
    $lnk.Save()
    try { [PfShortcut]::SetAppId($lnkPath, $AppId) } catch {}
    Step "Shortcuts created: Desktop + Start menu ($AppName, $AppName Notes)"
}

# ---- Windows "Apps" entry (HKCU)
if (-not $NoRegister) {
    $version = "?"
    $m = Select-String -Path (Join-Path $InstallDir "preflight\__init__.py") -Pattern '^VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { $version = $m.Matches[0].Groups[1].Value }
    $uninstaller = (Join-Path $InstallDir "tools\uninstall.ps1") -replace "'", "''"
    $qDir = $InstallDir -replace "'", "''"
    $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"
    New-Item -Path $key -Force | Out-Null
    $cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command `"& ([ScriptBlock]::Create([IO.File]::ReadAllText('$uninstaller'))) -Target '$qDir'`""
    $values = @{ DisplayName = $AppName; DisplayVersion = $version; Publisher = $AppName; DisplayIcon = $ico
                 InstallLocation = $InstallDir; UninstallString = $cmd }
    foreach ($k in $values.Keys) { Set-ItemProperty -Path $key -Name $k -Value $values[$k] }
    Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
    Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
    Step "Added to the Windows Apps list ($AppName $version)"
}

# ---- the old program folder (before the rename); your data is not in it
if ($OldInstallDir -and (Test-Path $OldInstallDir) -and ($OldInstallDir.TrimEnd('\') -ine $InstallDir.TrimEnd('\')) -and ($OldInstallDir.TrimEnd('\') -ine $Source.TrimEnd('\'))) {
    if ($running) {
        Write-Host "The old program folder stays until $LegacyName is closed; run Setup.cmd once more afterwards to tidy it up: $OldInstallDir" -ForegroundColor Yellow
    } else {
        try { Remove-Item $OldInstallDir -Recurse -Force; Step "Old program folder removed: $OldInstallDir" }
        catch { Write-Host "Could not remove the old program folder (it can be deleted by hand): $OldInstallDir" -ForegroundColor Yellow }
    }
}

Write-Host ""
Write-Host "Setup complete. Open $AppName from the Start menu or the desktop shortcut." -ForegroundColor Green
if ($running) { Write-Host "$AppName is open right now: close and reopen it to get the new version." -ForegroundColor Yellow }
Write-Host ""

if (-not $NoLaunch -and -not $running) { Start-Process -FilePath $pythonw -ArgumentList "`"$entry`"" -WorkingDirectory $InstallDir }
