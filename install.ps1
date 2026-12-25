# Immersa installer: puts everything Immersa needs on this PC. Safe to run again - it only adds what is missing.
# Python 3.12, Git, Node.js LTS, Docker Desktop (+ WSL 2), OpenSSH client, Claude Code, Python packages, firewall rule.
# -Auto: called by the one-click setup (no pause at the end).
# It writes .immersa-install.json: only what THIS installer added to the PC. uninstall.bat removes exactly that and nothing that was already there.
param([switch]$Auto, [switch]$Exe)
$ErrorActionPreference = 'Continue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
$ProgressPreference = 'SilentlyContinue'   # downloads are much faster without the progress bar
$arm = ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') -or ($env:PROCESSOR_ARCHITEW6432 -eq 'ARM64')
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
# The private environment remembers the full path of the Python it was made with: after the folder was moved to another PC (or that Python was removed) the file is there but does not start.
# Docker Desktop is installed for all users (Program Files) or for one user (AppData\Local\Programs\DockerDesktop).
function Docker-Desktop { foreach ($p in "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\Docker\Docker\Docker Desktop.exe") { if (Test-Path $p) { return $p } } }
function Test-Venv { if (-not (Test-Path '.venv\Scripts\python.exe')) { return $false }; $ErrorActionPreference = 'Continue'; & .venv\Scripts\python.exe -c 'import sys' *> $null; return ($LASTEXITCODE -eq 0) }

# ---- record of what this installer adds (for uninstall.bat) ----
# -Exe: called by the Windows installer (Immersa-Setup.exe). The program has its own Python inside, so Python and pip are skipped;
# the install record lives next to the user data in %LOCALAPPDATA%\Immersa.
$DataHome = if ($Exe) { Join-Path $env:LOCALAPPDATA 'Immersa' } else { $PSScriptRoot }
if (-not (Test-Path $DataHome)) { New-Item -ItemType Directory -Path $DataHome -Force | Out-Null }
$Manifest = Join-Path $DataHome '.immersa-install.json'
$rec = $null
if (Test-Path $Manifest) { try { $rec = Get-Content $Manifest -Raw | ConvertFrom-Json } catch { $rec = $null } }
if (-not $rec) {
    $rec = [pscustomobject]@{
        version = 1; created = (Get-Date).ToString('s'); winget = @(); direct = @(); pathAdded = @()
        claude = $false; claudeViaNpm = $false; claudeDirExisted = (Test-Path "$env:USERPROFILE\.claude")
        openssh = $false; wsl = $false; firewall = $false
    }
}
function Rec-Add($list, $v) { if (-not ($rec.PSObject.Properties.Name -contains $list)) { $rec | Add-Member -NotePropertyName $list -NotePropertyValue @() }; $rec.$list = @(@($rec.$list) + $v | Where-Object { $_ } | Select-Object -Unique) }
function Rec-Save { try { $rec | ConvertTo-Json -Depth 4 | Set-Content -Path $Manifest -Encoding UTF8 } catch { } }

function Winget-Install($id, $name) {
    # returns $false when winget is not there (older Windows 10, LTSC, some work PCs) - the caller then downloads the installer directly
    if (-not (Has 'winget')) { return $false }
    Say "  installing $name (winget)..." 'Gray'
    winget install -e --id $id --accept-package-agreements --accept-source-agreements --silent --disable-interactivity | Out-Null
    Refresh-Path
    return $true
}

function Get-File($urls, $name) {
    # tries every address (3 attempts each); returns the local path or $null
    $out = Join-Path $env:TEMP "immersa-$name"
    foreach ($u in @($urls)) {
        for ($i = 1; $i -le 3; $i++) {
            try {
                Invoke-WebRequest -Uri $u -OutFile $out -UseBasicParsing -TimeoutSec 900 -Headers @{ 'User-Agent' = 'Immersa-installer' }
                if ((Get-Item -LiteralPath $out).Length -gt 100KB) { return $out }
            } catch { Start-Sleep -Seconds (2 * $i) }
        }
    }
    return $null
}
function Is-Signed($file) { try { (Get-AuthenticodeSignature -LiteralPath $file).Status -eq 'Valid' } catch { $false } }

