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
    Say '1/4  Installing Git...'
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
    $ProgressPreference = 'SilentlyContinue'
    if (Has 'winget') {
        winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements --silent --disable-interactivity | Out-Null
        Refresh-Path
    }
    if (-not (Has 'git')) {
        # no winget (older Windows 10, work PCs): download the official Git for Windows installer, check its signature, install silently
        $arm = ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') -or ($env:PROCESSOR_ARCHITEW6432 -eq 'ARM64')
        $urls = @()
        try {
            $rel = Invoke-RestMethod 'https://api.github.com/repos/git-for-windows/git/releases/latest' -UseBasicParsing -TimeoutSec 30 -Headers @{ 'User-Agent' = 'Immersa-setup' }
            $pat = if ($arm) { '^Git-[\d.]+-arm64\.exe$' } else { '^Git-[\d.]+-64-bit\.exe$' }
            $urls += @($rel.assets | Where-Object { $_.name -match $pat } | ForEach-Object { $_.browser_download_url })
        } catch { }
        $urls += $(if ($arm) { 'https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-arm64.exe' } else { 'https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-64-bit.exe' })
        $f = Join-Path $env:TEMP 'immersa-git.exe'
        foreach ($u in $urls) {
            if (Test-Path $f) { break }
            try { Invoke-WebRequest -Uri $u -OutFile $f -UseBasicParsing -TimeoutSec 900 } catch { Remove-Item $f -Force -ErrorAction SilentlyContinue }
        }
        if ((Test-Path $f) -and ((Get-AuthenticodeSignature -LiteralPath $f).Status -eq 'Valid')) {
            # the installer needs admin rights for Program Files: one normal Windows prompt
            Start-Process -FilePath $f -Verb RunAs -Wait -ArgumentList '/VERYSILENT', '/NORESTART', '/NOCANCEL', '/SP-'
        }
        Remove-Item $f -Force -ErrorAction SilentlyContinue
        Refresh-Path
    }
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
