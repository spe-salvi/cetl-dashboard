<#
.SYNOPSIS
    Deploys new commits on GitLab's main branch automatically. Run by a scheduled task.

.DESCRIPTION
    install-auto-update.ps1 schedules this script to run every few minutes as
    SYSTEM. Each run:

      1. Fetches the branch from GitLab (using the deploy token in
         $CredentialFile). If nothing new has arrived since the last
         deploy, it stops there and writes nothing.
      2. Asks the backend (http://127.0.0.1:8000/health/jobs) whether a job
         is running, or one finished in the last $GraceMinutes minutes (its
         results are lost on restart). If so, it tries again on the next run.
      3. Fast-forwards the code and runs update.ps1 -NoPull -NoRestart
         (Python packages, Chromium, frontend build and publish).
      4. Checks for jobs again (someone may have started one during the
         build), waiting up to $MaxWaitMinutes, then restarts the service.

    A commit that fails to deploy is not retried; the next commit is, or
    run this script by hand with -Force.

    Logs (in <DataDir>\logs):
      auto-update.log           one line per deploy, wait or failure
      auto-update-last-run.log  full output of the last update.ps1 run

.EXAMPLE
    # Deploy now, by hand, even if the last attempt failed:
    .\auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe" -Force
#>
#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)] [string] $NssmPath,
    [string] $Branch         = "main",
    [string] $ServiceName    = "cetl-dashboard",
    [string] $CodeDir        = "C:\apps\dashboard",
    [string] $DataDir        = "C:\apps\dashboard-data",
    [string] $CredentialFile = "C:\apps\dashboard-config\gitlab-credentials",
    [int]    $GraceMinutes   = 15,
    [int]    $MaxWaitMinutes = 120,
    [switch] $Force
)
$ErrorActionPreference = "Stop"

$logFile   = Join-Path $DataDir "logs\auto-update.log"
$runLog    = Join-Path $DataDir "logs\auto-update-last-run.log"
$runErrLog = Join-Path $DataDir "logs\auto-update-last-run.err.log"
$stateFile = Join-Path $DataDir "auto-update-state.json"
$backend   = "http://127.0.0.1:8000"

# Keep the log small: start a new one past 1 MB.
if ((Test-Path $logFile) -and (Get-Item $logFile).Length -gt 1MB) {
    Move-Item $logFile ($logFile -replace '\.log$', '.old.log') -Force
}

function Write-Log([string] $Message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Message
    Add-Content -Path $logFile -Value $line -Encoding UTF8
    $line
}

# --- State: the last deployed / failed commit, and the last repeated notice.
$state = @{ deployed = $null; failed = $null; notice = $null }
if (Test-Path $stateFile) {
    $saved = Get-Content $stateFile -Raw | ConvertFrom-Json
    foreach ($key in @($state.Keys)) { $state[$key] = $saved.$key }
}
function Save-State { $state | ConvertTo-Json | Set-Content $stateFile -Encoding UTF8 }

# Log a message that would otherwise repeat every run (waiting, fetch failing) only once.
function Write-Notice([string] $Message) {
    if ($state.notice -ne $Message) { Write-Log $Message; $state.notice = $Message; Save-State }
}

# git as SYSTEM: trust the code folder, and use only the deploy token
# (the empty credential.helper drops Git Credential Manager, which can't prompt here).
$env:GIT_TERMINAL_PROMPT = "0"
$safeDir  = $CodeDir -replace '\\', '/'
$credFile = $CredentialFile -replace '\\', '/'
function Invoke-Git {
    $ErrorActionPreference = "Continue"   # git writes progress and hints to stderr
    & git -c "safe.directory=$safeDir" -c "credential.helper=" -c "credential.helper=store --file=$credFile" @args 2>&1 |
        ForEach-Object { "$_" }
}

