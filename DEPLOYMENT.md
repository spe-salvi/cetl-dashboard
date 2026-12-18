# Deploying the CETL Dashboard to Windows Server

This guide sets up the dashboard on the CETL Windows Server VM so the team can use it
in a browser, behind campus sign-in. It's written for whoever installs it: CETL staff
with local admin rights on the server, working with campus IT.

## How it fits together

```text
Browser --HTTPS + campus sign-in--> IIS  (site "CETL Dashboard")
                                     |-- /         -> C:\inetpub\dashboard      (the React pages, plain files)
                                     '-- /api/...  -> http://127.0.0.1:8000     (the backend service)
                                                          |
                                                          '--> Canvas (example.instructure.com)
```

- **Frontend:** `npm run build` turns the React app into static files, which are copied to
  `C:\inetpub\dashboard`. IIS serves them; no Node process runs after the build.
- **Backend:** FastAPI under uvicorn, run as the Windows service `cetl-dashboard`. It listens only on
  `127.0.0.1:8000`, so it can't be reached from the network directly; IIS forwards `/api/...` to it.
- **IIS** gives the dashboard its address, handles HTTPS and campus sign-in, and does the forwarding.
  The forwarding rules live in `frontend\public\web.config`, which every build copies along with the pages.

### Things this design depends on

- **No database server.** The dashboard keeps its small cache and its activity log in SQLite files. SQL Server Express
  is installed on the VM but the dashboard doesn't use it; you don't need to create a database or login.
- **Exactly one backend process.** Job progress, results and download links are kept in the
  backend's memory. Never run uvicorn with `--workers`. Restarting the service ends running
  jobs and discards finished results that haven't been downloaded.
- **The dashboard has no login of its own.** Anyone who reaches it can delete enrollments,
  publish courses and export every gradebook with the admin credentials in `.env`. It must only
  be reachable through the IIS sign-in (step 9) - don't share the address before that's done.
