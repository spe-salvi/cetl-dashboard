<#
.SYNOPSIS
    Creates the CETL Dashboard folder layout on the Windows Server.

.DESCRIPTION
    Run once, as an administrator, before installing the dashboard. Creates:

      <CodeDir>      the code (cloned from GitLab)
      <DataDir>      cache, logs, tool data, temp files
      <ConfigDir>    the .env file with the secrets (administrators only for now)
      <BrowsersDir>  Playwright's Chromium, used for the automatic Canvas login
      <SiteDir>      the built React files that IIS serves

    and sets the machine-wide PLAYWRIGHT_BROWSERS_PATH so the Chromium an
    administrator installs is the one the service uses.

    The service account's permissions are granted later by install-service.ps1,
    because the built-in service account only exists once the service does.

    Safe to re-run: existing folders and files are kept.

.EXAMPLE
    .\setup-server.ps1
#>
#Requires -RunAsAdministrator
param(
    [string] $CodeDir     = "C:\apps\dashboard",
    [string] $DataDir     = "C:\apps\dashboard-data",
    [string] $ConfigDir   = "C:\apps\dashboard-config",
    [string] $BrowsersDir = "C:\apps\playwright-browsers",
    [string] $SiteDir     = "C:\inetpub\dashboard"
)
$ErrorActionPreference = "Stop"

function New-Folder($path) {
    if (-not (Test-Path $path)) { New-Item -ItemType Directory -Path $path | Out-Null; "created  $path" }
    else { "exists   $path" }
}

"--- Folders"
# The code folder is NOT created here: git clone needs it to be absent or empty.
New-Folder (Split-Path $CodeDir -Parent)
New-Folder $DataDir
foreach ($sub in "cache", "logs", "data", "tmp", "service-temp") { New-Folder (Join-Path $DataDir $sub) }
New-Folder $ConfigDir
New-Folder $BrowsersDir
New-Folder $SiteDir

"--- Permissions"
# The secrets folder: administrators and SYSTEM only, no inherited access.
# install-service.ps1 adds read access for the service account.
icacls $ConfigDir /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" /Q | Out-Null
"secured  $ConfigDir  (Administrators, SYSTEM)"

"--- Machine environment"
[Environment]::SetEnvironmentVariable("PLAYWRIGHT_BROWSERS_PATH", $BrowsersDir, "Machine")
$env:PLAYWRIGHT_BROWSERS_PATH = $BrowsersDir
"set      PLAYWRIGHT_BROWSERS_PATH=$BrowsersDir"

"--- Config file"
$envFile = Join-Path $ConfigDir ".env"
if (Test-Path $envFile) {
    "exists   $envFile (left unchanged)"
} else {
    $lines = @(
        "# CETL Dashboard settings for this server. Fill in from your laptop's .env.",
        "# Do NOT set CACHE_PATH or LOG_DIR here - CETL_DATA_DIR covers them.",
        "CETL_DATA_DIR=$DataDir",
        "",
        "CANVAS_BASE_URL=https://example.instructure.com",
        "CANVAS_TOKEN=",
        "CANVAS_ACCOUNT_ID=1",
        "",
        "CANVAS_BACKDOOR_URL=https://example.instructure.com/login/canvas",
        "CANVAS_ADMIN_USERNAME=",
        "CANVAS_ADMIN_PASSWORD=",
        "CANVAS_ADMIN_TOTP_SECRET="
    )
    # UTF-8 without a byte-order mark: python-dotenv misreads the first line otherwise.
    [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))
    "created  $envFile (fill in the blank values)"
}

""
"Next: open a NEW PowerShell window (so PLAYWRIGHT_BROWSERS_PATH applies),"
"then continue with DEPLOYMENT.md step 3 (get the code)."
