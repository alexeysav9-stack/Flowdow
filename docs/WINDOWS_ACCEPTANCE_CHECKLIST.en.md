**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](WINDOWS_ACCEPTANCE_CHECKLIST.md) | [⬅️ README](../README.md)

# Flowdow Windows Acceptance Checklist

> End-to-end acceptance checklist for validating Desktop (`desktop`) and LAN (`lan`) builds of Flowdow on clean Windows 10 / 11 VMs and in CI.

---

## Version 0.5.0 checks

- [ ] While offline, create a template, insert a column and save a new version.
- [ ] Import an XLSX with masks `00000`, `dd.mm.yyyy`, `0.00`. Verify `00123`, `22.12.2026`, `1234,50`.
- [ ] Select only row five. Open and download a sample DOCX. Confirm that history has not changed.
- [ ] Generate the batch and compare the sample values with the final document.

## 1. Automated Verification (CI / Pre-Release)

All automated checks must pass prior to cutting a release:

```powershell
# Lint & code formatting
ruff check .
ruff format --check .

# Automated test suite (including Stages 1–6)
$env:DB_ENGINE="django.db.backends.sqlite3"
pytest
```

To verify PostgreSQL concurrency and external DB mode:
```bash
pytest tests/test_modules/test_audit_concurrency.py tests/test_stage1_backend_runtime.py tests/test_stage6_acceptance.py
```

Automated release workflow: [`.github/workflows/release-windows.yml`](../.github/workflows/release-windows.yml) (`windows-latest` → portable bundle + `python -m packaging.verify_bundle` + Inno Setup `dist/Flowdow-Setup.exe` + silent install/shortcut verification + `SHA256SUMS.txt` + publishing to [GitHub Releases](https://github.com/alexeysav9-stack/Flowdow/releases/latest)).

---

## 2. Manual VM Acceptance Scenarios (Windows 10 / 11)

### Scenario A. Standard User Without Admin Rights or Internet Access
1. Disconnect the test VM from the internet (or block outbound connections).
2. Download `Flowdow-Setup.exe` and run it as a standard non-administrator user:
   - Confirm the installer does not prompt for UAC (`PrivilegesRequired=lowest`) and installs into `%LOCALAPPDATA%\Programs\Flowdow`.
3. Launch Flowdow from the **Start Menu** or **Desktop** shortcut:
   - Verify **no black console window appears** (`pythonw.exe -m launcher.gui`).
   - In the first-run wizard, choose **This PC Only (`desktop`)**.
   - Browser or WebView opens `/setup/`. Create an organization and administrator account, verify redirect to the dashboard, and confirm revisiting `/setup/` returns `404`.
   - Upload a `.docx` template and spreadsheet from `examples/`, generate a `.docx` batch, and verify in DevTools → Network that zero external requests occur.
4. Close the launcher window and verify:
   - The app minimizes cleanly to the system tray and restores when clicked.
   - Clicking **Exit** from the tray terminates `waitress` and releases the TCP port cleanly.

### Scenario B. Cyrillic, Spaces, and Special Characters in Paths
1. Install Flowdow into a path such as `C:\Users\<Имя Пользователя>\Программы #1\Флоудоу Профи (2026)`.
2. Configure a custom data folder containing Cyrillic characters and `#`/spaces (e.g., `FLOWDOW_DATA_DIR=C:\Данные Организации #2\Флоудоу`) and start the server:
   - Verify migrations, `/health/`, template uploads, DOCX generation, `collect_diagnostics()`, and ZIP backup/restore succeed without URI or encoding errors.

### Scenario C. Organization LAN Server (`lan`), UAC, Firewall & Reboot
1. Switch the launcher to **Organization Server (LAN)**.
2. Click **Configure Auto-Start & Network**:
   - Confirm the Windows UAC dialog appears **only once**.
   - Verify the service via PowerShell (`Get-Service FlowdowServer`): `Status = Running`, `StartType = Automatic`.
   - Verify firewall rule (`Get-NetFirewallRule -DisplayName 'Flowdow Server'`): `Direction = Inbound`, `Action = Allow`, `Profile = Private, Domain` (`Public` is **never** allowed), `LocalPort = <chosen port>`.
3. Exit the GUI launcher and confirm `FlowdowServer` **keeps running** in the background.
4. Reboot Windows (`Restart-Computer`) and confirm Flowdow becomes reachable automatically before any user signs in.
5. From another PC on the same LAN, open the copied `http://<IP>:<port>` URL:
   - Before setup completion, remote peers receive the token prompt (`403`) until entering the `.setup_token` from the launcher; after initialization, staff sign in normally.
6. *(Negative SMB check):* setting `FLOWDOW_DATA_DIR=\\server\share\flowdow` or mapped network drive `Z:\` is rejected before startup with a clear local-disk SQLite error.
7. *(Optional External PostgreSQL):* open **Service & DB...**, pick PostgreSQL, enter host/port/credentials, click **Test Connection**, then **Save & Apply** — verify migrations succeed, `/health/` reports `healthy`, and passwords are excluded from diagnostics.

### Scenario D. In-Place Upgrade & Clean Uninstall
1. Create an organization, templates, datasets, and generated documents under `media/`.
2. Without manually stopping the tray/service, run a newer `Flowdow-Setup.exe` over the existing install:
   - Confirm `launcher.packaging_hooks stop-before-update` stops the running instance/service, updates `python\` and `app\`, and restarts an `Automatic` service cleanly.
   - Confirm all templates, database records, users, and `.secret_key` inside `%LOCALAPPDATA%\Flowdow` / `%PROGRAMDATA%\Flowdow` are preserved and `/setup/` stays locked (`404`).
3. Uninstall via Windows Installed Apps → confirm `{app}` is removed while `%LOCALAPPDATA%\Flowdow` / `%PROGRAMDATA%\Flowdow` user data remains intact.


### Scenario E. Editor, formats and trial DOCX

1. With internet access disabled, create a template in the editor, insert a table column and system field. Save a draft and then an active version.
2. In field rules, choose a date, amount or code format. Check a valid value and the error for an incompatible value.
3. Select rows in the wizard, open and download a trial DOCX, and verify substitutions match. Check that history stays unchanged until launch.
4. Generate the selected rows, download the ZIP and compare the trial and final document.
