# Syntax check of the PowerShell installer scripts (no execution). Writes the result next to this file.
$root = Split-Path $PSScriptRoot -Parent
$bad = 0
foreach ($f in 'install.ps1', 'uninstall.ps1', 'start.ps1', 'docs\setup.ps1', 'packaging\build.ps1', 'packaging\verify-local.ps1') {
    $p = Join-Path $root $f
    if (-not (Test-Path $p)) { continue }
    $err = $null; $tok = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$tok, [ref]$err)
    if ($err.Count) { $bad += $err.Count; Write-Output "FAIL $f"; $err | ForEach-Object { Write-Output ("   line {0}: {1}" -f $_.Extent.StartLineNumber, $_.Message) } }
    else { Write-Output "ok   $f" }
}
Write-Output ("RESULT: {0} syntax error(s)" -f $bad)
