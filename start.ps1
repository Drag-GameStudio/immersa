# Immersa starter: starts Docker Desktop, checks Claude Code, starts all services and opens the app in the browser.
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath $PSScriptRoot
$Host.UI.RawUI.WindowTitle = 'Immersa'

function Say($t, $c = 'Cyan') { Write-Host $t -ForegroundColor $c }
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
# The private environment remembers the full path of the Python it was made with: after the folder was moved to another PC (or that Python was removed) the file is there but does not start.
# Docker Desktop is installed for all users (Program Files) or for one user (AppData\Local\Programs\DockerDesktop).
function Docker-Desktop { foreach ($p in "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\Docker\Docker\Docker Desktop.exe") { if (Test-Path $p) { return $p } } }
function Test-Venv { if (-not (Test-Path '.venv\Scripts\python.exe')) { return $false }; $ErrorActionPreference = 'Continue'; & .venv\Scripts\python.exe -c 'import sys' *> $null; return ($LASTEXITCODE -eq 0) }
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') + ";$env:USERPROFILE\.local\bin;$env:APPDATA\npm"

# 1. Not installed yet (or the folder came from another PC) -> run the installer first
if (-not (Test-Venv)) {
    Say 'Immersa is not installed yet - starting the installer...' 'Yellow'
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\install.ps1`""
    if (-not (Test-Venv)) { Say 'Installation did not finish. Run install.bat.' 'Red'; Read-Host 'Press Enter'; exit 1 }
}

# 2. Python packages changed since the last install -> update them (fast, only when needed)
$stamp = (Get-Item requirements.txt).LastWriteTime.Ticks
if (-not (Test-Path .venv\.installed) -or (Get-Content .venv\.installed) -ne "$stamp") {
    Say 'Updating Python packages...' 'Gray'
    & .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
    if ($LASTEXITCODE -eq 0) { "$stamp" | Set-Content .venv\.installed }
}

# 3. Docker Desktop: start it if it is not running (Immersa keeps working without it - only local container builds need it)
$desk = Docker-Desktop
if ($desk) { $env:Path += ';' + (Join-Path (Split-Path $desk) 'resources\bin') }  # docker.exe is there even when the PATH does not know it
if ((Has 'docker') -or $desk) {
    docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        $exe = $desk
        if ($exe) {
            Say 'Starting Docker Desktop...' 'Gray'
            Start-Process -FilePath $exe -WindowStyle Minimized
            $t = 0
            do { Start-Sleep 3; $t += 3; docker info *> $null } while ($LASTEXITCODE -ne 0 -and $t -lt 120)
            if ($LASTEXITCODE -eq 0) { Say '  Docker is ready' 'Green' } else { Say '  Docker is still starting - Immersa will pick it up when it is ready' 'Yellow' }
        }
    } else { Say 'Docker is running' 'Green' }
} else { Say '[!] Docker not found - local container builds are off. Run install.bat to add it.' 'Yellow' }

# 4. Claude Code
if (-not (Has 'claude')) { Say '[!] Claude Code not found - run install.bat' 'Yellow' }
elseif (-not (Test-Path "$env:USERPROFILE\.claude\.credentials.json")) {
    Say '[!] Claude Code is not signed in - a window opens: sign in, then close it.' 'Yellow'
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', 'title Claude Code sign-in && claude' | Out-Null
} else { Say 'Claude Code is ready' 'Green' }

# 5. Open the app in the browser as soon as it answers
Start-Job -ScriptBlock {
    for ($i = 0; $i -lt 90; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://localhost:8080/pc | Out-Null; Start-Process http://localhost:8080/pc; return } catch { Start-Sleep 1 }
    }
} | Out-Null

# 6. All services (the window must stay open)
& .venv\Scripts\python.exe launcher.py
Read-Host 'Immersa stopped. Press Enter to close'