function Latest-Asset($repo, $pattern) {
    try {
        $rel = Invoke-RestMethod "https://api.github.com/repos/$repo/releases/latest" -UseBasicParsing -TimeoutSec 30 -Headers @{ 'User-Agent' = 'Immersa-installer' }
        return @($rel.assets | Where-Object { $_.name -match $pattern } | ForEach-Object { $_.browser_download_url })
    } catch { return @() }
}

# Downloads the official installer, checks that it is digitally signed by a trusted publisher, installs it silently.
function Direct-Install($key) {
    $a = if ($arm) { 'arm64' } else { 'x64' }
    $urls = @(); $sw = @(); $ext = 'exe'
    switch ($key) {
        'git' {
            $urls += Latest-Asset 'git-for-windows/git' $(if ($arm) { '^Git-[\d.]+-arm64\.exe$' } else { '^Git-[\d.]+-64-bit\.exe$' })
            $urls += $(if ($arm) { 'https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-arm64.exe' } else { 'https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/Git-2.47.1-64-bit.exe' })
            $sw = @('/VERYSILENT', '/NORESTART', '/NOCANCEL', '/SP-')
        }
        'node' {
            $ver = 'v22.12.0'
            try { $ver = ((Invoke-RestMethod 'https://nodejs.org/dist/index.json' -UseBasicParsing -TimeoutSec 30) | Where-Object { $_.lts } | Select-Object -First 1).version } catch { }
            $urls = @("https://nodejs.org/dist/$ver/node-$ver-$a.msi", "https://nodejs.org/dist/v22.12.0/node-v22.12.0-$a.msi")
            $ext = 'msi'
        }
        'python' {
            $urls = @($(if ($arm) { 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-arm64.exe' } else { 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' }))
            $sw = @('/quiet', 'InstallAllUsers=1', 'PrependPath=1', 'Include_launcher=1', 'Include_test=0')
        }
        'docker' {
            $urls = @("https://desktop.docker.com/win/main/$(if ($arm) { 'arm64' } else { 'amd64' })/Docker%20Desktop%20Installer.exe")
            $sw = @('install', '--quiet', '--accept-license', '--backend=wsl-2')
            Say '  downloading Docker Desktop (about 600 MB, this can take a while)...' 'Gray'
        }
        'webview2' {
            $urls = @('https://go.microsoft.com/fwlink/p/?LinkId=2124703')
            $sw = @('/silent', '/install')
        }
        default { return $false }
    }
    $file = Get-File $urls "$key.$ext"
    if (-not $file) { return $false }
    if (-not (Is-Signed $file)) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue; return $false }
    if ($ext -eq 'msi') { Start-Process -FilePath 'msiexec.exe' -ArgumentList @('/i', "`"$file`"", '/qn', '/norestart') -Wait | Out-Null }
    else { Start-Process -FilePath $file -ArgumentList $sw -Wait | Out-Null }
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    Refresh-Path
    return $true
}

function Need($cmd, $id, $name, [scriptblock]$test = $null, $direct = '') {
    Refresh-Path
    $have = if ($test) { & $test } else { Has $cmd }
    if (-not $have) {
        if (Winget-Install $id $name) { $have = if ($test) { & $test } else { Has $cmd }; if ($have) { Rec-Add 'winget' $id } }
        if (-not $have -and $direct) {
            Say "  installing $name (direct download)..." 'Gray'
            if (Direct-Install $direct) { $have = if ($test) { & $test } else { Has $cmd }; if ($have -and $direct -ne 'webview2') { Rec-Add 'direct' $direct } }
        }
    }
    if ($have) { Ok $name } else { Bad "$name could not be installed (no internet, or blocked by antivirus or a company policy). Install it by hand, then run install.bat again." }
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Exe -and -not $isAdmin) {
    # The Setup.exe itself runs without admin rights; installing Docker / OpenSSH / the firewall rule needs them, so ask here (a normal Windows prompt).
    Say '  Windows will ask for permission to install the requirements...' 'Gray'
    try { Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Exe', '-Auto'); exit } catch { Bad 'Administrator permission was not given - Git, Docker, the SSH client and the firewall rule were skipped. Run install.ps1 again as administrator to add them.' }
}

Say "`n=== Immersa installer ===`n" 'White'

Say '1. Programs'
$py = { foreach ($v in '3.13', '3.12', '3.11', '3.10') { if (Has 'py') { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { return $true } } }; return $false }
if (-not $Exe) { Need 'py' 'Python.Python.3.12' 'Python 3.12' $py 'python' }
Need 'git' 'Git.Git' 'Git' $null 'git'
if ($Exe) {
    # the Immersa window needs the Edge WebView2 runtime (already part of Windows 11 and updated Windows 10)
    $wv2 = { (Test-Path 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') -or (Test-Path 'HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') }
    Need 'msedgewebview2' 'Microsoft.EdgeWebView2Runtime' 'Edge WebView2 (the Immersa window)' $wv2 'webview2'
}
Need 'node' 'OpenJS.NodeJS.LTS' 'Node.js LTS (needed for cloud CLIs)' $null 'node'

Say '2. SSH client (deploy to your server)'
if (Has 'ssh') { Ok 'OpenSSH client' }
elseif ($isAdmin) {
    # 1) the Windows optional feature (needs Windows Update); 2) DISM; 3) Microsoft's own release from GitHub
    try { Get-WindowsCapability -Online -Name 'OpenSSH.Client*' -ErrorAction Stop | Where-Object State -ne 'Installed' | Add-WindowsCapability -Online -ErrorAction Stop | Out-Null } catch { }
    Refresh-Path
    if (Has 'ssh') { $rec.openssh = $true }
    else {
        try { & dism.exe /online /Add-Capability /CapabilityName:OpenSSH.Client~~~~0.0.1.0 /NoRestart *> $null } catch { }
        Refresh-Path
        if (Has 'ssh') { $rec.openssh = $true }
    }
    if (-not (Has 'ssh')) {
        Say '  installing the OpenSSH client (direct download)...' 'Gray'
        $zipName = if ($arm) { '^OpenSSH-ARM64\.zip$' } else { '^OpenSSH-Win64\.zip$' }
        $urls = @(Latest-Asset 'PowerShell/Win32-OpenSSH' $zipName)
        $urls += $(if ($arm) { 'https://github.com/PowerShell/Win32-OpenSSH/releases/download/v9.5.0.0p1-Beta/OpenSSH-ARM64.zip' } else { 'https://github.com/PowerShell/Win32-OpenSSH/releases/download/v9.5.0.0p1-Beta/OpenSSH-Win64.zip' })
        $zip = Get-File $urls 'openssh.zip'
        if ($zip) {
            $dest = Join-Path $DataHome 'ssh'
            try {
                if (Test-Path $dest) { Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction SilentlyContinue }
                Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
                $sshExe = Get-ChildItem -LiteralPath $dest -Recurse -Filter ssh.exe | Select-Object -First 1
                if ($sshExe -and (Is-Signed $sshExe.FullName)) {
                    $dir = $sshExe.DirectoryName
                    $cur = [Environment]::GetEnvironmentVariable('Path', 'User')
                    if ($cur -notlike "*$dir*") { [Environment]::SetEnvironmentVariable('Path', ($cur.TrimEnd(';') + ";$dir").TrimStart(';'), 'User'); Rec-Add 'pathAdded' $dir }
                    Refresh-Path
                    $env:Path += ";$dir"
                } else { Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction SilentlyContinue }
            } catch { }
            Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
        }
    }
    if (Has 'ssh') { Ok 'OpenSSH client' } else { Bad 'OpenSSH client could not be installed: Settings > System > Optional features > OpenSSH Client' }
} else { Bad 'OpenSSH client needs admin rights - run install.bat again and click Yes' }

Say '3. Docker (builds and tests containers on this PC)'
$wslOk = $true
wsl --status *> $null
if ($LASTEXITCODE -ne 0) {
    if ($isAdmin) {
        Say '  turning on WSL 2 (Docker needs it)...' 'Gray'
        wsl --install --no-distribution *> $null
        if ($LASTEXITCODE -ne 0) {
            # older Windows 10 builds have no "wsl --install": turn the Windows features on directly
            & dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart *> $null; $e1 = $LASTEXITCODE
            & dism.exe /online /enable-feature /featurename:Microsoft-Windows-Subsystem-Linux /all /norestart *> $null; $e2 = $LASTEXITCODE
            $wslOk = (($e1 -eq 0) -or ($e1 -eq 3010)) -and (($e2 -eq 0) -or ($e2 -eq 3010))
        }
        if ($wslOk) { $rec.wsl = $true; $reboot = $true }
        else { Bad 'WSL 2 cannot be turned on here: virtualization is off in the BIOS (Intel VT-x / AMD-V / SVM), or this is a virtual machine or Windows Sandbox. Docker was skipped; Immersa itself still works, but building and testing containers on this PC needs Docker.' }
    } else { $wslOk = $false; Bad 'WSL 2 needs admin rights - run install.bat again and click Yes' }
}
if ((Has 'docker') -or (Docker-Desktop)) { Ok 'Docker Desktop' }
elseif (-not $wslOk) { Bad 'Docker Desktop skipped (it needs WSL 2)' }
else {
    Winget-Install 'Docker.DockerDesktop' 'Docker Desktop' | Out-Null
    if (-not ((Has 'docker') -or (Docker-Desktop))) { if (Direct-Install 'docker') { Rec-Add 'direct' 'docker' } } else { Rec-Add 'winget' 'Docker.DockerDesktop' }
    if ((Has 'docker') -or (Docker-Desktop)) { Ok 'Docker Desktop'; $reboot = $true } else { Bad 'Docker Desktop was not installed: https://www.docker.com/products/docker-desktop/' }
}

Say '4. Claude Code'
Refresh-Path
$hadClaude = Has 'claude'
if (-not $hadClaude) {
    Say '  installing Claude Code...' 'Gray'
    # the official installer runs in a background job with a time limit, so a bad network can never freeze this window
    try {
        $job = Start-Job -ScriptBlock { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; Invoke-RestMethod https://claude.ai/install.ps1 -UseBasicParsing -TimeoutSec 60 | Invoke-Expression }
        if (-not (Wait-Job $job -Timeout 300)) { Stop-Job $job }
        Remove-Job $job -Force -ErrorAction SilentlyContinue
    } catch { }
    Refresh-Path
    if (-not (Has 'claude') -and (Has 'npm')) { npm install -g @anthropic-ai/claude-code | Out-Null; Refresh-Path; if (Has 'claude') { $rec.claudeViaNpm = $true } }
    if (Has 'claude') { $rec.claude = $true }
}
$bin = "$env:USERPROFILE\.local\bin"
if ((Test-Path "$bin\claude.exe") -and (([Environment]::GetEnvironmentVariable('Path', 'User')) -notlike "*$bin*")) {
    [Environment]::SetEnvironmentVariable('Path', ([Environment]::GetEnvironmentVariable('Path', 'User')).TrimEnd(';') + ";$bin", 'User')
    Rec-Add 'pathAdded' $bin
    Refresh-Path
}
if (Has 'claude') { Ok 'Claude Code' } else { Bad 'Claude Code was not installed: https://docs.claude.com/en/docs/claude-code' }

Say '5. Python packages'
if ($Exe) { Ok 'Python is built into Immersa.exe - nothing to install' } else {
$pyCmd = $null
foreach ($v in '3.13', '3.12', '3.11', '3.10') { if (-not $pyCmd -and (Has 'py')) { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { $pyCmd = @('py', "-$v") } } }
if (-not $pyCmd -and (Has 'python')) { $pyCmd = @('python') }
if ($pyCmd) {
    $pyArgs = @($pyCmd | Select-Object -Skip 1)
    # Packages go ONLY into the private environment .venv inside the Immersa folder - never into the system Python.
    if (-not (Test-Venv)) {
        if (Test-Path '.venv') { Say '  The private Python environment belongs to another PC or to a removed Python - making a new one' 'Gray' }
        & $pyCmd[0] @pyArgs -m venv --clear .venv
    }
    if (-not (Test-Venv)) { Bad 'Could not create the private Python environment (.venv). Nothing was installed into your system Python.' }
    else {
        $env:PIP_REQUIRE_VIRTUALENV = '1'   # pip refuses to install anywhere except a virtual environment
        & .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check --upgrade pip
        & .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE -eq 0) { Ok 'Python packages (private .venv)'; (Get-Item requirements.txt).LastWriteTime.Ticks | Set-Content .venv\.installed } else { Bad 'Python packages failed - check your internet and run install.bat again' }
    }
} else { Bad 'Python not found - open a new window and run install.bat again' }
if ((-not (Test-Path '.env')) -and (Test-Path '.env.example')) { Copy-Item .env.example .env }
}

Say '6. Tools to look inside compiled programs and to change them (free, open source, about 1.1 GB)'
# Rizin, Ghidra, ILSpy, jadx, what they need (.NET runtime, Java), and the compilers for changes (C#, C, Android). They stay in data\re-tools inside Immersa's own folder: nothing is added to the PATH or to Windows, and deleting Immersa deletes them.
$reExe = if ($Exe) { Join-Path $PSScriptRoot 'Immersa-cli.exe' } else { Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
$reTool = if ($Exe) { Join-Path $PSScriptRoot '_internal\tools\immersa_re.py' } else { Join-Path $PSScriptRoot 'tools\immersa_re.py' }
if ((Test-Path $reExe) -and (Test-Path $reTool)) {
    & $reExe $reTool setup | ForEach-Object { if ($_ -notmatch ' of \d+ MB') { Write-Host $_ -ForegroundColor Gray } }
    if ($LASTEXITCODE -eq 0) { Ok 'Rizin, Ghidra, ILSpy, jadx, Roslyn, Zig, Apktool' } else { Say '  Not all tools were downloaded. Immersa works without them and downloads what is missing when you take a program apart.' 'Yellow' }
} else { Say '  Skipped: they are downloaded when you take a program apart for the first time.' 'Gray' }

Say '7. Headset access (Windows firewall, ports 8080 and 8443)'
netsh advfirewall firewall show rule name=Immersa *> $null
if ($LASTEXITCODE -eq 0) { Ok 'Firewall rule' }
elseif ($isAdmin) { netsh advfirewall firewall add rule name=Immersa dir=in action=allow protocol=TCP localport=8080,8443 profile=any | Out-Null; $rec.firewall = $true; Ok 'Firewall rule' }
else { Bad 'Firewall rule needs admin rights - the headset may not connect' }

Say '8. Sign-ins'
if ((Has 'claude') -and -not (Test-Path "$env:USERPROFILE\.claude\.credentials.json")) {
    Say '  A window with Claude Code opens: sign in with your Claude account (type /login if it does not ask), then close it.' 'Gray'
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', 'title Claude Code sign-in && claude' | Out-Null
} elseif (Has 'claude') { Ok 'Claude Code is signed in' }
Say '  Docker: no sign-in needed. When Docker Desktop opens for the first time, accept the terms and press Skip on the sign-in screen.' 'Gray'

Rec-Save
Write-Host ''
if ($problems.Count) { Say "Done with $($problems.Count) problem(s):" 'Yellow'; $problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow } }
else { Say 'Everything is installed.' 'Green' }
if ($reboot) { Say 'Restart the computer once (WSL / Docker were just installed), then run start.bat.' 'Yellow' }
else { Say 'Now run start.bat.' 'Green' }
Say 'To remove Immersa later (and only what this installer added): run uninstall.bat.' 'Gray'
if (-not $Auto) { Read-Host "`nPress Enter to close" }
if ($reboot) { exit 3010 }