# Why a restart would hurt someone right now, or $null if it wouldn't.
function Get-BusyReason {
    try {
        $jobs = Invoke-RestMethod -UseBasicParsing "$backend/health/jobs" -TimeoutSec 10
    } catch {
        return $null   # service down (an update may fix it) or too old to report jobs
    }
    if ($jobs.active -gt 0) { return "$($jobs.active) job(s) running" }
    if ($jobs.last_finished_at) {
        $age = ([DateTimeOffset]::UtcNow - [DateTimeOffset]::Parse("$($jobs.last_finished_at)")).TotalMinutes
        if ($age -lt $GraceMinutes) {
            return "a job finished in the last $GraceMinutes min and its results may not be downloaded yet"
        }
    }
    return $null
}

Set-Location $CodeDir

# --- 1. Anything new?
$current = (Invoke-Git rev-parse --abbrev-ref HEAD) -join ""
if ($current -ne $Branch) {
    Write-Notice "Not updating: the server is on branch '$current', not '$Branch'. Run 'git checkout $Branch' in $CodeDir."
    exit 1
}
$out = Invoke-Git fetch --quiet origin $Branch
if ($LASTEXITCODE) {
    Write-Notice "git fetch failed (check the network and the deploy token in $CredentialFile): $($out -join ' ')"
    exit 1
}
$target = (Invoke-Git rev-parse "origin/$Branch") -join ""
$head   = (Invoke-Git rev-parse HEAD) -join ""
if (-not $state.deployed) { $state.deployed = $head; Save-State }   # first run: what's checked out is live

if (-not $Force) {
    if ($target -eq $state.deployed) { exit 0 }
    if ($target -eq $state.failed)   { exit 0 }   # already logged; wait for the next commit or -Force
}
$label = (Invoke-Git log -1 "--format=%h %s (%an)" $target) -join ""

# --- 2. Is anyone using it?
$busy = Get-BusyReason
if ($busy -and -not $Force) {
    Write-Notice "Waiting to deploy $label - $busy."
    exit 0
}

# --- 3. Update the code and rebuild.
Write-Log "Deploying $label"
if ($head -ne $target) {
    $out = Invoke-Git merge --ff-only --quiet $target
    if ($LASTEXITCODE) {
        $state.failed = $target; $state.notice = $null; Save-State
        Write-Log "FAILED: git could not fast-forward (local changes on the server?): $($out -join ' ')"
        exit 1
    }
}

$updateArgs = @(
    "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
    "-File", "`"$(Join-Path $CodeDir 'deploy\update.ps1')`"",
    "-NoPull", "-NoRestart", "-CodeDir", "`"$CodeDir`"", "-DataDir", "`"$DataDir`""
)
$run = Start-Process powershell.exe -ArgumentList $updateArgs -Wait -PassThru -NoNewWindow `
    -RedirectStandardOutput $runLog -RedirectStandardError $runErrLog
if ($run.ExitCode -ne 0) {
    $state.failed = $target; $state.notice = $null; Save-State
    Write-Log "FAILED: update.ps1 exited with $($run.ExitCode). The service was not restarted. See $runLog and $runErrLog."
    exit 1
}

# --- 4. Restart once nobody is mid-job.
$deadline = (Get-Date).AddMinutes($MaxWaitMinutes)
$busy = Get-BusyReason
if ($busy -and -not $Force) {
    Write-Log "Built; waiting up to $MaxWaitMinutes min to restart - $busy."
    while ($busy -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 30
        $busy = Get-BusyReason
    }
    if ($busy) { Write-Log "Restarting anyway after $MaxWaitMinutes min - $busy." }
}

& $NssmPath restart $ServiceName | Out-Null
Start-Sleep -Seconds 8
$state.deployed = $target; $state.failed = $null; $state.notice = $null; Save-State
try {
    $health = Invoke-WebRequest -UseBasicParsing "$backend/health" -TimeoutSec 10
    Write-Log "Deployed $label. /health returned $($health.StatusCode)."
} catch {
    Write-Log "Deployed $label, but the service did not answer. Check $DataDir\logs\service-output.log."
    exit 1
}
