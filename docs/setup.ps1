# Immersa one-click setup: gets Git, downloads Immersa, installs everything it needs, adds a desktop shortcut and starts it.
# Run:  powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/Drag-GameStudio/immersa/main/docs/setup.ps1 | iex"
# Safe to run again: it updates the existing copy and only installs what is missing.
$ErrorActionPreference = 'Stop'
$Repo = 'https://github.com/Drag-GameStudio/immersa.git'
$Dir = Join-Path $env:USERPROFILE 'Immersa'
$Host.UI.RawUI.WindowTitle = 'Immersa - setup'

function Say($t, $c = 'Cyan') { Write-Host $t -ForegroundColor $c }
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path { $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') }
function Fail($t) { Say "`n[!] $t" 'Red'; Read-Host 'Press Enter to close'; exit 1 }

Say "`n  [ i ]  Immersa setup`n" 'White'
Say "  Folder: $Dir`n" 'Gray'

# 1. Git (needed to download and update Immersa)
Refresh-Path
if (-not (Has 'git')) {
    if (-not (Has 'winget')) { Fail 'winget is missing. Install "App Installer" from the Microsoft Store, then run this again.' }
    Say '1/4  Installing Git...'
    winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements --silent --disable-interactivity | Out-Null
    Refresh-Path
    if (-not (Has 'git')) { Fail 'Git did not install. Install it from https://git-scm.com and run this again.' }
} else { Say '1/4  Git is ready' 'Green' }

# 2. Download or update Immersa
try {
    if (Test-Path (Join-Path $Dir '.git')) {
        Say '2/4  Updating Immersa...'
        git -C $Dir pull --ff-only 2>&1 | Out-Host
    } else {
        if ((Test-Path $Dir) -and (Get-ChildItem $Dir -Force | Select-Object -First 1)) { Fail "$Dir already exists and is not an Immersa copy. Rename or remove it, then run this again." }
        Say '2/4  Downloading Immersa...'
        git clone --depth 1 $Repo $Dir 2>&1 | Out-Host
    }
} catch { }
if (-not (Test-Path (Join-Path $Dir 'install.ps1'))) { Fail 'Could not download Immersa. Check your internet connection and try again.' }

# 3. Everything Immersa needs (Python, Docker, Claude Code, ...) - asks for admin rights once
Say '3/4  Installing what Immersa needs - click "Yes" in the Windows prompt. This can take a few minutes.'
$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$Dir\install.ps1`"", '-Auto'
$reboot = $p.ExitCode -eq 3010

# 4. Desktop shortcut
try {
    $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Immersa.lnk'))
    $lnk.TargetPath = Join-Path $Dir 'start.bat'
    $lnk.WorkingDirectory = $Dir
    if (Test-Path "$Dir\docs\immersa.ico") { $lnk.IconLocation = "$Dir\docs\immersa.ico" }
    $lnk.Description = 'Immersa - vibe coding you actually understand'
    $lnk.Save()
    Say '4/4  Desktop shortcut "Immersa" created' 'Green'
} catch { Say '4/4  Could not create a desktop shortcut - start Immersa with start.bat in the folder' 'Yellow' }

if ($reboot) {
    Say "`nRestart the computer once (Docker was just installed), then open Immersa from the desktop shortcut." 'Yellow'
    Read-Host 'Press Enter to close'
    exit 0
}
Say "`nStarting Immersa..." 'Green'
Start-Process -FilePath (Join-Path $Dir 'start.bat') -WorkingDirectory $Dir
