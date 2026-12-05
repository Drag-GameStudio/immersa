# Builds Immersa.exe with PyInstaller on this PC (no installer, no admin) and checks it starts. Log: dist\verify.log
$ErrorActionPreference = 'Continue'
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force dist | Out-Null
$log = Join-Path (Get-Location) 'dist\verify.log'
Start-Transcript -Path $log -Force | Out-Null
function Step($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
$ok = $true
try {
    Step 'tools'
    $py = $null
    foreach ($c in @('py -3.12', 'py -3.11', 'py -3.13', 'py -3.10', 'python')) { $p = $c.Split(' '); try { $v = & $p[0] @($p | Select-Object -Skip 1) --version 2>&1; if ($LASTEXITCODE -eq 0) { $py = $p; Write-Host "python: $c ($v)"; break } } catch { } }
    if (-not $py) { throw 'Python not found' }
    if (Test-Path dist\Immersa\Immersa-cli.exe) { Write-Host 'exe already built - skipping build (delete dist\Immersa to rebuild)' } else {
    Step 'venv + packages'
    & $py[0] @($py | Select-Object -Skip 1) -m venv .build-venv
    $vp = '.\.build-venv\Scripts\python.exe'
    & $vp -m pip install -q --disable-pip-version-check -r requirements.txt -r packaging\requirements-gui.txt pyinstaller
    if ($LASTEXITCODE -ne 0) { throw 'pip failed' }
    Step 'PyInstaller'
    & $vp -m PyInstaller --noconfirm --clean packaging\immersa.spec 2>&1 | Select-Object -Last 25
    if (-not ((Test-Path dist\Immersa\Immersa.exe) -and (Test-Path dist\Immersa\Immersa-cli.exe))) { throw 'Immersa.exe / Immersa-cli.exe were not built' }
    }
    Step 'selftest'
    $st = (& dist\Immersa\Immersa-cli.exe --selftest *>&1 | Out-String); Write-Host $st
    if ($LASTEXITCODE -ne 0) { throw "selftest failed (exit $LASTEXITCODE)" }
    Step 'smoke test: start Immersa.exe'
    $env:IMMERSA_HOME = Join-Path $env:TEMP 'immersa-verify-home'
    Remove-Item $env:IMMERSA_HOME -Recurse -Force -ErrorAction SilentlyContinue
    $env:HTTP_PORT = '8291'; $env:PORT = '8491'; $env:IMMERSA_PORT_OFFSET = '300'; $env:PYTHONUNBUFFERED = '1'
    $p = Start-Process -FilePath dist\Immersa\Immersa-cli.exe -PassThru -WindowStyle Minimized -RedirectStandardOutput dist\run.out -RedirectStandardError dist\run.err
    $up = $false
    foreach ($i in 1..20) { Start-Sleep 2; try { $r = Invoke-WebRequest http://127.0.0.1:8291/api/version -UseBasicParsing -TimeoutSec 3; if ($r.StatusCode -eq 200) { $up = $true; Write-Host "api/version: $($r.Content)"; break } } catch { } }
    if ($up) { $r2 = Invoke-WebRequest http://127.0.0.1:8291/pc -UseBasicParsing; Write-Host "/pc status: $($r2.StatusCode), $($r2.Content.Length) bytes" }
    Get-Content dist\run.out -ErrorAction SilentlyContinue | Select-Object -Last 15
    Get-Content dist\run.err -ErrorAction SilentlyContinue | Select-Object -Last 15
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    Get-Process -Name Immersa, Immersa-cli -ErrorAction SilentlyContinue | Stop-Process -Force
    if (-not $up) { Get-ChildItem (Join-Path $env:IMMERSA_HOME 'logs') -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "--- $($_.Name)"; Get-Content $_.FullName -Tail 15 }; Write-Host "exe exit: $($p.HasExited) $($p.ExitCode)" }
    if (-not $up) { throw 'Immersa.exe did not answer on 8291' }

    Step 'window test: Immersa.exe (no console, own window)'
    Remove-Item $env:IMMERSA_HOME -Recurse -Force -ErrorAction SilentlyContinue
    $g = Start-Process -FilePath dist\Immersa\Immersa.exe -PassThru
    $shown = $false; $title = ''
    foreach ($i in 1..45) { Start-Sleep 2; $g.Refresh(); if ($g.HasExited) { break }; if ($g.MainWindowHandle -ne 0) { $shown = $true; $title = $g.MainWindowTitle }; if ($shown -and (Test-Path (Join-Path $env:IMMERSA_HOME 'data\pin.txt'))) { try { $null = Invoke-WebRequest http://127.0.0.1:8291/api/version -UseBasicParsing -TimeoutSec 3; break } catch { } } }
    $api = $false; try { $api = ((Invoke-WebRequest http://127.0.0.1:8291/api/version -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) } catch { }
    $cons = @(Get-Process -Name conhost -ErrorAction SilentlyContinue | Where-Object { $_.StartTime -gt $g.StartTime }).Count
    Write-Host "window shown: $shown (title: '$title'), backend answers: $api, exited early: $($g.HasExited)"
    if ($g.HasExited) { Write-Host "exit code: $($g.ExitCode)"; Get-Content (Join-Path $env:IMMERSA_HOME 'logs\gui.log') -ErrorAction SilentlyContinue -Tail 20 }
    if (-not $g.HasExited) { $null = $g.CloseMainWindow(); Start-Sleep 12 }
    $left = @(Get-Process -Name Immersa, Immersa-cli -ErrorAction SilentlyContinue).Count
    $portOpen = $false; try { $null = Invoke-WebRequest http://127.0.0.1:8291/api/version -UseBasicParsing -TimeoutSec 3; $portOpen = $true } catch { }
    Write-Host "after closing the window: processes left = $left, backend still answering = $portOpen"
    Get-Process -Name Immersa, Immersa-cli -ErrorAction SilentlyContinue | Stop-Process -Force
    if (-not ($shown -and $api)) { throw 'the window version did not start' }
    if ($left -gt 0 -or $portOpen) { throw 'closing the window did not stop Immersa' }
} catch { Write-Host "FAILED: $_" -ForegroundColor Red; $ok = $false }
Write-Host ($(if ($ok) { "`nRESULT: OK" } else { "`nRESULT: FAILED" }))
Stop-Transcript | Out-Null
