# Build dynamic, install it for the current user, and make the setup for other PCs.
#   %LOCALAPPDATA%\Programs\dynamic\dynamic.exe  (onedir build: starts in ~1 s, no unpacking)
#   Desktop\Dynamic-Setup\Dynamic-Setup-<ver>.exe  (Inno Setup, Windows 10/11, asks: dynamic only / + icon pack)
#   Desktop\Dynamic-Setup\Portable\               (runs from any folder, no install)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = '.\.venv\Scripts\python.exe'
& $py island.py --selftest
& $py sources.py
& $py island.py --icon assets\dynamic.ico
& $py -c "import comtypes.client; comtypes.client.GetModule('UIAutomationCore.dll')"  # pre-generate UIA bindings
$ver = (& $py -c "import island; print(island.VERSION)").Trim()
$ErrorActionPreference = 'Continue'  # PyInstaller logs to stderr; PS 5.1 would treat that as an error
& $py -m PyInstaller --noconfirm --onedir --noconsole --name dynamic --icon assets\dynamic.ico `
    --collect-submodules winrt --collect-submodules comtypes.gen --add-data 'assets;assets' `
    --exclude-module tkinter island.py 2>&1 | Out-Null
$ErrorActionPreference = 'Stop'
if (-not (Test-Path dist\dynamic\dynamic.exe)) { throw 'build failed, see build\dynamic\warn-dynamic.txt' }

# slim: software OpenGL (widgets paint with the raster engine), Qt translations, unused platform plugins (~28 MB)
$qt = 'dist\dynamic\_internal\PySide6'
Remove-Item "$qt\opengl32sw.dll", "$qt\translations", "$qt\plugins\platforms\qdirect2d.dll",
            "$qt\plugins\platforms\qminimal.dll", "$qt\plugins\platforms\qoffscreen.dll" -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item hook.js dist\dynamic
Copy-Item FileIconPack dist\dynamic -Recurse -Force

# install here
$app = Join-Path $env:LOCALAPPDATA 'Programs\dynamic'
Get-Process dynamic -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 500
if (Test-Path $app) { Remove-Item $app -Recurse -Force }
Copy-Item dist\dynamic $app -Recurse
$sh = New-Object -ComObject WScript.Shell
foreach ($lnk in @("$([Environment]::GetFolderPath('Desktop'))\Dynamic.lnk",
                   "$([Environment]::GetFolderPath('Programs'))\Dynamic.lnk")) {
    $s = $sh.CreateShortcut($lnk); $s.TargetPath = "$app\dynamic.exe"; $s.WorkingDirectory = $app; $s.Save()
}
Start-Process "$app\dynamic.exe"
Write-Host "installed $ver to $app"

# setup + portable for other PCs
$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Dynamic-Setup'
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { Write-Warning 'Inno Setup 6 not found (winget install JRSoftware.InnoSetup); skipping setup'; exit }
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory $out | Out-Null
$env:DYNAMIC_VERSION = $ver
& $iscc /Q "/O$out" installer.iss
if ($LASTEXITCODE) { throw "ISCC failed ($LASTEXITCODE)" }
Copy-Item dist\dynamic "$out\Portable\dynamic" -Recurse
Copy-Item README-setup.txt "$out\README.txt"
Write-Host "setup: $out"
