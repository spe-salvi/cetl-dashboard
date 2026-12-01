<#
.SYNOPSIS
    Deploys the latest code from GitLab to the server.

.DESCRIPTION
    Pulls the code, refreshes Python and frontend dependencies, rebuilds the
    frontend, copies it to the IIS site folder and restarts the backend
    service. The data folder and .env are never touched. Restarting ends any
    job that is running, so pick a quiet time.

    Also used for the first frontend publish (DEPLOYMENT.md step 4) with -NoRestart.

.EXAMPLE
    .\update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"
#>
#Requires -RunAsAdministrator
param(
    [string] $NssmPath    = "",
    [string] $ServiceName = "cetl-dashboard",
    [string] $CodeDir     = "C:\apps\dashboard",
    [string] $DataDir     = "C:\apps\dashboard-data",
    [string] $SiteDir     = "C:\inetpub\dashboard",
    [switch] $NoPull,
    [switch] $NoRestart
)
$ErrorActionPreference = "Stop"
Set-Location $CodeDir
if (-not $NoRestart -and -not $NssmPath) { throw "Pass -NssmPath (or -NoRestart)." }

if (-not $NoPull) {
    "--- Pulling code"; git pull --ff-only; if ($LASTEXITCODE) { throw "git pull failed" }
}
"--- Python dependencies"
& .\.venv\Scripts\python.exe -m pip install -q -r requirements.txt; if ($LASTEXITCODE) { throw "pip install failed" }
"--- Playwright Chromium"
& .\.venv\Scripts\python.exe -m playwright install chromium; if ($LASTEXITCODE) { throw "playwright install failed" }

"--- Building frontend"
Push-Location frontend
try {
    npm ci;        if ($LASTEXITCODE) { throw "npm ci failed" }
    npm run build; if ($LASTEXITCODE) { throw "npm run build failed" }
} finally { Pop-Location }

"--- Publishing frontend to $SiteDir"
# /MIR makes the site folder an exact copy of dist (removes old hashed asset files).
robocopy (Join-Path $CodeDir "frontend\dist") $SiteDir /MIR /NFL /NDL /NJH /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with exit code $LASTEXITCODE" }
if (-not (Test-Path (Join-Path $SiteDir "web.config"))) { throw "web.config missing from $SiteDir" }
"published"

if ($NoRestart) { "Skipped service restart (-NoRestart)."; return }

"--- Restarting service"
& $NssmPath restart $ServiceName | Out-Null
Start-Sleep -Seconds 8
try {
    $health = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8000/health" -TimeoutSec 10
    "Updated. /health returned $($health.StatusCode)."
} catch {
    "Service did not answer after restart. Check $DataDir\logs\service-output.log."
}
