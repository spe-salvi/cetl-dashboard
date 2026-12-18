<#
.SYNOPSIS
    Creates and secures the CETL Dashboard site in IIS.

.DESCRIPTION
    Run as an administrator after the frontend has been published to
    <SiteDir> (DEPLOYMENT.md step 4). It:

      1. Installs the IIS features Windows Authentication, URL Authorization and
         ASP.NET 4.x if they're missing, and checks URL Rewrite and ARR are installed.
      2. Turns on the ARR proxy, with a 1-hour timeout (long downloads) and no
         response buffering (otherwise live job progress freezes).
      3. Creates the site: https on 443 for <HostName> when -CertThumbprint is
         given, otherwise a temporary http binding on 80 for testing.
      4. Turns on Windows Authentication, turns off anonymous access, and only
         allows members of <AllowedGroup>.
      5. Sets the site's app pool to .NET CLR v4.0, Integrated mode, so IIS can
         run App_Code\RemoteUserModule.cs (published with the frontend), which
         passes the signed-in user to the backend. Without ASP.NET and this
         app pool, every page fails once that web.config is published.

    The /api forwarding and page-refresh rules, and the user module, are in
    web.config, which is published with the frontend; this script doesn't add them.

    Safe to re-run, e.g. with -CertThumbprint once IT has installed the certificate.

.EXAMPLE
    .\setup-iis.ps1 -HostName "dashboard.example.edu" -AllowedGroup "EXAMPLE\Dashboard Users"

.EXAMPLE
    .\setup-iis.ps1 -HostName "dashboard.example.edu" -AllowedGroup "EXAMPLE\Dashboard Users" -CertThumbprint "AB12..."
#>
#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)] [string] $HostName,
    [Parameter(Mandatory)] [string] $AllowedGroup,
    [string] $CertThumbprint = "",
    [string] $SiteName       = "CETL Dashboard",
    [string] $SiteDir        = "C:\inetpub\dashboard"
)
$ErrorActionPreference = "Stop"
$apphost = "MACHINE/WEBROOT/APPHOST"

"--- IIS features"
foreach ($feature in "Web-Windows-Auth", "Web-Url-Auth", "Web-Asp-Net45") {
    if ((Get-WindowsFeature $feature).Installed) { "present  $feature" }
    else { Install-WindowsFeature $feature | Out-Null; "installed $feature" }
}
Import-Module WebAdministration
$modules = (Get-WebGlobalModule).Name
if ($modules -notcontains "RewriteModule")              { throw "URL Rewrite is not installed." }
if ($modules -notcontains "ApplicationRequestRouting")  { throw "Application Request Routing (ARR) is not installed." }
"present  URL Rewrite, ARR"

"--- ARR proxy"
# Through the same WebAdministration provider as every later step: changing the
# file with appcmd here can make the next step fail with "the file has changed on disk".
$proxy = "system.webServer/proxy"
Set-WebConfigurationProperty -PSPath $apphost -Filter $proxy -Name enabled -Value $true
Set-WebConfigurationProperty -PSPath $apphost -Filter $proxy -Name timeout -Value "01:00:00"
Set-WebConfigurationProperty -PSPath $apphost -Filter $proxy -Name responseBufferLimit -Value 0
"enabled  proxy (timeout 1h, no response buffering)"

"--- Site"
if (-not (Test-Path (Join-Path $SiteDir "index.html"))) { throw "$SiteDir has no index.html - publish the frontend first (DEPLOYMENT.md step 4)." }
if (-not (Get-Website -Name $SiteName)) {
    if ($CertThumbprint) {
        New-Website -Name $SiteName -PhysicalPath $SiteDir -HostHeader $HostName -Port 443 -Ssl -SslFlags 1 | Out-Null
    } else {
        New-Website -Name $SiteName -PhysicalPath $SiteDir -HostHeader $HostName -Port 80 | Out-Null
    }
    "created  $SiteName -> $SiteDir"
} else {
    "exists   $SiteName"
}
if ($CertThumbprint) {
    $binding = Get-WebBinding -Name $SiteName -Protocol https -HostHeader $HostName -Port 443
    if (-not $binding) {
        New-WebBinding -Name $SiteName -Protocol https -HostHeader $HostName -Port 443 -SslFlags 1
        $binding = Get-WebBinding -Name $SiteName -Protocol https -HostHeader $HostName -Port 443
    }
    $binding.AddSslCertificate($CertThumbprint.Replace(" ", ""), "My")
    "bound    https://$HostName with certificate $CertThumbprint"
} else {
    "WARNING  http only (port 80). Re-run with -CertThumbprint once IT installs the certificate."
}

"--- Sign-in"
Set-WebConfigurationProperty -PSPath $apphost -Location $SiteName -Filter "system.webServer/security/authentication/anonymousAuthentication" -Name enabled -Value $false
Set-WebConfigurationProperty -PSPath $apphost -Location $SiteName -Filter "system.webServer/security/authentication/windowsAuthentication" -Name enabled -Value $true
"set      Windows Authentication on, anonymous off"

$authz = "system.webServer/security/authorization"
# Drop the inherited "Allow All Users" rule for this site, then allow only the group.
$rules = Get-WebConfiguration -PSPath $apphost -Location $SiteName -Filter "$authz/add"
if ($rules | Where-Object { $_.users -eq "*" -and $_.accessType -eq "Allow" }) {
    Remove-WebConfigurationProperty -PSPath $apphost -Location $SiteName -Filter $authz -Name "." -AtElement @{ users = "*"; roles = ""; verbs = "" }
}
if (-not ($rules | Where-Object { $_.roles -eq $AllowedGroup })) {
    Add-WebConfigurationProperty -PSPath $apphost -Location $SiteName -Filter $authz -Name "." -Value @{ accessType = "Allow"; roles = $AllowedGroup }
}
"allowed  $AllowedGroup only"

"--- Signed-in user to backend"
# App_Code\RemoteUserModule.cs needs a managed (.NET v4.0) Integrated app pool.
$pool = (Get-Item "IIS:\Sites\$SiteName").applicationPool
Set-ItemProperty "IIS:\AppPools\$pool" -Name managedRuntimeVersion -Value "v4.0"
Set-ItemProperty "IIS:\AppPools\$pool" -Name managedPipelineMode -Value "Integrated"
"set      app pool $pool to .NET CLR v4.0, Integrated"

""
"Done. Test from your own PC: open the site, sign in, refresh a tool page, run a small job."