- **Automatic Canvas login uses a real browser** (Playwright's Chromium) on the server, for
  Gradebook Export, Teacher Activity Report and Accommodations Audit.
- **The backend's routes already start with `/api`.** The forwarding rule keeps the prefix
  (`/api/x` -> `http://127.0.0.1:8000/api/x`). Don't add a rule that strips it, and don't add
  rules in IIS Manager: `web.config` already has them.

## Folder layout

| Folder | Contents | Service account | Back up? |
| --- | --- | --- | --- |
| `C:\apps\dashboard` | The code, cloned from GitLab | Read | No (it's in GitLab) |
| `C:\apps\dashboard-data\data` | Tool data: Accommodations approved report, LPI files | Modify | **Yes** |
| `C:\apps\dashboard-data\cache` | SQLite cache of Canvas lookups | Modify | Optional |
| `C:\apps\dashboard-data\activity` | Activity log: who ran, cancelled, uploaded or downloaded what (one year kept) | Modify | **Yes** |
| `C:\apps\dashboard-data\permissions` | Who may use which tools (`permissions.json`, written by the Permissions page) | Modify | **Yes** |
| `C:\apps\dashboard-data\logs` | Daily logs (14 days kept) + service output | Modify | Optional |
| `C:\apps\dashboard-data\tmp` | Download archives; emptied each time the service starts | Modify | No |
| `C:\apps\dashboard-data\service-temp` | Chromium's scratch space during automatic login | Modify | No |
| `C:\apps\dashboard-config\.env` | Canvas token, admin password, MFA secret | Read (nobody else but admins) | **Yes, securely** |
| `C:\apps\dashboard-config\gitlab-credentials` | GitLab deploy token for automatic updates (step 10) | None (admins and SYSTEM only) | No (make a new token) |
| `C:\apps\playwright-browsers` | Chromium for the automatic Canvas login | Read | No |
| `C:\inetpub\dashboard` | The built React pages + `web.config` (IIS serves this) | - | No (rebuilt from code) |

The backend runs as the built-in account **`NT SERVICE\cetl-dashboard`**. Windows creates it
with the service; it has no password and no admin rights, and the scripts give it only the
access in the table. The code reads `CETL_DATA_DIR` (set in `.env`) to find the data folder,
and `CETL_ENV_FILE` (set by the service) to find `.env`, so updates never touch data or secrets.

## Before you start: confirm with IT

- [ ] **DNS name:** the final address (the server's own name, or an alias such as
      `dashboard.example.edu`). To see the server's full name, run
      `[System.Net.Dns]::GetHostEntry($env:COMPUTERNAME).HostName`.
- [ ] **HTTPS certificate:** IT is using its wildcard certificate. Ask them to install it in the
      server's **Local Computer > Personal** certificate store and tell you its **thumbprint**.
- [ ] **AD group** of people allowed to use the dashboard (e.g. `EXAMPLE\Dashboard Users`).
- [ ] **Firewall:** inbound **443** from the campus network (80 too, if you want to test before
      the certificate arrives).
- [ ] **Outbound internet from the server** to: `gitlab.example.edu`, `pypi.org` and
      `files.pythonhosted.org` (Python packages), `registry.npmjs.org` (frontend packages),
      `playwright.azureedge.net` / `cdn.playwright.dev` (Chromium), and `example.instructure.com`.
      If campus requires a web proxy, get its address.
- [ ] **Backups:** is the VM backed up? At minimum `C:\apps\dashboard-data\data`, `...\activity` and
      `C:\apps\dashboard-config\.env` need to be.

You don't need IT for the rest as long as your account is in the server's local
Administrators group (check with `whoami /groups`). Anything that reruns **SQL Server Setup**
would need IT's temporary "Debug programs" right again, but this guide doesn't touch SQL Server.

## Step by step

Unless noted, run commands in an **administrator PowerShell** on the server
(right-click PowerShell > Run as administrator).

### 1. Software (already installed)

Everything the dashboard needs is already on `dashboard-vm`: IIS with URL Rewrite and ARR,
**Python 3.11** (64-bit, for all users), **Git**, **Node.js** (only used to build the
frontend) and **NSSM** (runs the backend as a service), plus VS Code and Git Bash. Nothing
to install; to confirm, in a new PowerShell window:

```powershell
py -3.11 --version
git --version
node --version
```

The commands below assume NSSM is at `C:\Tools\nssm\win64\nssm.exe`; if it's somewhere
else, pass that path to `-NssmPath` instead.

**Only if the VM is ever rebuilt:** install Python 3.11 with **Install Python for all users**
and **Add Python to environment variables** ticked (the service can't use a per-user install
under `%LOCALAPPDATA%`), Git for Windows, Node.js 22 LTS, and NSSM from <https://nssm.cc>
unzipped to `C:\Tools\nssm`.

### 2. Create the folders

Get `deploy\setup-server.ps1` onto the server (copy it, or clone first - step 3 - and run it
from `C:\apps\dashboard\deploy`):

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned   # if PowerShell blocks the script
.\setup-server.ps1
```

It creates the folders in the table, locks down the config folder, sets `PLAYWRIGHT_BROWSERS_PATH`
machine-wide and writes a template `C:\apps\dashboard-config\.env`. Safe to re-run.
**Open a new PowerShell window afterwards** so the new environment variable applies.

### 3. Get the code

```powershell
git clone https://gitlab.example.edu/<group>/dashboard.git C:\apps\dashboard
```

Git asks for GitLab credentials. Use a GitLab **deploy token** (the clone token), not a person's
own login: if that person leaves, `update.ps1` can no longer pull. "GitLab deploy tokens" below
explains how to make one; enter its username, and paste the token as the password. Windows
remembers it in Credential Manager.

### 4. Install packages, Chromium and the frontend

```powershell
cd C:\apps\dashboard
py -3.11 -m venv .venv
.\deploy\update.ps1 -NoPull -NoRestart
```

`update.ps1` installs the Python packages (pinned in `requirements.txt`), downloads Chromium,
builds the frontend and copies it, with `web.config`, to `C:\inetpub\dashboard`.
It takes several minutes the first time.

### 5. Fill in the settings

Open `C:\apps\dashboard-config\.env` in Notepad (as administrator) and copy the values from a
working laptop `.env`: Canvas token, account ID, backdoor login URL, admin username/password,
TOTP secret. The variables are explained in `README.md` ("Configuration").

- The **Canvas token** should belong to a dedicated admin/service account, not a person's own
  Canvas login: a personal token stops working when that person's account is deactivated.

- Keep `CETL_DATA_DIR=C:\apps\dashboard-data`.
- **Don't** add `CACHE_PATH` or `LOG_DIR`; they would override the data folder.
- Add `DASHBOARD_ADMINS=EXAMPLE\yourname` (more names separated by `;`): who can always
  open the Permissions page. See "Permissions" under "Day to day".
- Add `DASHBOARD_AD_GROUP=EXAMPLE\Dashboard Users`: the same group as `-AllowedGroup`
  in step 8, so the Permissions page can load its members instead of typing them in.
- Save as **UTF-8** (not "UTF-8 with BOM").
- Move the values by a secure route (e.g. typed or pasted over Remote Desktop), not email or Teams.

### 6. Copy the tool data

Copy the contents of your laptop's data folder into `C:\apps\dashboard-data\data\`, so you have
`...\data\accommodations_audit\` and `...\data\lpi_management\`. The cache and logs don't need copying.

### 7. Install the backend service

```powershell
cd C:\apps\dashboard
.\deploy\install-service.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"
```

It creates the service, sets it to run as `NT SERVICE\cetl-dashboard`, grants that account
the folder access in the table, starts it and checks `http://127.0.0.1:8000/health`.
You should see `Service is running: /health returned 200.`

Optional manual check: open `http://127.0.0.1:8000/docs` in a browser **on the server** - the
FastAPI page listing every `/api/...` route means the backend works.

### 8. Create the IIS site

```powershell
cd C:\apps\dashboard
# Before the certificate arrives (temporary http on port 80):
.\deploy\setup-iis.ps1 -HostName "dashboard.example.edu" -AllowedGroup "EXAMPLE\Dashboard Users"

# Once IT has installed the certificate (re-run with its thumbprint):
.\deploy\setup-iis.ps1 -HostName "dashboard.example.edu" -AllowedGroup "EXAMPLE\Dashboard Users" -CertThumbprint "<thumbprint>"
```

Use your real DNS name and group. The script:

1. Installs the IIS features **Windows Authentication**, **URL Authorization** and **ASP.NET 4.x** if missing,
   and checks URL Rewrite and ARR.
2. Turns on the ARR proxy with a 1-hour timeout (long course-content and gradebook downloads)
   and **no response buffering** (otherwise live job progress freezes until the job ends).
3. Creates the site `CETL Dashboard` pointing at `C:\inetpub\dashboard`.
4. Turns on Windows Authentication, turns off anonymous access, and allows only the AD group.
5. Sets the site's app pool to **.NET CLR v4.0, Integrated**. IIS needs this (and ASP.NET) to run
   `App_Code\RemoteUserModule.cs`, published with the frontend, which tells the backend who is
   signed in. Without them **every** page errors once that `web.config` is published.

The Default Web Site can stay; the dashboard's binding has a host name, so they don't conflict.
Once https works, remove the temporary http binding (IIS Manager > site > Bindings) or leave it
and add an http-to-https redirect.

**Doing it by hand instead** (IIS Manager): server node > Application Request Routing Cache >
Server Proxy Settings > tick **Enable proxy**, set **Time-out** to 3600 and **Response buffer
threshold** to 0 > Apply. Sites > Add Website (name, physical path `C:\inetpub\dashboard`,
binding, host name, certificate). Site > Authentication: Windows on, Anonymous off.
Site > Authorization Rules: remove "Allow All Users", add Allow for the AD group.
Server Manager > Add Roles and Features > Web Server (IIS) > Application Development >
tick **ASP.NET 4.8** (4.x). Application Pools > the site's pool > Basic Settings > .NET CLR
**v4.0**, pipeline **Integrated**.

### 9. Check it works

1. On the server: `Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/health` -> 200.
2. From your PC: open `https://<dns name>` -> sign in if asked -> the home page lists the tools.
   (On campus PCs where IT puts the site in the Local intranet zone, there's no prompt.
   Off campus, staff need the VPN.) What to type is under "Signing in" below.
3. Open `https://<dns name>/api/cache/stats` -> JSON (proves `/api` forwarding works).
4. Open a tool page and press F5 -> the page reloads (not a 404).
5. Run something small with live progress (e.g. Canvas Tab Auditor on one term) -> progress
   updates as it runs.
6. Run Teacher Activity Report or Gradebook Export -> progress shows "Logging in to Canvas
   (automatic, with MFA)..." and continues, which confirms Chromium works under the service account.
7. Someone **not** in the AD group gets "401 Unauthorized" on both the home page and `/api/cache/stats`.
8. Open `https://<dns name>/api/whoami` -> `{"user": "EXAMPLE\yourname"}` (or similar). A
   `null` user means IIS isn't passing the name to the backend; see Troubleshooting.

### 10. Turn on automatic updates

From here on, the server can deploy whatever is merged into `main` on GitLab by itself.
Create a second **deploy token** for it, the auto-update token (see "GitLab deploy tokens" below:
name it e.g. `server auto-update`, scope `read_repository`), then:

```powershell
cd C:\apps\dashboard
.\deploy\install-auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"
```

It asks for the token's username and value, saves them to `C:\apps\dashboard-config\gitlab-credentials`
(Administrators and SYSTEM only), checks GitLab accepts them, and creates the scheduled task
**CETL Dashboard auto-update**, which runs `deploy\auto-update.ps1` as SYSTEM every 5 minutes.
(It needs its own copy of the token: the task runs as SYSTEM, which can't see the
credentials Windows saved for you in step 3.)

To check it: merge a small change into `main`, wait a few minutes, and read
`C:\apps\dashboard-data\logs\auto-update.log`. You should see `Deploying ...` and then `Deployed ...`.
To run it right away instead of waiting: `Start-ScheduledTask -TaskName "CETL Dashboard auto-update"`.

## Updating

**Merging into `main` deploys it.** With automatic updates on (step 10), the server picks up
a new commit on `main` within about 5 minutes, plus a few minutes to build. There is no automatic
testing, so check every change on your laptop **before merging**: run `pytest` in the project
folder, then `npm test` and `npm run build` in `frontend`. All three should pass. Work on a branch and
merge it when it's ready; in GitLab (Settings > Repository > Protected branches) allow only
Maintainers to merge or push to `main`.

What each automatic run does:

1. Fetches `main`. If nothing is new, it stops (and writes nothing to the log).
2. **Waits if someone is using the dashboard:** if a job is running, or one finished in the last
   15 minutes (its download would be lost on restart), it tries again on the next run.
3. Updates the code, Python packages and Chromium, rebuilds and republishes the frontend
   (`update.ps1 -NoPull -NoRestart`).
4. Checks for running jobs again, waits up to 2 hours for them to finish, then restarts the service.

If a step fails (a build error, say), the service keeps running the old backend and that commit isn't
retried; the log says `FAILED` and points to `auto-update-last-run.log`. Merge a fix and it deploys
as usual, or re-run the failed commit by hand:

```powershell
cd C:\apps\dashboard
.\deploy\auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe" -Force
```

`-Force` deploys straight away, without waiting for jobs.

- **Pause** automatic updates (e.g. during finals week): `Disable-ScheduledTask -TaskName "CETL Dashboard auto-update"`;
  resume with `Enable-ScheduledTask`. Turn them off for good with `.\deploy\install-auto-update.ps1 -Remove`.
- **Replace the token** (expired or revoked): `.\deploy\install-auto-update.ps1 -NssmPath "..." -NewToken`.
- **New settings**, if a change needs them, go in `C:\apps\dashboard-config\.env` by hand, *before*
  merging the change, since it goes live on its own.

**Updating by hand** (automatic updates off, or before step 10), from an administrator PowerShell on
the server at a quiet time (restarting ends running jobs):

```powershell
cd C:\apps\dashboard
.\deploy\update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe"
```

It pulls from GitLab, updates Python packages and Chromium, rebuilds and republishes the frontend,
and restarts the service. Data and `.env` are untouched.

## GitLab deploy tokens

The server reads the code from GitLab with **deploy tokens**, not anyone's own GitLab login, so
updates keep working when people leave. A deploy token can only read this one project; it can't
push or see anything else. The server uses two:

| Token | Used by | Saved in |
| --- | --- | --- |
| Clone token (e.g. `server clone`) | `git pull` and `update.ps1` when *you* run them (step 3, "Updating by hand") | Windows Credential Manager of the admin who ran them, entry `git:https://gitlab.example.edu` |
| Auto-update token (e.g. `server auto-update`) | The **CETL Dashboard auto-update** task, which runs as SYSTEM (step 10) | `C:\apps\dashboard-config\gitlab-credentials` |

They're separate because the scheduled task runs as SYSTEM and can't see the credentials Windows
saved for you. Making, setting or replacing either one never touches `.env` or the data folder.

### Create a token

You need the **Maintainer** or **Owner** role on the project.

1. In GitLab, open the project (`<group>/dashboard`) and go to
   **Settings > Repository**, then expand **Deploy tokens**.
2. Click **Add token** and fill in:
   - **Name:** what it's for, e.g. `server auto-update` or `server clone`.
   - **Expiration date:** optional. Leave it blank for a token that never expires, or set a date
     and put a reminder in a shared calendar to replace it before then (see "Replace a token").
   - **Username:** leave blank. GitLab makes one like `gitlab+deploy-token-12`.
   - **Scopes:** tick **`read_repository`** only.
3. Click **Create deploy token**. GitLab shows the **username** and the **token** once. Copy
   both straight into the server step below (over Remote Desktop), or into the team's password
   manager. You can't see the token again after you leave the page; if it's lost, make a new
   one.

### Set the auto-update token

In an **administrator PowerShell** on the server:

```powershell
cd C:\apps\dashboard
.\deploy\install-auto-update.ps1 -NssmPath "C:\Tools\nssm\win64\nssm.exe" -NewToken
```

It asks for the username (`gitlab+deploy-token-…`) and the token (typing doesn't show), saves
them to `C:\apps\dashboard-config\gitlab-credentials`, and checks GitLab accepts them: it ends
with `checked  GitLab accepts the token`, or stops with "GitLab did not accept the deploy token"
(a typo, or the wrong scope: run it again). The first time, leave off `-NewToken`; it asks
anyway and also creates the scheduled task (step 10).

To check the task can use it: `Start-ScheduledTask -TaskName "CETL Dashboard auto-update"`, wait a
minute, and read `C:\apps\dashboard-data\logs\auto-update.log`. A `git fetch failed` line means the
token still isn't working. No new line at all is fine: it means nothing new was on `main`.

### Set the clone token

Signed in to the server as yourself, in an administrator PowerShell:

1. Remove the old saved login, if there is one:

   ```powershell
   cmdkey /delete:git:https://gitlab.example.edu
   ```

   ("Element not found" just means nothing was saved.) Or use Control Panel > Credential Manager >
   **Windows Credentials** and remove `git:https://gitlab.example.edu`.
2. Make Git ask again:

   ```powershell
   cd C:\apps\dashboard
   git pull
   ```

3. When Git asks you to sign in, enter the token's **username** (`gitlab+deploy-token-…`) and
   paste the **token** as the password. If a sign-in window offers a choice, pick the
   username/password option, not "Sign in with your browser", which would save your own login.

Windows saves it for your account only. Another admin who runs `update.ps1` by hand does these same
steps once under their own login.

### Replace a token

When a token is expiring, was revoked, or might have been seen by someone who shouldn't have it:

1. **Create** a new token (above).
2. **Set** it on the server (above).
3. Check it works (the auto-update check above, or a `git pull` for the clone token).
4. Back on the GitLab **Deploy tokens** page, click **Revoke** on the old token. Revoke only after
   the new one works; the old one stops working straight away.

If the auto-update token stops working, the dashboard keeps running the code it has; new merges
just don't go live, and `auto-update.log` says `git fetch failed`.

## Signing in

The browser shows its own sign-in box (Windows Authentication), not the campus SSO
page. Type:

- **Username:** the **entire** campus email address, e.g. `jdoe@example.edu`. Just
  `jdoe` or `EXAMPLE\jdoe` doesn't work.
- **Password:** the same password as campus SSO.

A wrong username format looks the same as a wrong password: the box just comes back.
Someone who signs in correctly but isn't in the AD group gets "401 Unauthorized".

## Day to day

- **Logs:** `C:\apps\dashboard-data\logs\elearning_YYYY-MM-DD.log` (what the tools did, errors
  with details), `service-output.log` (backend start/stop and crashes) and `auto-update.log`
  (each automatic deploy, wait or failure).
- **Service:** `Restart-Service cetl-dashboard`, or Services > "CETL Dashboard".
- **Activity:** the **Activity** page (header link) shows who started, cancelled, uploaded,
  deleted or downloaded what, and how each run ended, for the last year; it can be filtered
  and downloaded as CSV. Once permissions are enforced, only admins can see it.
- **Permissions:** the AD group still decides who can reach the dashboard; the **Permissions**
  page (header link, admins only) decides which tools each person can use. Roles are sets of
  tools, and each tool belongs to one role (or none: admins only). The home page, sidebar and
  Tool Guide group the tools by these roles, so moving a tool to another role on this page also
  moves it there; tools in no role show under "Other tools". The office's roles (Assistant Dean,
  Dean, Instructional Designer, Instructional Technologist (Admin), Online Academic Advisor,
  SWOP) are there the first time the page opens. Add people, give them roles, then tick
  **Enforce permissions** and Save. Until then everyone
  can use every tool. Once on, someone not listed (e.g. a new hire just added to the AD group)
  gets no tools until an admin adds them, and only admins can open Activity or clear the shared
  cache (the Invalidate buttons on the home page). People are listed by sign-in name,
  `EXAMPLE\username`, as the Activity page shows it.
  - **Admins** are the people in `DASHBOARD_ADMINS` in `.env` (always admins; restart the service
    after changing it) plus anyone with a role marked Admin. Admins can use every tool.
  - **People from AD:** with `DASHBOARD_AD_GROUP` set, the dashboard can read the group,
    including groups inside it but not disabled accounts. The Permissions page then shows
    display names next to sign-in names and flags listed people who have left the group (it
    never removes anyone), and the Activity page's person filter offers everyone in the group.
    The page no longer has a button to load the group: add a new hire with **Add person** (the
    box suggests names from the group). To read the group again, e.g. after people join or
    leave, run this in PowerShell as a dashboard admin:
    `Invoke-RestMethod -Method Post -UseDefaultCredentials http://dashboard-server.example.edu/api/directory/sync`
    (it updates names and flags; it doesn't add anyone to the page). It reads AD as the server's computer account (that's how the service's virtual account,
    `NT SERVICE\cetl-dashboard`, reaches the network), so no password is needed, and it never changes AD. Each read is on
    the Activity page. The last result is kept in
    `C:\apps\dashboard-data\permissions\directory.json`.
  - **Locked out?** If no admin can get in, add yourself to `DASHBOARD_ADMINS` and restart the
    service. To switch permissions off entirely, stop the service, delete or rename
    `C:\apps\dashboard-data\permissions\permissions.json`, and start it again.
- **Memory:** finished jobs stay in memory until the service restarts. A weekly restart
  (e.g. a scheduled `Restart-Service cetl-dashboard` early Sunday morning) keeps it tidy.
- **Backups:** include `C:\apps\dashboard-data\data`, `...\activity`, `...\permissions` and `C:\apps\dashboard-config\.env`
  (the latter in a secure location - it holds the Canvas admin credentials).
- **Rotating the Canvas password, token or MFA secret, or switching accounts:** update
  `C:\apps\dashboard-config\.env`, then `Restart-Service cetl-dashboard`. Step-by-step
  (including how to get an account's MFA secret key) in `README.md`, "Changing the Canvas
  credentials".
- **Someone needs access, or leaves:** add or remove them in the AD group from step 8
  (e.g. `EXAMPLE\Dashboard Users`; ask IT if CETL can't edit the group itself). It
  takes effect at their next sign-in and nothing on the server changes. Off campus they also
  need the VPN. Tell them to sign in with their entire email address (see "Signing in" above). Someone who has left should also come out of the local Administrators group
  and the GitLab project if they were in them.
- **Certificate renewal:** when IT renews the wildcard certificate, get the new thumbprint and
  re-run `setup-iis.ps1` with the same `-HostName` and `-AllowedGroup` and the new
  `-CertThumbprint` (it rebinds the https site to the new certificate), or change the
  certificate on the site's https binding in IIS Manager. Then open `https://<dns name>` to check.
- **GitLab deploy tokens:** there are two (clone and auto-update). If either has an expiry date,
  replace it before then; see "GitLab deploy tokens" > "Replace a token".
- **Who can change it:** anyone in the server's local Administrators group (service, `.env`,
  logs) and anyone with Maintainer access to the GitLab project (code). Keep at least two people
  in each.

## Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `python` / `py` not recognized | Window opened before the install, or per-user install | New window; reinstall Python "for all users" with PATH ticked |
| Script won't run: "running scripts is disabled" | Execution policy | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`, then retry |
| `pip`, `npm` or `playwright install` hangs or fails to download | No outbound internet / proxy needed | Ask IT (see "Before you start") |
| Page loads but every tool shows errors; `/api/...` gives **502** | Backend service isn't running | `Get-Service cetl-dashboard`; read `service-output.log` |
| `/api/...` returns **404** from IIS | ARR proxy not enabled | Re-run `setup-iis.ps1`, or step 8 by hand |
| Progress panel freezes until the job finishes | IIS buffering the progress stream | Re-run `setup-iis.ps1`; confirm `web.config` is in `C:\inetpub\dashboard` |
| Every page gives a **500** error mentioning `RemoteUserModule`, a module, or `App_Code` | ASP.NET 4.x not installed, or the app pool is "No Managed Code" / Classic | Re-run `setup-iis.ps1`, or set both up by hand (step 8) |
| A person sees "No access" or a tool is missing from their home page | Permissions are enforced and none of their roles include it | An admin adds the tool to one of their roles (Permissions page); they reload the page |
| Reading the AD group: "AD group not found" | `DASHBOARD_AD_GROUP` doesn't match the group's name | Use the name as in `-AllowedGroup` (step 8), e.g. `EXAMPLE\Dashboard Users`, and restart the service |
| Reading the AD group: another error | The service's account can't read AD (rare; some domains restrict it) | Test on the server with the `[adsisearcher]` lines in `api/directory.py`; or run the service as a domain account that can read the group |
| Permissions page: "No dashboard admins are set up yet" | `DASHBOARD_ADMINS` missing from `.env` | Add it (step 5) and restart the service |
| `/api/whoami` shows `"user": null` on the server | The user module isn't running | Check `C:\inetpub\dashboard` has `App_Code\RemoteUserModule.cs` and `web.config` lists it under `<modules>`; `update.ps1 -NoPull -NoRestart` republishes both |
| Refreshing a tool's page gives **404** | `web.config` missing from the site folder | Re-run `update.ps1 -NoPull -NoRestart` |
| Everyone gets **401**, even group members | Group name typo, or users not yet in the group | Check Authorization Rules; group changes need a sign-out/in |
| "Automatic Canvas login failed ... Executable doesn't exist" | Chromium not where the service looks | Re-run `update.ps1 -NoPull -NoRestart` in a new admin window, then restart the service |
| "Canvas is asking for an MFA code but CANVAS_ADMIN_TOTP_SECRET is not set" | Missing value in `.env` | Fill it in, restart the service |
| Upload fails with **413** | File over 200 MB | Raise `maxAllowedContentLength` in `frontend\public\web.config`, redeploy |
| Settings seem ignored; first `.env` value missing | `.env` saved with a BOM | Re-save as UTF-8 without BOM, restart |
| A merged change never goes live; log says `git fetch failed` | Deploy token expired or revoked, or no network | `.\deploy\install-auto-update.ps1 -NssmPath "..." -NewToken` |
| A merged change never goes live; log says `Waiting to deploy` | A job is running or just finished | Normal; it deploys once the dashboard is idle. `auto-update.ps1 -Force` to deploy now |
| Log says `FAILED: git could not fast-forward` | Someone edited or committed code on the server | Commit the change through GitLab instead; on the server, `git status`, then `git checkout -- .` or `git reset --hard origin/main` |
| Log says `FAILED: update.ps1 exited with ...` | Build or package install failed | Read `auto-update-last-run.log` / `.err.log`; fix, merge, or re-run with `-Force` |
| Service won't start: "logon failure" | Group Policy blocks "Log on as a service" for the account | Ask IT to allow `NT SERVICE\cetl-dashboard` (or use a domain account: `install-service.ps1 -ServiceAccount DOMAIN\name`) |

## Local development

Developer laptops use the same layout: `CETL_DATA_DIR` in the laptop's `.env` points at a folder
outside the code (e.g. `C:\cetl-dashboard-data`), so OneDrive never syncs the cache or logs.
Run the backend with `PYTHONPATH=shared uvicorn api.main:app --reload` and the frontend with
`npm run dev` in `frontend`; Vite forwards `/api` to port 8000. The `deploy\` scripts and
`web.config` aren't used locally.
