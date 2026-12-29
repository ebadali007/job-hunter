<#
.SYNOPSIS
    Runs Job Hunter locally with automatic verification and self-healing retry.
#>
$ErrorActionPreference = "Continue"
$RepoDir = Split-Path -Parent $PSScriptRoot
Set-Location $RepoDir

$VenvPy = Join-Path $RepoDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPy) { $VenvPy } else { "python" }

New-Item -ItemType Directory -Force -Path (Join-Path $RepoDir "data"), (Join-Path $RepoDir "applications") | Out-Null
$LogPath = Join-Path $RepoDir "data\last_run.log"

"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting local autonomous hunt..." | Tee-Object -FilePath $LogPath
& $Python -m unittest discover -s tests -v 2>&1 | Tee-Object -FilePath $LogPath -Append
$TestRc = $LASTEXITCODE

if ($TestRc -eq 0) {
    & $Python -u run.py --hunt 2>&1 | Tee-Object -FilePath $LogPath -Append
    $HuntRc = $LASTEXITCODE
} else {
    $HuntRc = $TestRc
}

if ($HuntRc -ne 0) {
    "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Issue detected (exit=$HuntRc). Running self_heal.py..." | Tee-Object -FilePath $LogPath -Append
    & $Python -u scripts/self_heal.py --log $LogPath
    $HealRc = $LASTEXITCODE
    if ($HealRc -eq 0) {
        "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Self-healed! Retrying hunt once..." | Tee-Object -FilePath $LogPath -Append
        & $Python -u run.py --hunt 2>&1 | Tee-Object -FilePath $LogPath -Append
        exit $LASTEXITCODE
    }
    exit $HealRc
}
exit 0
