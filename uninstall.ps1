# Immersa uninstaller. Removes Immersa and ONLY what the Immersa installer added to this PC.
# Anything that was already on your computer before Immersa (Python, Git, Node.js, Docker, Claude Code ...) is left alone.
# Your own projects (the code folders Immersa created for you) and your servers are never deleted.
# -Yes: do not ask for confirmation.
param([switch]$Yes, [string]$AppDir = '', [string]$UserHome = '', [switch]$Relocated, [switch]$Exe, [switch]$KeepData)
$ErrorActionPreference = 'Continue'
$Host.UI.RawUI.WindowTitle = 'Immersa - uninstaller'

function Say($t, $c = 'Cyan') { Write-Host $t -ForegroundColor $c }
function Done($t) { Write-Host "  [removed] $t" -ForegroundColor Green }
function Kept($t) { Write-Host "  [kept]    $t" -ForegroundColor Gray }
function Warn($t) { Write-Host "  [!] $t" -ForegroundColor Yellow }
function Pause-End { if (-not $Yes) { Read-Host "`nPress Enter to close" | Out-Null } }

if (-not $AppDir) { $AppDir = $PSScriptRoot }
if (-not $UserHome) { $UserHome = $env:USERPROFILE }
$AppDir = $AppDir.Trim('"').TrimEnd('\')

# --- 1. Safety: this must really be an Immersa folder (never delete anything else) ---
# -Exe: called by the Immersa-Setup uninstaller. AppDir is then the data folder %LOCALAPPDATA%\Immersa (the program files in
# Program Files are removed by the uninstaller itself); -KeepData keeps chats/keys/settings and removes only the prerequisites.
if ($Exe) { $AppDir = Join-Path $env:LOCALAPPDATA 'Immersa' }
$looksRight = if ($Exe) { (Split-Path $AppDir -Leaf) -ieq 'Immersa' } else { (Test-Path (Join-Path $AppDir 'launcher.py')) -and (Test-Path (Join-Path $AppDir 'install.ps1')) -and (Test-Path (Join-Path $AppDir 'services')) }
$tooBroad = ($AppDir.Length -le 3) -or ($AppDir -ieq $UserHome) -or ($AppDir -ieq [Environment]::GetFolderPath('Desktop')) -or ($AppDir -ieq [Environment]::GetFolderPath('MyDocuments'))
if (-not $looksRight -or $tooBroad) {
    Say "`n[!] '$AppDir' does not look like an Immersa folder. Nothing was changed." 'Red'
    Pause-End; exit 1
}

# --- 2. Restart from a copy in %TEMP% with admin rights (the script cannot delete the folder it is running from) ---
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $Relocated -or -not $isAdmin) {
    $tmp = Join-Path $env:TEMP 'immersa-uninstall.ps1'
    if ($PSCommandPath -ine $tmp) { Copy-Item -LiteralPath $PSCommandPath -Destination $tmp -Force }
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$tmp`"", '-AppDir', "`"$AppDir`"", '-UserHome', "`"$UserHome`"", '-Relocated')
    if ($Yes) { $a += '-Yes' }
    if ($Exe) { $a += '-Exe' }
    if ($KeepData) { $a += '-KeepData' }
    if ($isAdmin) { Start-Process -FilePath 'powershell.exe' -Wait -ArgumentList $a }
    else { Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -ArgumentList $a }
    exit
}

