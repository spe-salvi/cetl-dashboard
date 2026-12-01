<#
.SYNOPSIS
    Installs (or reconfigures) the CETL Dashboard backend as a Windows service, using NSSM.

.DESCRIPTION
    Run as an administrator after setup-server.ps1, once the code, virtual
    environment and .env are in place (DEPLOYMENT.md steps 1-6).

    The service runs ONE uvicorn process, listening only on 127.0.0.1:8000
    (IIS forwards /api/* to it). It starts with Windows and restarts if it
    crashes. Job progress lives in memory, so never add --workers.

    By default it runs as the built-in virtual account NT SERVICE\<ServiceName>:
    Windows creates it with the service, it has no password and no admin rights.
    Pass -ServiceAccount DOMAIN\name to use a domain account instead (you'll be
    asked for its password).

    The script then grants that account exactly the access it needs:
    read the code, read the .env, modify the data folder, read Chromium.

    Safe to re-run: an existing service is stopped, reconfigured and restarted.

.EXAMPLE
    .\install-service.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"
#>
#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)] [string] $NssmPath,
    [string] $ServiceName    = "cetl-dashboard",
    [string] $ServiceAccount = "",
    [string] $CodeDir        = "C:\apps\dashboard",
    [string] $DataDir        = "C:\apps\dashboard-data",
    [string] $ConfigDir      = "C:\apps\dashboard-config",
    [string] $BrowsersDir    = "C:\apps\playwright-browsers"
)
$ErrorActionPreference = "Stop"

if (-not $ServiceAccount) { $ServiceAccount = "NT SERVICE\$ServiceName" }
$isVirtual = $ServiceAccount -like "NT SERVICE\*"
if ($isVirtual -and $ServiceAccount -ne "NT SERVICE\$ServiceName") {
    throw "A virtual account must be named after its service: NT SERVICE\$ServiceName"
}

$python = Join-Path $CodeDir ".venv\Scripts\python.exe"
if (-not (Test-Path $NssmPath))                     { throw "nssm.exe not found at $NssmPath" }
if (-not (Test-Path $python))                       { throw "No virtual environment at $python - see DEPLOYMENT.md step 4." }
if (-not (Test-Path (Join-Path $ConfigDir ".env"))) { throw "No .env in $ConfigDir - run setup-server.ps1 first." }
$serviceTemp = Join-Path $DataDir "service-temp"
if (-not (Test-Path $serviceTemp)) { New-Item -ItemType Directory -Path $serviceTemp | Out-Null }

"--- Service"
if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
    "exists   $ServiceName (stopping to reconfigure)"
    & $NssmPath stop $ServiceName confirm | Out-Null
} else {
    & $NssmPath install $ServiceName $python | Out-Null
    if ($LASTEXITCODE) { throw "nssm install failed" }
    "created  $ServiceName"
}
& $NssmPath set $ServiceName Application $python | Out-Null
& $NssmPath set $ServiceName AppParameters "-m uvicorn api.main:app --host 127.0.0.1 --port 8000" | Out-Null
& $NssmPath set $ServiceName AppDirectory $CodeDir | Out-Null
& $NssmPath set $ServiceName DisplayName "CETL Dashboard" | Out-Null
& $NssmPath set $ServiceName Description "CETL Dashboard backend (FastAPI/uvicorn). IIS forwards /api/* here." | Out-Null
# TEMP/TMP: Chromium (automatic Canvas login) needs a writable temp folder the account owns.
& $NssmPath set $ServiceName AppEnvironmentExtra `
    "PYTHONPATH=$CodeDir\shared;$CodeDir" `
    "CETL_ENV_FILE=$ConfigDir\.env" `
    "PLAYWRIGHT_BROWSERS_PATH=$BrowsersDir" `
    "TEMP=$serviceTemp" `
    "TMP=$serviceTemp" | Out-Null
& $NssmPath set $ServiceName Start SERVICE_AUTO_START | Out-Null
& $NssmPath set $ServiceName AppExit Default Restart | Out-Null
& $NssmPath set $ServiceName AppRestartDelay 5000 | Out-Null
# uvicorn's own startup/access output (the dashboard's logs go to <DataDir>\logs\elearning_*.log).
& $NssmPath set $ServiceName AppStdout (Join-Path $DataDir "logs\service-output.log") | Out-Null
& $NssmPath set $ServiceName AppStderr (Join-Path $DataDir "logs\service-output.log") | Out-Null
& $NssmPath set $ServiceName AppRotateFiles 1 | Out-Null
& $NssmPath set $ServiceName AppRotateBytes 10485760 | Out-Null
"configured uvicorn on 127.0.0.1:8000"

"--- Account"
if ($isVirtual) {
    # sc.exe sets a virtual account without a password; Windows creates it on the spot.
    sc.exe config $ServiceName obj= $ServiceAccount | Out-Null
    if ($LASTEXITCODE) { throw "Could not set the service to run as $ServiceAccount" }
} else {
    $credential = Get-Credential -UserName $ServiceAccount -Message "Password for the dashboard's service account"
    & $NssmPath set $ServiceName ObjectName $ServiceAccount $credential.GetNetworkCredential().Password | Out-Null
    if ($LASTEXITCODE) { throw "Could not set the service to run as $ServiceAccount" }
}
"runs as  $ServiceAccount"

"--- Permissions for $ServiceAccount"
icacls $CodeDir     /grant "${ServiceAccount}:(OI)(CI)RX" /Q | Out-Null; "read     $CodeDir"
icacls $ConfigDir   /grant "${ServiceAccount}:(OI)(CI)R"  /Q | Out-Null; "read     $ConfigDir"
icacls $BrowsersDir /grant "${ServiceAccount}:(OI)(CI)RX" /Q | Out-Null; "read     $BrowsersDir"
icacls $DataDir     /grant "${ServiceAccount}:(OI)(CI)M"  /Q | Out-Null; "modify   $DataDir"

"--- Starting"
& $NssmPath start $ServiceName | Out-Null
Start-Sleep -Seconds 8
try {
    $health = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8000/health" -TimeoutSec 10
    "Service is running: /health returned $($health.StatusCode)."
} catch {
    "Service did not answer on http://127.0.0.1:8000/health."
    "Check $DataDir\logs\service-output.log and 'Get-Service $ServiceName'."
}
