<#
.SYNOPSIS
    Turns on automatic deploys: the server picks up new commits on GitLab's main branch by itself.

.DESCRIPTION
    Run once, as an administrator, after the dashboard is installed and
    working (DEPLOYMENT.md steps 1-9). It:

      1. Saves a GitLab deploy token (read_repository) to $CredentialFile,
         readable only by Administrators and SYSTEM, and checks GitLab accepts it.
      2. Creates the scheduled task "$TaskName", which runs
         deploy\auto-update.ps1 as SYSTEM every $IntervalMinutes minutes.

    Safe to re-run (e.g. to change the interval). Pass -NewToken to replace
    the saved token, or -Remove to delete the scheduled task.

.EXAMPLE
    .\install-auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"

.EXAMPLE
    .\install-auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe" -NewToken
#>
#Requires -RunAsAdministrator
param(
    [string] $NssmPath       = "",
    [int]    $IntervalMinutes = 5,
    [string] $Branch         = "main",
    [string] $TaskName       = "CETL Dashboard auto-update",
    [string] $CodeDir        = "C:\apps\dashboard",
    [string] $CredentialFile = "C:\apps\dashboard-config\gitlab-credentials",
    [switch] $NewToken,
    [switch] $Remove
)
$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    "removed  scheduled task '$TaskName' (the saved token in $CredentialFile is kept)"
    return
}
if (-not $NssmPath)            { throw "Pass -NssmPath (e.g. C:\Tools\nssm\win64\nssm.exe)." }
if (-not (Test-Path $NssmPath)) { throw "nssm.exe not found at $NssmPath" }
$script = Join-Path $CodeDir "deploy\auto-update.ps1"
if (-not (Test-Path $script))  { throw "$script not found - update the code first (deploy\update.ps1)." }

"--- GitLab deploy token"
if ($NewToken -or -not (Test-Path $CredentialFile)) {
    "Create one in GitLab: project > Settings > Repository > Deploy tokens, scope read_repository."
    $user   = Read-Host "Deploy token username (looks like gitlab+deploy-token-12)"
    $secure = Read-Host "Deploy token" -AsSecureString
    $bstr   = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }

    $remote = [Uri] ((git -C $CodeDir remote get-url origin) -join "")
    $line = "{0}://{1}:{2}@{3}" -f $remote.Scheme, [Uri]::EscapeDataString($user),
        [Uri]::EscapeDataString($token), $remote.Authority
    [IO.File]::WriteAllText($CredentialFile, "$line`n")   # no BOM: git reads it line by line
    # Administrators and SYSTEM only - not the dashboard's service account.
    icacls $CredentialFile /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" /Q | Out-Null
    "saved    $CredentialFile  (Administrators, SYSTEM)"
} else {
    "exists   $CredentialFile  (pass -NewToken to replace it)"
}

$env:GIT_TERMINAL_PROMPT = "0"
$credFile = $CredentialFile -replace '\\', '/'
git -C $CodeDir -c "credential.helper=" -c "credential.helper=store --file=$credFile" ls-remote --heads origin $Branch | Out-Null
if ($LASTEXITCODE) { throw "GitLab did not accept the deploy token. Re-run with -NewToken." }
"checked  GitLab accepts the token"

"--- Scheduled task"
$arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`" " +
    "-NssmPath `"$NssmPath`" -Branch $Branch -CodeDir `"$CodeDir`" -CredentialFile `"$CredentialFile`""
$action    = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $CodeDir
$trigger   = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
# One run at a time; a run can wait up to 2 hours for jobs to finish before restarting.
$settings  = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Force `
    -Description "Deploys new commits on GitLab's $Branch branch to the CETL Dashboard (deploy\auto-update.ps1)." | Out-Null
"created  '$TaskName': every $IntervalMinutes min as SYSTEM"
""
"New commits on '$Branch' now go live within about $IntervalMinutes minutes (plus build time)."
"Log: C:\apps\dashboard-data\logs\auto-update.log"
"Pause: Disable-ScheduledTask -TaskName '$TaskName'   Resume: Enable-ScheduledTask -TaskName '$TaskName'"