# --- 3. What the installer recorded ---
$rec = $null
$recFile = Join-Path $AppDir '.immersa-install.json'
if (Test-Path $recFile) { try { $rec = Get-Content $recFile -Raw | ConvertFrom-Json } catch { $rec = $null } }
$winget = @(); if ($rec) { $winget = @($rec.winget | Where-Object { $_ }) }
$names = @{ 'Python.Python.3.12' = 'Python 3.12'; 'Git.Git' = 'Git'; 'OpenJS.NodeJS.LTS' = 'Node.js'; 'Docker.DockerDesktop' = 'Docker Desktop' }
# programs the installer downloaded directly (no winget on that PC): found in the Windows uninstall list
$direct = @(); if ($rec -and ($rec.PSObject.Properties.Name -contains 'direct')) { $direct = @($rec.direct | Where-Object { $_ }) }
$dName = @{ git = 'Git'; node = 'Node.js'; python = 'Python 3.12'; docker = 'Docker Desktop' }
$dMatch = @{ git = '^Git(\s|$)'; node = '^Node\.js'; python = '^Python 3\.12'; docker = '^Docker Desktop' }
$dArgs = @{ git = '/VERYSILENT /NORESTART'; python = '/quiet'; docker = '--quiet' }
function Uninstall-Direct($key) {
    $roots = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    $e = Get-ItemProperty $roots -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match $dMatch[$key] } | Select-Object -First 1
    if (-not $e) { return $false }
    if ($key -eq 'docker') { Get-Process -Name 'Docker Desktop', 'com.docker.backend', 'com.docker.proxy' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue }
    $cmd = $e.QuietUninstallString
    if (-not $cmd) {
        $u = $e.UninstallString
        if ($u -match 'msiexec') { $cmd = ($u -replace '/I', '/X') + ' /qn /norestart' } else { $cmd = "$u $($dArgs[$key])" }
    }
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$cmd`"" -Wait -PassThru -WindowStyle Hidden
    return ($p.ExitCode -eq 0 -or $p.ExitCode -eq 3010)
}

# Where the user's own projects live (shown, never deleted)
$projRoot = ''
$py = if ($Exe) { Join-Path ${env:ProgramFiles} 'Immersa\Immersa.exe' } else { Join-Path $AppDir '.venv\Scripts\python.exe' }
$db = Join-Path $AppDir 'data\vrsb.db'
if ((Test-Path $py) -and (Test-Path $db) -and -not $Exe) {
    $q = Join-Path $env:TEMP 'immersa-root.py'
    "import sqlite3, json, sys`nr = sqlite3.connect(sys.argv[1]).execute(""SELECT value FROM settings WHERE key='projectsRoot'"").fetchone()`nprint(json.loads(r[0]) if r else '')" | Set-Content -Path $q -Encoding ASCII
    try { $projRoot = (& $py $q $db 2>$null | Select-Object -First 1) } catch { }
    Remove-Item $q -Force -ErrorAction SilentlyContinue
}
if (-not $projRoot) { $projRoot = Join-Path $UserHome 'Projects' }

# --- 4. Show the plan and ask ---
Say "`n=== Immersa uninstaller ===`n" 'White'
Say 'Will be REMOVED:' 'White'
Write-Host "  - Immersa itself: $AppDir (program, private Python environment .venv, chats, saved keys and settings)"
Write-Host '  - the "Immersa" desktop shortcut and the Windows firewall rule "Immersa"'
if ($rec) {
    foreach ($id in $winget) { $n = if ($names[$id]) { $names[$id] } else { $id }; Write-Host "  - $n (it was installed by the Immersa installer)" }
    foreach ($k in $direct) { if ($dName[$k]) { Write-Host "  - $($dName[$k]) (it was installed by the Immersa installer)" } }
    if ($rec.claude) { $extra = if (-not $rec.claudeDirExisted) { ' and its sign-in' } else { '' }; Write-Host ('  - Claude Code (installed by the Immersa installer)' + $extra) }
    if ($rec.openssh) { Write-Host '  - OpenSSH client (added by the Immersa installer)' }
    if ($rec.wsl) { Write-Host '  - WSL 2 (added by the Immersa installer)' }
    if (@($rec.pathAdded).Count) { Write-Host '  - the PATH entry the installer added' }
} else {
    Write-Host '  (no install record found - Immersa was installed before records existed)' -ForegroundColor Yellow
}
Say "`nWill NOT be touched:" 'White'
Write-Host "  - your projects: $projRoot"
Write-Host '  - your servers and everything running on them'
Write-Host '  - every program that was on this PC before Immersa'
if (-not $rec) { Write-Host '  - Python, Git, Node.js, Docker, Claude Code (cannot tell whether Immersa added them - remove them in Settings > Apps if you want)' }
Write-Host ''
if (-not $Yes) {
    $ans = Read-Host 'Type YES to uninstall'
    if ($ans -ne 'YES') { Say 'Cancelled. Nothing was changed.' 'Yellow'; Pause-End; exit 0 }
}

