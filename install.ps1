# Immersa installer: puts everything Immersa needs on this PC. Safe to run again - it only adds what is missing.
# Python 3.12, Git, Node.js LTS, Docker Desktop (+ WSL 2), OpenSSH client, Claude Code, Python packages, firewall rule.
# -Auto: called by the one-click setup (no pause at the end).
param([switch]$Auto)
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath $PSScriptRoot
$Host.UI.RawUI.WindowTitle = 'Immersa - installer'
$reboot = $false
$problems = @()

function Say($t, $c = 'Cyan') { Write-Host $t -ForegroundColor $c }
function Ok($t) { Write-Host "  [ok] $t" -ForegroundColor Green }
function Bad($t) { Write-Host "  [!] $t" -ForegroundColor Yellow; $script:problems += $t }

function Refresh-Path {
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u;$env:USERPROFILE\.local\bin;$env:APPDATA\npm"
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

function Winget-Install($id, $name) {
    if (-not (Has 'winget')) { Bad "winget not found - install '$name' by hand (Microsoft Store: App Installer)"; return }
    Say "  installing $name..." 'Gray'
    winget install -e --id $id --accept-package-agreements --accept-source-agreements --silent --disable-interactivity | Out-Null
    Refresh-Path
}

function Need($cmd, $id, $name, [scriptblock]$test = $null) {
    Refresh-Path
    $have = if ($test) { & $test } else { Has $cmd }
    if (-not $have) { Winget-Install $id $name; $have = if ($test) { & $test } else { Has $cmd } }
    if ($have) { Ok $name } else { Bad "$name was not installed - open a new window and run install.bat again" }
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

Say "`n=== Immersa installer ===`n" 'White'

Say '1. Programs'
$py = { foreach ($v in '3.13', '3.12', '3.11', '3.10') { if (Has 'py') { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { return $true } } }; return $false }
Need 'py' 'Python.Python.3.12' 'Python 3.12' $py
Need 'git' 'Git.Git' 'Git'
Need 'node' 'OpenJS.NodeJS.LTS' 'Node.js LTS (needed for cloud CLIs)'

Say '2. SSH client (deploy to your server)'
if (Has 'ssh') { Ok 'OpenSSH client' }
elseif ($isAdmin) {
    Get-WindowsCapability -Online -Name 'OpenSSH.Client*' | Where-Object State -ne 'Installed' | Add-WindowsCapability -Online | Out-Null
    Refresh-Path
    if (Has 'ssh') { Ok 'OpenSSH client' } else { Bad 'OpenSSH client: Settings > System > Optional features > OpenSSH Client' }
} else { Bad 'OpenSSH client needs admin rights - run install.bat again and click Yes' }

Say '3. Docker (builds and tests containers on this PC)'
wsl --status *> $null
if ($LASTEXITCODE -ne 0) {
    if ($isAdmin) {
        Say '  turning on WSL 2 (Docker needs it)...' 'Gray'
        wsl --install --no-distribution *> $null
        $reboot = $true
    } else { Bad 'WSL 2 needs admin rights - run install.bat again and click Yes' }
}
$dockerExe = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
if ((Has 'docker') -or (Test-Path $dockerExe)) { Ok 'Docker Desktop' }
else {
    Winget-Install 'Docker.DockerDesktop' 'Docker Desktop'
    if ((Has 'docker') -or (Test-Path $dockerExe)) { Ok 'Docker Desktop'; $reboot = $true } else { Bad 'Docker Desktop was not installed: https://www.docker.com/products/docker-desktop/' }
}

Say '4. Claude Code'
Refresh-Path
if (-not (Has 'claude')) {
    Say '  installing Claude Code...' 'Gray'
    try { Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression } catch { }
    Refresh-Path
    if (-not (Has 'claude') -and (Has 'npm')) { npm install -g @anthropic-ai/claude-code | Out-Null; Refresh-Path }
}
$bin = "$env:USERPROFILE\.local\bin"
if ((Test-Path "$bin\claude.exe") -and (([Environment]::GetEnvironmentVariable('Path', 'User')) -notlike "*$bin*")) {
    [Environment]::SetEnvironmentVariable('Path', ([Environment]::GetEnvironmentVariable('Path', 'User')).TrimEnd(';') + ";$bin", 'User')
    Refresh-Path
}
if (Has 'claude') { Ok 'Claude Code' } else { Bad 'Claude Code was not installed: https://docs.claude.com/en/docs/claude-code' }

Say '5. Python packages'
$pyCmd = $null
foreach ($v in '3.13', '3.12', '3.11', '3.10') { if (-not $pyCmd -and (Has 'py')) { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { $pyCmd = @('py', "-$v") } } }
if (-not $pyCmd -and (Has 'python')) { $pyCmd = @('python') }
if ($pyCmd) {
    $pyArgs = @($pyCmd | Select-Object -Skip 1)
    if (-not (Test-Path '.venv\Scripts\python.exe')) { & $pyCmd[0] @pyArgs -m venv .venv }
    & .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check --upgrade pip
    & .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
    if ($LASTEXITCODE -eq 0) { Ok 'Python packages'; (Get-Item requirements.txt).LastWriteTime.Ticks | Set-Content .venv\.installed } else { Bad 'Python packages failed - check your internet and run install.bat again' }
} else { Bad 'Python not found - open a new window and run install.bat again' }
if ((-not (Test-Path '.env')) -and (Test-Path '.env.example')) { Copy-Item .env.example .env }

Say '6. Headset access (Windows firewall, ports 8080 and 8443)'
netsh advfirewall firewall show rule name=Immersa *> $null
if ($LASTEXITCODE -eq 0) { Ok 'Firewall rule' }
elseif ($isAdmin) { netsh advfirewall firewall add rule name=Immersa dir=in action=allow protocol=TCP localport=8080,8443 profile=any | Out-Null; Ok 'Firewall rule' }
else { Bad 'Firewall rule needs admin rights - the headset may not connect' }

Say '7. Sign-ins'
if ((Has 'claude') -and -not (Test-Path "$env:USERPROFILE\.claude\.credentials.json")) {
    Say '  A window with Claude Code opens: sign in with your Claude account (type /login if it does not ask), then close it.' 'Gray'
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', 'title Claude Code sign-in && claude' | Out-Null
} elseif (Has 'claude') { Ok 'Claude Code is signed in' }
Say '  Docker: no sign-in needed. When Docker Desktop opens for the first time, accept the terms and press Skip on the sign-in screen.' 'Gray'

Write-Host ''
if ($problems.Count) { Say "Done with $($problems.Count) problem(s):" 'Yellow'; $problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow } }
else { Say 'Everything is installed.' 'Green' }
if ($reboot) { Say 'Restart the computer once (WSL / Docker were just installed), then run start.bat.' 'Yellow' }
else { Say 'Now run start.bat.' 'Green' }
if (-not $Auto) { Read-Host "`nPress Enter to close" }
if ($reboot) { exit 3010 }