# --- 5. Stop Immersa ---
Say "`nStopping Immersa..." 'Cyan'
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -notlike '*immersa-uninstall.ps1*' -and
    ($_.ExecutablePath -like "$AppDir\*" -or $_.CommandLine -like "*$AppDir\*")
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($Exe) { Get-Process -Name Immersa -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

# --- 6. Programs the installer added ---
if ($rec) {
    if ($winget.Count -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Say 'Removing programs the installer added...' 'Cyan'
        [array]::Reverse($winget)
        foreach ($id in $winget) {
            $n = if ($names[$id]) { $names[$id] } else { $id }
            if ($id -eq 'Docker.DockerDesktop') { Get-Process -Name 'Docker Desktop', 'com.docker.backend', 'com.docker.proxy' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue }
            winget uninstall -e --id $id --silent --disable-interactivity 2>&1 | Out-Null
            if ($LASTEXITCODE -eq 0) { Done $n } else { Warn "$n could not be removed automatically - remove it in Settings > Apps" }
        }
    } elseif ($winget.Count) { Warn ('winget was not found - remove these in Settings > Apps: ' + ($winget -join ', ')) }

    if ($direct.Count) {
        [array]::Reverse($direct)
        foreach ($k in $direct) {
            if (-not $dName[$k]) { continue }
            if (Uninstall-Direct $k) { Done $dName[$k] } else { Warn "$($dName[$k]) could not be removed automatically - remove it in Settings > Apps" }
        }
    }

    if ($rec.claude) {
        if ($rec.claudeViaNpm -and (Get-Command npm -ErrorAction SilentlyContinue)) { npm uninstall -g '@anthropic-ai/claude-code' 2>&1 | Out-Null }
        Remove-Item -LiteralPath (Join-Path $UserHome '.local\bin\claude.exe') -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath (Join-Path $UserHome '.local\share\claude') -Recurse -Force -ErrorAction SilentlyContinue
        if (-not $rec.claudeDirExisted) {
            Remove-Item -LiteralPath (Join-Path $UserHome '.claude') -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath (Join-Path $UserHome '.claude.json') -Force -ErrorAction SilentlyContinue
        } else { Kept 'your Claude Code settings (.claude existed before Immersa)' }
        Done 'Claude Code'
    }
    foreach ($p in @($rec.pathAdded | Where-Object { $_ })) {
        $cur = [Environment]::GetEnvironmentVariable('Path', 'User')
        if ($cur) {
            $new = (($cur -split ';') | Where-Object { $_ -and ($_.TrimEnd('\') -ine $p.TrimEnd('\')) }) -join ';'
            [Environment]::SetEnvironmentVariable('Path', $new, 'User')
        }
    }
    if ($rec.openssh) {
        Get-WindowsCapability -Online -Name 'OpenSSH.Client*' -ErrorAction SilentlyContinue | Where-Object State -eq 'Installed' | Remove-WindowsCapability -Online -ErrorAction SilentlyContinue | Out-Null
        Done 'OpenSSH client'
    }
    if ($rec.wsl) { wsl --uninstall *> $null; Done 'WSL 2 (a restart may be needed to finish)' }
}

# --- 7. Firewall rule and shortcuts ---
netsh advfirewall firewall delete rule name=Immersa *> $null
if ($LASTEXITCODE -eq 0) { Done 'Firewall rule' }
$shell = New-Object -ComObject WScript.Shell
foreach ($d in @([Environment]::GetFolderPath('Desktop'), (Join-Path $UserHome 'Desktop'), [Environment]::GetFolderPath('CommonDesktopDirectory'))) {
    $f = Join-Path $d 'Immersa.lnk'
    if (Test-Path $f) {
        try { $t = $shell.CreateShortcut($f).TargetPath } catch { $t = '' }
        if ($t -like "$AppDir\*") { Remove-Item $f -Force -ErrorAction SilentlyContinue; Done "Desktop shortcut ($d)" }
    }
}

# --- 8. The Immersa folder itself (last) ---
Set-Location -LiteralPath $env:TEMP
if ($KeepData) { Kept "your chats, keys and settings: $AppDir" } else {
cmd /c "rmdir /s /q `"$AppDir`"" 2>$null
if (Test-Path $AppDir) { Start-Sleep -Seconds 3; cmd /c "rmdir /s /q `"$AppDir`"" 2>$null }
if (Test-Path $AppDir) { Warn "Some files in $AppDir are still in use - restart the PC and delete the folder by hand." } else { Done "Immersa folder ($AppDir)" }
}

Say "`nImmersa is uninstalled." 'Green'
Kept "your projects: $projRoot"
Say 'Open a new terminal window so the changes to PATH take effect. Restart the PC if Windows asks for it.' 'Gray'
Pause-End
Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -ArgumentList '/c', "timeout /t 3 >nul & del /f /q `"$PSCommandPath`""
