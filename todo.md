# Pardus GP Client (`pardus-gp`) — Python wrapper for the GlobalProtect CLI

## Software design

### 1. Goal & scope
- **Why:** the official GlobalProtect UI on Linux is currently broken. pardus-gp gives Pardus users a working
  way to use GlobalProtect: a Python API, a command-line tool, a terminal app and a desktop app. It is a community tool,
  not a course/graduation project: no external deadlines or required deliverables.
- Wrap the Palo Alto GlobalProtect Linux CLI (`/usr/bin/globalprotect`). **Four parts**, all on one core:
  1. **Python library** `pardus_gp`: typed API (the core)
  2. **CLI** `pardus-gp <command>`: one-shot commands for scripts and quick use
  3. **TUI** `pardus-gp --tui`: full-screen interactive terminal app (menus, live status, keyboard navigation,
     **mouse clicks**: every button/menu item/field is clickable; everything also works keyboard-only)
  4. **GUI** `pardus-gp --gui`: **GTK 4 + libadwaita** desktop app in ordinary windows, **no tray icon**.
     Closing the window asks first, then quits and leaves the VPN connection as it is (like the TUI)
- CLI, TUI and GUI contain no GlobalProtect logic of their own: they only call the library.
- **Copyright and About (#42):** every frontend shows `© TÜBİTAK BİLGEM` (`utils.APP_COPYRIGHT`) and the
  same About text (`output.about_lines(name, version)`: name and version, what it is, copyright, license).
  CLI: `pardus-gp about` prints those lines with the GlobalProtect client's version as the second line
  (`-m`: JSON `type: about`); if the client cannot be asked (missing, busy) the line says why and `about`
  still succeeds. `--version` prints only `pardus-gp <version>`. TUI: a copyright line
  above the key footer on every full screen (#50); F1 or a click on it opens the About dialog. GUI (#51): the same
  copyright line at the bottom of the main window (a click opens About) and libadwaita's About dialog with the
  same text.
- Non-goals (for now): reimplementing the VPN protocol; Windows/macOS support.
- **Single user, no user switching:** library, CLI and GUI always run `globalprotect` as the user who started them.
  No `run_as`, no user picker, no sudo/pkexec helper, even when that user has root rights. Reason: the
  GlobalProtect agent (`PanGPA`) is per-user and listens on the fixed port `127.0.0.1:4769`, one per machine.
  Running pardus-gp as root is not supported. While the agent runs for another user, every command says so
  (`GPOtherUser`, #62) and the apps keep Connect and Disconnect off; pardus-gp never takes the agent over.

**Names**

| What | Name |
|------|------|
| Product / window title | Pardus GP Client |
| Copyright line (all frontends, not translated) | © TÜBİTAK BİLGEM |
| PyPI distribution | `pardus-gp` |
| Python import package | `pardus_gp` |
| CLI / TUI / GUI launcher | `pardus-gp`, `pardus-gp --tui`, `pardus-gp --gui` |
| Debian package (library, CLI, TUI, GUI) | `pardus-gp` (one package, its own venv in `/usr/lib/pardus-gp`) |
| Desktop entries / app id | `tr.org.pardus.PardusGP` (GUI), `tr.org.pardus.PardusGP.Terminal` (TUI) |

- "GlobalProtect" is a Palo Alto Networks trademark: the product name does not use it. README and About box
  say: *"Pardus GP Client is a client for Palo Alto Networks GlobalProtect. It is not affiliated with or
  endorsed by Palo Alto Networks."*

### 2. Environment (observed on the dev machine, 2026-12-14)
- **Target OS: Pardus based on Debian 13 (trixie)**, system Python 3.13.
- Dev machine OS: Pardus GNU/Linux 23.5 (yirmiuc, Debian 12, system Python 3.11). Dev Python: 3.14.2 (`.venv`).
- GlobalProtect package `globalprotect` 6.2.8-1057, installed in `/opt/paloaltonetworks/globalprotect/`.
- Services: `gpd.service` (PanGPS, system daemon) and `gpa.service` (PanGPA, user agent), both running.
- **The installed package is the UI build.** `globalprotect help` only offers:
  - `collect-log`
  - `import-certificate`
  - `launch-ui [--recover]`
  - `show --version`

  `connect`, `disconnect`, `show --status` and `show --details` are **not available**. They exist
  only in the CLI-only package.
- **Decision (2026-12-14): target the CLI-only GlobalProtect package.** The UI build must be
  replaced by the CLI-only build on dev/target machines; pardus-gp replaces the official UI (§3). The wrapper still detects the UI build
  and raises `GPCommandUnavailable` with a clear message.
- `globalprotect-openconnect` 2.5.1 (`gpclient`) is also installed. It is a possible alternative backend.
- Possible status sources: `PanGPS.log`, `pan_gp_event.log`, `pangps.xml` in the install dir.

### 2a. CLI-only build, as recorded (2026-12-14, Pardus 25.2 VM)
Fixtures: `tests/fixtures/cli-6.2.8-1057/` (raw output, `man.txt`, two `connect` transcripts).
- Install: `apt install ./GlobalProtect_deb-6.2.8.1-1057.deb`; package `globalprotect`, the same name as the
  UI build (confirmed). Starts `gpd` (PanGPS, root) and `gpa` (PanGPA, user).
- `globalprotect` with no command enters an **interactive prompt mode** and waits: never run it bare.
- `help` lists 14 commands as `  name  -- description`, with ANSI underline codes even without a terminal; it
  lists **no options**. Options come from `man globalprotect`, kept as a per-release table (§10, #6).
- **Exit code is always 0**, also on errors. Errors are text: `Error: …`, `Cannot parse command line.` (unknown
  command, differs from the UI build), `Wrong usage, …`, `Usage: …`, or **empty output** (`show --bogus`).
  `_check` reads them (#7): `Error: …` → `GPCommandFailed` (with `reason`); `Wrong usage`/`Usage:`/
  `Unknown debug level.` → `GPUsageError`; empty `show --x` output → `GPCommandFailed`. `help` (starts with
  `Usage: globalprotect`) and `show --error` (prints `Error: …`) are data: only rejection and exit code count.
  `Configuration was not downloaded, …` → `GPNotConnected(GPCommandFailed)` (#17).
- **One CLI session at a time** (#41): while a `globalprotect` command runs (e.g. a `connect` waiting at a
  prompt), every other command, `show --status`, `show --error`, `help` and `disconnect` included, prints
  `Unable to establish a new GlobalProtect connection as a GlobalProtect connection is already established
  …` and exits with **code 1**. `_check` → `GPBusy(GPCommandFailed)`, code `busy`, for every command.
- **One user at a time** (#62): `PanGPA` rejects a CLI whose uid is not its own ("uid did not match gpi's
  uid"). Every command that asks it (`show --status`, `--error`, `--details`, `connect`, …) prints
  `GlobalProtect is running for user <name>.` and `Please logout and and login back as the intended user to
  use the agent.`, exit code **0**; `show --version` and `help` still work. `_check` →
  `GPOtherUser(GPCommandFailed)`, code `other_user`, with `user`, for every command, `show --error` too.
  Recorded on the VM: a second user's own `gpa.service` starts `PanGPA`, which exits 0 at once while the
  port is taken and is not restarted; once the first user's agent stops, the second user's
  `systemctl --user restart gpa` (or a new login) makes it theirs, and the first user is refused instead.
  A user reached with `su`, `su -` or `sudo -u` has no user manager, so no agent at all.
- Many outputs start with a spinner clear `\r` + spaces + `\r`; parsers must drop it.
- `show --status` → `GlobalProtect status: Disconnected` (fresh install) or `GlobalProtect status: OnDemand mode.`
  (after a connect and a disconnect); `status()` reads both as DISCONNECTED (#22). During a connect it shows
  the step: `Discovering network...` → CONNECTING (#29). `show --error` with nothing remembered prints
  `No error.` → `last_error()` None (#28);
  A connect stopped at a prompt (process ended) left the agent in `Discovering network...` until a
  `disconnect`; `connect()` now disconnects itself after such a failure (#30); `--details`/`--statistics` print `Key: value`
  lines with empty values when disconnected. `show --error` keeps the last error, even after the attempt
  ended and already on a fresh install (`Invalid portal address…`); it is history, not state (#14).
- `connect` to an untrusted portal asks `Do you want to continue(y/n)?` after a multi-line warning; the CLI
  echoes the answer itself (`(y/n)?n`) even with terminal echo off. Answering `n` exits 0 with no error line;
  a non-GlobalProtect host gives `Error: Cannot connect to GlobalProtect Portal.`. A failed connect does not
  write `pangpa.xml`.
- `connect` has **no `--ssl-only`**; SSL-only is `set-config --ssl-only [yes|no]` (usage text; the man page says
  a toggle). `show --ssl-only` → `no(Not allowed to change)`. `ssl_only()` reads it. Tried on the VM (#12): the
  bare `set-config --ssl-only` gets the usage text; `… yes`/`… no` are parsed and, with the portal locking
  it, print `Set ssl-only is failed, error is  Not allowed from portal.` (exit 0). `set_config(ssl_only=…)`
  reads that line → `GPNotAllowed`; the success output is not recorded yet.
- `disconnect` takes `--reason`, `--passcode`, `--ticket`; without a configuration it prints
  `Configuration was not downloaded, cannot be disconnected.` (exit 0) → `GPNotConnected` (#17).
  `disconnect()` (#13): `--reason`/`--ticket` on the command line; the passcode only answers a passcode
  prompt (never argv). Whether the CLI asks for it when `--passcode` is left out is not recorded yet (#18).
- `PtyRunner` works against it: prompt found, answered, no processes left behind. The test suite passes on
  the VM's Python 3.13.5.
- **Findings are filed as GitHub issues #1–#15** (mshemuni/pardus-gp); bugs and enhancements are fixed only
  through issues, never directly. Bugs: #1 help `--` read as option, #2 `Cannot parse command line.`
  not detected, #3 `connect --ssl-only` does not exist, #4 spinner clears, #5 ANSI codes, #7 errors only as
  text, #8 bare `globalprotect` hangs, #9 declined certificate looks like success. Enhancements: #6 options
  table, #11 record a real login, #12 `set_config()`, #13 `disconnect()` options, #14 stale `show --error`.
  Question: #10 does the CLI echo secrets. Docs: #15 gettext.
- Through `PtyRunner` the password and the OTP are **not** echoed; the username and `y`/`n` are, by the CLI
  itself (#10).
- After a login, `connect --portal <other>` sends the saved credentials of the remembered portal to the other
  host without a prompt, even with `--username` (then the new name with the old password); `remove-user` (asks
  `(y/n)?`, prints `Saved user credentials removed successfully.`) stops it (#21, probed with fake portals).

### 3. Requirements
**Functional**
- **Support every `globalprotect` subcommand and option** (see §10 Command reference)
- MFA during `connect`: answer SMS / authenticator-app challenges (`OTP:`, `Challenge:`, …) asked by the CLI at runtime
- **Status-change detection** (`StatusWatcher`, used by GUI, TUI and notifications):
  - **Source of truth: `show --status`.** A change = the parsed `ConnectionState` differs from the last one;
    then `on_change(old, new)` is called. `show --error` never sets the state (it keeps old errors, #14).
  - **Adaptive polling:** every 1–2 s while CONNECTING/DISCONNECTING, every 10 s while CONNECTED/DISCONNECTED;
    immediately after our own actions (`connect()`, `disconnect()`, …). Intervals are settings.
  - **Event log as a doorbell only:** `os.stat()` the mtime of
    `/opt/paloaltonetworks/globalprotect/pan_gp_event.log` every 1 s; if it changed, poll `show --status` now.
    We **never parse the log's text** (free-text English lines, US dates, undocumented). Missing/rotated log →
    polling alone still works.
  - Stdlib only (no inotify dependency); runs in its own thread, stops cleanly.
  - Built (#36): `watcher.py`, `StatusWatcher(client, on_change, on_error=…, fast_interval=1.5,
    slow_interval=10, doorbell_interval=1, event_log=…)`, `start()`/`stop()`/`poll_now()`, context manager.
    `on_change(None, status)` once at the start, so a UI gets its first state the same way. UNKNOWN counts as
    changing (fast polls). The doorbell compares (mtime, size, inode) and also rings when the log appears.
    Handlers run in the watcher's thread; their exceptions are logged, not raised. `check()` does one round
    and returns the wait, so tests use a fake clock and `stat` without threads. Intervals as settings: left
    for the settings screen (#39). On the VM (read-only, while connected): first poll after 1.5 s, the event
    log is readable by the user, `stop()` waits for a poll in progress (~1 s).
  - `on_busy(GPBusy)` (#41): a poll refused because another `globalprotect` command runs is not an error:
    `on_error` is not called, the last status is kept and polling is fast until the client answers.
  - `on_other_user(GPOtherUser)` (#62): a poll refused because the agent runs for another user. It lasts
    until they log out, so polls stay slow and it is logged once; without the handler `on_error` gets it.
  - After a failed or busy poll, the next good poll is always reported, even with the same state (#40),
    so frontends can put their status back. Frontends notify only when `old.state` differs from `new.state`.
- Detect which commands the installed client supports (UI build vs CLI build)
- **Minimum GlobalProtect client: 6.2.8** (6.2.8-1057 is the tested version). Checked with `show --version`;
  older → `GPUnsupportedVersion`. Also covers SAML via CLI (needs ≥ 6.2.1).
- **Notifications** on state changes: Connected, Disconnected, Connecting failed, Timeout, Auth failed,
  MFA code required, errors. An error from `last_error()` is shown as "last error" and notified only when
  it differs from the one seen before, never at start-up (#14). GUI: desktop notifications via `Gio.Application.send_notification`
  (no extra dependency). TUI: Textual toasts (`App.notify`). CLI: no notifications, it prints results.
  Notification texts are translated (§12). A settings switch `[ui] notifications = on | off`.
- **Logging → systemd journal** (follow live with `journalctl --user -t pardus-gp -f`):
  - Stdlib `logging.handlers.SysLogHandler` to `/dev/log`, ident `pardus-gp`; journald stores it. No
    `python3-systemd` dependency. **No log file of our own:** journald does storage, rotation, size limits.
    Messages from a normal user go to that user's journal (`journalctl --user`, no sudo).
  - Level: `[log] level = warning | info | debug` (default `info`); `--log-level` overrides per run.
  - No journal (`/dev/log` missing, e.g. a container) → CLI writes to stderr only when `--log-level` is
    given (its errors are printed anyway, so repeating them as log lines is noise); TUI/GUI stay silent.
  - Built (#25): `journal.py`, `log_to_journal(level, fallback=…)` adds the handler to the `pardus_gp`
    logger for the run and restores it after. The socket is probed first: since Python 3.11
    `SysLogHandler` no longer fails on a missing socket. Tag `pardus-gp[<pid>]`, so
    `journalctl --user -t pardus-gp` finds it (checked on the VM). Levels: actions (connect, disconnect,
    settings changed) at info, commands run, prompts and timings at debug, failures at warning with `code`.
  - Logged: state changes, commands run (arguments only), errors with their `code`, timings.
    **Never logged:** passwords, passphrases, MFA codes, prompt answers. Log text is English (not translated).
  - The library only uses `logging.getLogger("pardus_gp")` and never adds handlers; CLI/TUI/GUI install the
    journal handler. Programs importing the library keep control of their own logging.
- **Output format:** human-readable by default (translated, aligned, colors on a TTY).
  Machine-readable with CLI `-m` / `--machine-readable`, or `machine_readable=True` in Python
  (`pardus_gp.format_result(result, machine_readable=True)`, also accepted by the CLI entry point `main()`).
  Machine-readable = **JSON** (stdlib `json`): one object per command, stable English keys, enum values as
  strings, a `"schema": 1` field, never translated, no colors. Errors in this mode are JSON too
  (`{"error": {"code": "challenge_cancelled", "message": ...}}`) with a non-zero exit code.
- **No autostart:** the GUI never starts at login by itself (no `~/.config/autostart` entry, no systemd
  user unit), and nothing auto-connects on start. Users start it from the app menu or `pardus-gp --gui`.
- **Replaces the official GlobalProtect UI.** The UI build's CLI cannot connect (only `collect-log`,
  `import-certificate`, `launch-ui`, `show --version`), and the UI and CLI-only builds are the same
  `globalprotect` package, so they cannot both be installed. Users install the **CLI-only package**
  (`./gp_install.sh --cli-only`); our frontends are then the only UI. On a UI build every frontend shows a clear
  "the GlobalProtect UI build is installed; install the CLI-only package" error (`GPCommandUnavailable`
  for connect/status); `version()`, `import_certificate()` and `known_portals()` still work.
  We never uninstall or install packages ourselves. `launch_ui()` stays in the API only for clients that
  offer `launch-ui`.
- **Gateway DNS through NetworkManager (#60).** On Pardus 25 the gateway's DNS servers never reach the resolver.
  PanGPS sees NetworkManager running and only calls `nmcli connection modify gpd0 ipv4.dns …`. That edits a stored
  profile and never reaches the live `gpd0`, which NetworkManager only treats as an outside device
  (`managed-type: 'external'`). **Decision (2026-12-17): fix it with nmcli**, because Pardus ships NetworkManager,
  not systemd-resolved. After connecting, run
  `nmcli device modify gpd0 ipv4.dns <servers> ipv4.dns-search <suffixes> ipv4.dns-priority 50`, leaving out what
  the gateway did not send. This applies them to the live device, and NetworkManager writes `/etc/resolv.conf`
  itself: tunnel servers first, then the LAN resolver, and the suffixes on its `search` line. The change is
  runtime only and goes away when `gpd0` goes down. Tested on the VM with a dummy tun device (NetworkManager
  1.52.1). We never copy or edit `/etc/resolv.conf`, and we add no `systemd-resolved` dependency.
  - **DNS suffixes (2026-12-17):** the gateway's Client Settings send a DNS server list and a DNS suffix list (up
    to 100, for names without a domain). Both are applied: the suffixes as `ipv4.dns-search`.
  - **Who runs it:** the library, right after `connect()` and `rediscover_network()` (which drops the tunnel and
    connects again), as the user. No sudo: NetworkManager's polkit `network-control` allows it for local
    sessions, active or not (checked on the VM: the Xfce session may, `pkcheck` exit 0). An **SSH session** is
    remote and must authenticate, which fails with stdin closed: the step is refused (`not authorized`, exit 6),
    logged as a warning, and the connection stays up. This works for PyPI and .deb installs alike. No
    NetworkManager dispatcher script.
  - **Where the settings come from:** `/opt/paloaltonetworks/globalprotect/network/config/resolv.conf`, which
    PanGPS writes on every connect and users can read. We take its part under `### Added by GlobalProtect ###`, up
    to `### Original Contents ###`: the `nameserver` lines (IPv4 only; PanGPS turns IPv6 off on `gpd0`) and the
    `search` line. PanGPS's strings put `search` there after the `nameserver` lines; it is written only when the
    gateway sends suffixes, so its exact form is not recorded yet (our gateway sends none): spaces and commas both
    separate. The file is only read, never copied or installed. Not from `PanGPS.log`: `show --details` does not
    list them, and log text is not parsed (§3).
  - **Shown, never modified:** the connection panel (TUI and GUI) gets two rows while connected, DNS servers and DNS
    suffixes in use, read from NetworkManager (`nmcli -g IP4.DNS,IP4.SEARCHES device show gpd0`) when the panel
    comes up and on F5. The CLI's details output and its `-m` JSON get the same fields (`dns_servers`,
    `dns_suffixes`, lists). Users cannot add, change or remove them, and there is no setting for any of this. The
    TUI panel still fits 80×24 with both rows (tested).
  - **Built (#60):** `network.py`, `NetworkManager(runner=…, resolv_path=…, device="gpd0", timeout=10)`:
    `gateway_dns()`, `apply_gateway_dns()`, `dns_in_use()`, all returning `DnsSettings(servers, suffixes)` and
    never raising (a missing file, missing nmcli or a refusal is logged; the settings read as empty).
    `GlobalProtect(network=…)`; `details()` fills `dns_servers`/`dns_suffixes` only with an assigned address. nmcli
    runs through `SubprocessRunner("/usr/bin/nmcli")`, whose log lines now name the program. The .deb recommends
    `network-manager`. Checked on the VM against a dummy tun device: as the SSH user refused and logged; with sudo
    NetworkManager wrote the `search` line and both servers to `/etc/resolv.conf`, `dns_in_use()` read them back,
    and all was gone with the device. Not yet checked with a real connection from the desktop session.

**Non-functional**
- Never use `shell=True`; arguments passed as a list
- A timeout on every call
- Passwords never appear in argv or logs (send them through stdin)
- Typed results (dataclasses/enums), not raw strings
- Testable without a real VPN (fake runner + captured output fixtures)

### 4. Architecture
```
runner    subprocess in a pseudo-terminal (pty), timeout, prompt detection + answers
  ↓
parser    CLI text output → dataclasses
  ↓
client    GlobalProtect class (public API)
  ↓
frontends CLI (argparse) · TUI (full-screen terminal) · GUI (GTK desktop app)
```
- A `Backend` Protocol sits between client and runner, so an openconnect backend can be added later.
- The runner is injectable, so tests use a `FakeRunner`.
- **Sync API only** (no `asyncio` API). Calls block until done. GUI and TUI run them in worker threads
  (GTK: thread + `GLib.idle_add`; Textual: `@work(thread=True)`). If needed later, an async wrapper can be added
  on top with `asyncio.to_thread()` without changing the core.

### 5. Project layout
```
pyproject.toml
src/pardus_gp/
    __init__.py
    utils.py      # constants (UPPER_CASE) + Fixer + Checker
    runner.py     # subprocess wrapper
    parser.py     # output parsing
    models.py     # dataclasses / enums
    errors.py     # exception hierarchy
    auth.py       # Authentication base class + UsernameAuth, CertificateAuth, SAMLAuth
    challenge.py  # Challenge, ChallengeKind, ChallengeHandler, prompt patterns
    portals.py    # read-only reader for GlobalProtect's saved portals (pangpa.xml)
    settings.py   # our own user settings (language, …)
    keyring.py    # saved passwords via libsecret (optional; imported lazily)
    watcher.py    # StatusWatcher: adaptive status polling + event-log mtime trigger
    client.py     # GlobalProtect API
    output.py     # format_result: results as translated text or JSON (CLI, scripts)
    cli.py        # pardus-gp command (also dispatches --tui / --gui)
    __main__.py   # python -m pardus_gp
    tui/          # Textual full-screen terminal app; the core package never imports it
        utils.py  # TUI constants + Fixer/Checker inheriting from pardus_gp.utils
    dialogs.py    # ask from worker threads: prompts as dialogs, shared by the TUI and the GUI
    gui/          # GTK desktop app; the core package never imports it
        utils.py  # GUI constants + Fixer/Checker inheriting from pardus_gp.utils
        model.py  # what the pages show and do, no GTK (tested, counted)
        windows/  # GTK 4 + libadwaita code, thin (excluded from coverage)
    locale/       # compiled .mo files for pip installs (built from po/, not committed)
po/
    pardus-gp.pot # template, generated by xgettext
    tr.po         # Turkish
tests/
    fixtures/     # captured CLI outputs
```

**`utils.py` convention** (every package and sub-package has one):
- **Constants:** all constants live in that package's `utils.py`, UPPER_CASE names, typed `Final`
  (e.g. `GP_BINARY: Final = "/usr/bin/globalprotect"`, `EVENT_LOG: Final = Path(...)`, `DEFAULT_TIMEOUT: Final = 30`).
  No magic numbers/strings elsewhere.
- **`Fixer`:** only `@staticmethod`s. Takes a value, **returns a corrected value** of the right type.
  E.g. `Fixer.number("42") -> 42`, `Fixer.number(42) -> 42`. If it can't be fixed → raises (`ValueError`/`TypeError`,
  per §7); never returns `None` silently.
- **`Checker`:** only `@staticmethod`s, named `is_…` / `has_…`. **Returns a `bool`, never raises**
  (any input, even the wrong type, just gives `False`). E.g. `Checker.is_number("42") -> False`,
  `Checker.is_number(42) -> True`. **The caller decides and raises** the right error (§7):
  `if not Checker.is_number(value): raise TypeError(_("…"))`.
- **Sub-packages extend the parent:** `tui/utils.py` has `class Fixer(pardus_gp.utils.Fixer)` and
  `class Checker(pardus_gp.utils.Checker)`, adding their own static methods; code in a sub-package imports from its
  own `utils.py` and gets both.
- Errors raised by `Fixer` and by callers of `Checker` follow §7 (built-ins first) and carry translated messages (§12).

### 6. Data model
- `ConnectionState` (enum): DISCONNECTED, CONNECTING, CONNECTED, DISCONNECTING, ERROR, UNKNOWN
- `Version`: client version string, build
- `Status`: state, text (the client's words after `GlobalProtect status:`); `show --status` names no portal,
  gateway or user, so those come later from other commands (#22)
- `ConnectionDetails`: assigned IP, gateway IP, protocol, uptime, …
- `KnownPortal`: address, remembered username (optional), is_last_used
- `ChallengeKind` (enum): OTP, SMS, CONFIRM (yes/no question), UNKNOWN
- `Challenge`: kind, prompt (exact text, e.g. `Challenge:`), message (text printed before the prompt)

### 7. Errors
**Rule: use Python's built-in exceptions when one fits; create our own only when none does.**

**Built-ins we raise as-is** (wrong input from the caller, ordinary OS problems):

| Situation | Exception |
|-----------|-----------|
| bad argument value (empty portal, unknown log level, …) | `ValueError` |
| wrong argument type | `TypeError` |
| certificate file passed to `import_certificate()` does not exist | `FileNotFoundError` |
| no permission to read a file we were given | `PermissionError` |
| other OS errors from files/processes | `OSError` (as raised) |

**Our own exceptions** (GlobalProtect-specific, no built-in fits), all in `errors.py`:
```
GPError                                  # base: `except GPError` catches all of ours
├── GPNotInstalled(GPError, FileNotFoundError)  # `globalprotect` binary not found
├── GPTimeout(GPError, TimeoutError)            # command or challenge took too long
├── GPCommandUnavailable  # command not supported by this client build (e.g. UI build)
├── GPUnsupportedVersion  # GlobalProtect client older than 6.2.8
├── GPCommandFailed       # globalprotect reported an error (exit code or text, #7); keeps exit code, output, reason
│   ├── GPUsageError      # the client rejected the command's options ("Wrong usage", "Usage:", …)
│   ├── GPNotConnected    # no connection to act on ("Configuration was not downloaded", #17)
│   ├── GPBusy            # another globalprotect command runs; one session at a time (#41)
│   └── GPOtherUser       # the agent runs for another user; one user at a time (#62)
├── GPPortalChanged       # connect to a portal other than the remembered one, without forget_saved=True (#21)
├── GPParseError          # output not understood (client version changed?)
└── GPAuthError           # login rejected
    ├── GPChallengeRequired   # MFA challenge appeared but no on_challenge handler was given
    └── GPChallengeCancelled  # user cancelled the challenge (handler returned None)
```
- Where our case *is* also a built-in case, we inherit from both, so `except FileNotFoundError` /
  `except TimeoutError` still work for callers who don't know our classes.
- Every `GPError` has a stable `code` (e.g. `"not_installed"`, `"challenge_cancelled"`) and a translated
  message (§12). Built-ins we raise directly carry a translated message only.
- Secrets (passwords, codes, passphrases) never appear in exception messages or `repr`.
- Never `except Exception: pass`; never hide a built-in error behind a `GPError` without `raise ... from err`.

### 8. Authentication
The portal decides which credentials it needs; the CLI prompts for them during `connect`.
An `Authentication` object answers those prompts. `GlobalProtect` only talks to the base class.

```python
class Authentication(ABC):
    def prepare(self, runner) -> None: ...             # one-time setup before connect
    def connect_args(self) -> list[str]: ...           # extra connect args, e.g. ["--username", "alice"]
    def respond(self, prompt: str) -> str | None: ...  # answer an interactive prompt (None = not mine)
```

| Class | Fields | Behaviour |
|-------|--------|-----------|
| `UsernameAuth` | `username`, `password` | adds `--username`; sends the password through stdin when prompted |
| `CertificateAuth` | `cert_path`, `passphrase=None` | `prepare()` runs `globalprotect import-certificate`; answers the passphrase prompt |
| `SAMLAuth` | `username=None` | the CLI opens the browser (Firefox) for the IdP login; we start `connect` and wait for the result |

- **Scope rule:** we support exactly the auth methods the `globalprotect` CLI supports, no more, no less.
  The portal decides which one is used. If the CLI adds a method, we add an `Authentication` subclass.
- SAML needs Firefox on the machine (Palo Alto requirement for the CLI). The .deb `Recommends: firefox-esr`;
  the GUI shows "Complete the login in your browser" while waiting. Login timeout is configurable.
- Passing it: `GlobalProtect(auth=...)` sets the default; `connect(portal, auth=None)` can override it per call.
- A credential asked again counts as rejected (`GPAuthError`) only when the same host asks: `connect` names
  the host before its prompts (`<host> - Enter login credentials`), and on a real portal the gateway asks for
  username and password again after the portal (`<gateway> - Authentication Failed. Enter login credentials`)
  and then succeeds (#19). With no host named, all prompts count as one host.
- Secrets never leak: `__repr__` masks the password/passphrase; they never go into argv or logs.
- **Saved passwords ("Remember password")** — stored in the system keyring, never in a file of ours:
  - Secret Service API via **libsecret** (`gi.repository.Secret`, Debian `gir1.2-secret-1`). Pardus ships GNOME
    or XFCE (never KDE); both use **GNOME Keyring** as the Secret Service provider. Reuses PyGObject, which the GUI
    needs anyway; the core library stays dependency-free (`keyring.py` is imported only when used).
  - Schema `org.pardus.gp.Password`, attributes `portal` + `username`; label "Pardus GP Client: <user>@<portal>".
  - Stored: login passwords and certificate passphrases. **Never stored:** MFA/OTP codes.
  - Opt-in: "Remember password" checkbox in the login dialog/screen, off by default; CLI `--remember`.
    "Forget saved password" in GUI/TUI settings and CLI `pardus-gp forget --portal X`.
  - If a saved password is rejected (`GPAuthError`), ask again and offer to update it.
  - No Secret Service (SSH session, no keyring daemon) or locked and unlock refused → don't offer
    "Remember", ask every time; never fall back to plaintext.
  - `remove_user()` also offers to forget our saved passwords for that portal.
  - Note: the dev machine runs KDE; test keyring behaviour with GNOME Keyring (installed) or in the VM.
  - Built (#26): `keyring.py`, `PasswordKeyring(store)` over a `SecretStore` protocol (`LibsecretStore` in
    real use, a memory store in tests). **No unlock prompts:** lookups search without UNLOCK and saving
    needs the default collection to exist and be unlocked; otherwise `GPKeyringUnavailable` (an unlock
    dialog over SSH would hang the command). Portal attribute stored case-folded. CLI: password order
    `--password-stdin` > keyring > prompt; a rejected saved password (`GPAuthError` itself, not its
    subclasses) is asked again and the connect tried once more, then "save the new password?" (or saved
    with `--remember`); `forget [PORTAL] [-u USER]` (positional like `connect`, not `--portal`);
    `remove-user` clears ours for the last-used portal under the same confirmation.
  - The VM's desktop session has gnome-keyring running but **no default ("login") keyring**, so saving
    there gives `keyring_unavailable` until one is created. Checked with a throwaway keyring daemon in a
    temporary home and D-Bus session: save, replace, lookup per user and `forget` work.
- Lives in `src/pardus_gp/auth.py`.
- To verify against the real CLI-only client (M2): exact prompt texts, the name of the `--username` option,
  how `import-certificate` asks for the passphrase, and how `connect` behaves during a SAML browser login.

### 9. MFA challenges
The portal may ask for a second factor during `connect`: an SMS code or an authenticator-app code.
The prompt text varies (`OTP:`, `Challenge:`, …) and the CLI waits for input. A person must answer at runtime.

**Prompt detection (runner)**
- Run `globalprotect` in a **pseudo-terminal** (stdlib `pty` + `selectors`): CLIs often read secrets from the
  terminal, not stdin. Core stays stdlib-only (no pexpect).
- Read output in chunks, not lines: prompts have no trailing newline.
- A prompt = output stalls ending in something like `...:` while the process is still running.
- Classify by a **configurable** regex list: username / password / passphrase / challenge
  (`otp`, `challenge`, `token`, `code`, `sms`, …) / confirm (`(y/n)?`).
- Portals ask in their own language (a real portal: `OTP Kodunu Giriniz:`, #11). The default `connect` rules
  know **English and Turkish** words (`kullanıcı adı`, `parola`/`şifre`, `tek kullanımlık`, `doğrulama`,
  `kod`), matched as word starts because of Turkish suffixes, ASCII spellings too (#20). Other languages
  fall back to an unknown prompt, which still reaches the person as a challenge.
- **Unknown prompt → treated as a challenge** (shown to the user), never a hard failure: text differs per portal/version.

**API**
```python
class ChallengeKind(Enum): OTP, SMS, CONFIRM, UNKNOWN

@dataclass
class Challenge:
    kind: ChallengeKind
    prompt: str    # e.g. "Challenge:"
    message: str   # e.g. "Enter the code sent to +90***12"

ChallengeHandler = Callable[[Challenge], str | None]   # None = cancelled

gp.connect(portal, auth=UsernameAuth(...), on_challenge=handler)
```
- `Authentication` answers fixed credential prompts; `on_challenge` answers MFA prompts.
- The handler is called **for every challenge**: multi-step MFA and "wrong code, try again" work naturally.
- Timeout per challenge. Cancel/timeout → kill the process, raise `GPChallengeCancelled` / `GPTimeout`.
- No handler + a challenge appears → `GPChallengeRequired`.
- **Yes/no prompts (`CONFIRM`):** a question the caller already answered by calling the method is answered
  automatically (e.g. `remove_user()` → `y`). Security questions are always passed to `on_challenge`, never
  auto-accepted: e.g. "trust this portal certificate?" on the first `connect`.
- Codes are secrets: never logged, never in `repr`.

**Frontends**
- `pardus-gp` CLI: print the message, read the code with `getpass`.
- GTK app: `connect` runs in a worker thread; on a challenge, the worker asks the main loop
  (`GLib.idle_add`) to show a dialog (message + code field + Cancel) and blocks on a `threading.Event`/queue
  until the user answers.

**Checked against the real CLI-only client (#11):** prompt texts as above (#19); codes are read from the tty (a
real login through `PtyRunner` works, 2026-12-16). After a wrong OTP it prints `Invalid username or password:`
with no newline; stopped there with Ctrl+C, so whether it waits for input is unknown. That line (as a prompt or
at the end) is never answered: `GPAuthError` ("rejected the login"), then the usual cleanup disconnect (#47).
A failed login makes GlobalProtect forget the saved credentials.

### 10. Command reference
We support **every** subcommand and option of the `globalprotect` CLI. Sources: Palo Alto Linux user guide 6.2/6.3
and option names found in the 6.2.8 binary. ⚠ = found only in the binary; which command it belongs to is a guess.
All of it must be verified on the CLI-only client (M2: `globalprotect help`, `<command> --help`).

| CLI | Options | What it does | API method |
|-----|---------|--------------|------------|
| `connect` | `--portal`, `--gateway`, `--username` | connect to a portal or a manual gateway; prompts for credentials/MFA | `connect(portal=None, *, gateway=None, auth=None, on_challenge=None)` |
| `disconnect` | `--reason`, `--passcode`, `--ticket` | disconnect the tunnel and disable the app; an administrator may require a reason, passcode or ticket. The passcode is answered at a prompt, never put in argv (#13; prompt text unverified, #18) | `disconnect(*, reason=None, passcode=None, ticket=None, on_challenge=None)` |
| `show --status` | | connection state: `GlobalProtect status: <state>`; recorded `Disconnected` and `OnDemand mode.` (both → DISCONNECTED), connected text not yet recorded (#22) | `status() -> Status` |
| `show --details` | | assigned IP, gateway IP, protocol, uptime | `details() -> ConnectionDetails` |
| `show --version` | | client version | `version() -> Version` |
| `show --host-state` | `[hip-interval\|generate-time\|host-info\|antivirus]` | HIP host information (category ignored by 6.2.8) | `host_state(category=None) -> HostState \| None` |
| `show --notification` | | notifications | `notifications() -> tuple[str, ...]` |
| `show --error` | | last error the client remembers (history, not the current state, #14) | `last_error() -> str \| None` |
| `show --ssl-only` | | SSL-only setting and whether the portal lets it change (`no(Not allowed to change)`) | `ssl_only() -> SslOnlySetting` |
| `set-config` | `--ssl-only yes\|no` | turn SSL-only on or off; the man page's bare toggle is rejected, `yes`/`no` are accepted (VM, #12); `Set ssl-only is failed, error is …` → `GPNotAllowed` / `GPCommandFailed` | `set_config(*, ssl_only: bool)` |
| `show --manual-gateway` | | list manual gateways | `manual_gateways() -> tuple[ManualGateway, ...]` |
| `show --welcome-page` | | the portal's welcome page text | `welcome_page() -> str \| None` |
| `show --statistics` | | traffic statistics | `statistics() -> Statistics` |
| `show --gp-dir` | | working and user directory | `directories() -> Directories` |
| `import-certificate` | `--location <file.p12>` | import a client cert; prompts `Please input passcode:` | `import_certificate(path, passcode=None)` |
| `collect-log` | — | write support archive (`~/.GlobalProtect/GlobalProtectLogs.tgz`) | `collect_log() -> Path` |
| `remove-user` | — | clear saved credentials and disconnect; asks `(y/n)?` | `remove_user()` |
| `rediscover-network` | — | disconnect and reconnect to the best gateway; only while connected | `rediscover_network(*, auth=None, on_challenge=None)` |
| `resubmit-hip` | — | resend the HIP report | `resubmit_hip()` |
| `set-log` | `--level debug\|dump` | set the client's own log level | `set_log(level)` |
| `set-preferred-gateway` | `--name` | set the preferred gateway | `set_preferred_gateway(name)` |
| `report-issue` | `--diag` | start a report; never wrapped (#32) | — |
| `launch-ui` | `[--recover]` | show the official tray icon / UI | `launch_ui(recover=False)` |
| `help` | — | list commands | used internally for `supported_commands()` |
| `quit` | — | leave prompt mode | used internally |

- Unknown/unverified options: ⚠`--help`.
- **Built (#27), recorded on the VM while disconnected; checked while connected to a real portal with MFA
  (#34, terminal copies by the user)**:
  - `show --details` / `--statistics`: `Label: value` lines, all values empty while disconnected →
    `ConnectionDetails` / `Statistics` with None fields (`fields` keeps every label). Statistics labels
    are inconsistent (`Packet Out`), matched case-folded. Connected (#34): the same labels with values;
    `Gateway Name` was the gateway's host name, `Gateway Location` stayed empty (→ None), `Protocol: IPSec`,
    plain integers (`Uptime(sec): 12`, all statistics `0` after 12 s). No parser change was needed.
  - `show --host-state [category]`: an indented `name: value` report (or `Host State info is not
    available.` → None), read as an `InfoNode` tree. The category is ignored by 6.2.8: `hip-interval` and
    `host-info` print the same whole report. The fixture is anonymized (host name, id, MAC, addresses).
  - `show --notification` → `There is no notification.`; `--welcome-page` → `There is no welcome page.`;
    the same while connected (#34). Any other text is returned as is (unrecorded).
  - `show --manual-gateway`: table `Name  Address  Preferred`; filled from the portal config after a first
    connect. A long address runs past its column, so only the name is cut by position. Connected (#34): a
    gateway that is not preferred has an empty Preferred column; the value that marks a preferred one is
    still unrecorded (any word except `no`/`false`/`0` counts): `set-preferred-gateway` never succeeded
    on the one portal tried, so nothing was ever marked (#35).
  - `show --gp-dir`: working and user directory → `directories()`.
  - `collect-log` (~6 s, own 120 s timeout) prints `The support file is saved to
    ~/.GlobalProtect/GlobalProtectLogs.tgz` → `collect_log()` returns that path.
  - `resubmit-hip` → `Resubmit is successful.` (even while disconnected).
  - `set-preferred-gateway`: `Cannot find gateway name info, please try again...` (no `--name`) and
    `Invalid response from PanGPA.` (`--name`, disconnected) → `GPCommandFailed`. Our API always passes
    `--name`, since without it the client may ask interactively. Connected (#35, portal with one manual
    gateway): the same `Invalid response from PanGPA.`, exit 0, and the Preferred column stays empty.
    A success has never been seen: any other output counts as one.
  - `launch-ui [--recover]`: `Cannot parse command line.` on the CLI-only build → `GPCommandUnavailable`.
  - `rediscover-network` while disconnected: `Retrieving configuration...`, `Discovering network...`,
    never ends (cut at 120 s), agent left at `Discovering network...` (disconnect fixed it). So
    `rediscover_network()` checks `status()` first and raises `GPNotConnected` unless CONNECTED; it then
    runs like `connect` (prompts, cleanup on failure). Connected (#34): `Disconnecting...`, `Retrieving
    configuration...`, `Discovering network...`, the OTP prompt only (no username/password), `Connecting...`,
    `Connected`; this matches what was built.
  - `set-log --level debug|dump`: `Set is successful.` (`debug`, connected, #35) → anything else raises
    `GPCommandFailed`. `dump` is assumed to answer the same. Run once on the user's machine, whose
    GlobalProtect log level stays at debug (no level to go back to).
  - `report-issue [--diag]`: never wrapped. We do not help Palo Alto gather reports; it may send
    diagnostics to the organization or Palo Alto (#32, closed as not planned). `collect-log` stays: it only
    writes an archive on this computer.
- **Known options per client release (#6).** The CLI-only build's `help` lists no options and
  `<command> --help` does not exist, so `supports(cmd, options)` uses a table taken from `man globalprotect`
  (`utils.GP_KNOWN_OPTIONS`, exposed as `GlobalProtect.known_options(cmd)`) for commands `help` lists
  without options. The man page is not parsed at runtime (formatting varies, `man` may be missing). A client
  uses the newest table not newer than itself; no table, an unknown command or an unreadable version →
  any options accepted. Table for **6.2.8** (man page, February 2025):

  | Command | Options |
  |---------|---------|
  | `collect-log`, `quit`, `rediscover-network`, `remove-user`, `resubmit-hip` | none |
  | `connect` | `-p`/`--portal`, `-g`/`--gateway`, `-u`/`--username` |
  | `disconnect` | `--reason`, `--passcode`, `--ticket` |
  | `import-certificate` | `--location` |
  | `launch-ui` | `--recover` |
  | `report-issue` | `--diag` |
  | `set-config` | `--ssl-only` |
  | `set-log` | `-l`/`--level` (value `debug` or `dump`) |
  | `set-preferred-gateway` | `--name` |
  | `show` | `--details`, `--error`, `--gp-dir`, `--help`, `--host-state`, `--manual-gateway`, `--notification`, `--ssl-only`, `--statistics`, `--status`, `--welcome-page`, `--version` |

  A new client version gets its own table only after its man page is checked.
- **Two CLI modes:** one-shot (`globalprotect show --status`) and prompt mode (`globalprotect` → `>>` → commands → `quit`).
  The runner uses one-shot first; prompt mode (one long-lived session, more detailed output) is a later option.
- **Known prompts:** `username:`, `Password:`, `Please input passcode:`, `Do you want to continue(y/n)?`
  (remove-user; untrusted portal certificate on first connect), plus MFA prompts (§9).
- SAML via CLI needs client ≥ 6.2.1 (we require 6.2.8) and Firefox. CLI-only build is installed with `./gp_install.sh --cli-only`.
- On the UI build only `collect-log`, `import-certificate`, `launch-ui`, `show --version` work; other methods raise
  `GPCommandUnavailable`.
- CLI, TUI and GUI expose all of these too (TUI/GUI: the common ones on the main screen / main window,
  the rest in an "Advanced" screen / page).

### 10a. Command-line tool (`pardus-gp`, M3)
Short verbs of our own, not the `globalprotect` names; each maps to one library method (#23).

```
pardus-gp [-m|--machine-readable] [--lang en|tr] [--log-level warning|info|debug] [--version] <command>
  status | connect [PORTAL] [-g GATEWAY] [-u USER] [--password-stdin] [--forget-saved]
  disconnect [--reason R] [--ticket T] | portals | last-error | about | ssl-only [on|off]
  remove-user [-y] | import-certificate FILE | forget [PORTAL] [-u USER] | config list|get|set
  details | statistics | host-state [CATEGORY] | notifications | welcome-page | gateways
  prefer-gateway NAME | rediscover | resubmit-hip | collect-log | client-log debug|dump | dirs
```
- `connect` without PORTAL or `-g` uses the last-used portal (`known_portals()`).
- **Password:** asked with a hidden prompt, or read from stdin with `--password-stdin` (needs `-u`); never argv.
  Questions are asked on `/dev/tty` (works with stdin piped): username and yes/no visibly; password, MFA
  codes, passcodes and passphrases hidden. No terminal → `GPChallengeRequired`; Ctrl-C/EOF at a prompt cancels.
- **Output:** translated text, state word colored on a TTY unless `NO_COLOR`; `-m` = one JSON object with
  `"schema": 1` (§3). `pardus_gp.format_result()` does both. Errors: stderr, or JSON on stdout with `-m`.
- **Exit codes:** 0 ok, 1 GlobalProtect/OS error, 2 usage, 130 Ctrl-C.
- Questions on the terminal use the tty's file descriptor (`os.open` + unbuffered `FileIO`): a tty cannot
  seek, so text mode `r+` fails on it. Tried on the VM over `ssh -tt`: `remove-user` asks and `n` keeps
  everything. `connect` over plain ssh (no tty) stops at the OTP with `GPChallengeRequired` and a hint.
- Found while trying it on the VM: `show --error` prints `No error.` (#28); `show --status` prints progress
  text such as `Discovering network...` (#29); a connect ended at a prompt leaves the agent in
  `Discovering network...` until `disconnect` (#30).
- Split over issues: #23 the command and implemented commands; #24 settings and `config`; #25 journal
  logging; #26 keyring; #27 the remaining §10 commands. `--tui`/`--gui` come with M4/M5.

### 11. Portals
We keep **no config file of our own** for portals. GlobalProtect already remembers them; we only read its files.

| File | Owner | What it holds |
|------|-------|---------------|
| `~/.GlobalProtect/pangpa.xml` | user | `<LastUrl>` = last-used portal; one `<Settings\<portal>>` section per used portal with `<username>` |
| `/opt/paloaltonetworks/globalprotect/pangps.xml` | system | admins may pre-deploy a portal here (none on the dev machine) |
| `~/.GlobalProtect/PanPortalCfg_<hash>.dat` | user | encrypted per-portal config; not usable |

- `GlobalProtect.known_portals() -> tuple[KnownPortal, ...]` reads `pangpa.xml` (`<LastUrl>` + one
  `<Settings\<portal>>` section each, with `<username>`); last-used portal first; never raises (a missing or
  changed file gives `()`); the GUI uses it for a portal dropdown.
- **Read-only:** we never write to GlobalProtect's files. `connect(portal)` accepts any address;
  GlobalProtect itself remembers new portals after a connect.
- **Saved credentials follow the portal name (#21):** after a login, `connect --portal <other>` sends the
  remembered portal's saved username and password to the other host with no prompt; `--username` only replaces
  the username (the old password still goes). Only `remove-user` stops it. So `connect(portal=X)` refuses with
  `GPPortalChanged` when X differs (case-insensitive) from the last-used portal in `pangpa.xml`, unless the
  caller passes `forget_saved=True`, which runs `remove_user()` first (it disconnects and clears the saved
  credentials). No last-used portal (fresh install, unreadable file) = nothing to protect, connect goes on.
  A `connect(gateway=…)` without a portal is not checked (not observed).
- **Not valid XML:** element names like `<Settings\portal>` contain a backslash, so `xml.etree` rejects the file.
  Use a small tolerant (regex-based) reader.
- **Fail soft:** missing/unreadable/changed file → empty list, never an exception. The format is undocumented
  and may change between GlobalProtect versions.
- **Privacy:** real portal addresses and usernames from these files never go into this repo (docs, fixtures, tests).
  Fixtures use made-up values.
- The CLI-only client writes the same `pangpa.xml` (#11: seen on the VM and the user's machine after a
  connect). Whether its `connect` without `--portal` reuses `LastUrl` stays untested: our CLI and TUI always
  pass the portal, taken from `pangpa.xml`.

### 12. Languages (i18n)
All four parts (library, CLI, TUI, GUI) are translatable. **Supported now: English (source language) and Turkish.**

- **gettext** (stdlib `gettext`), one domain: `pardus-gp`. Core stays dependency-free.
  Mark strings with `_()`, plurals with `ngettext()`. No string concatenation for sentences: use named
  placeholders (`_("Connected to {portal}").format(portal=...)`) so Turkish word order works.
- **Language selection, first match wins:**
  1. `--lang tr|en` on the command line (CLI, TUI, GUI), for this run only
  2. `language` in our settings file, if not `system`
  3. system locale (`LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, `LANG`), if we have that language
  4. English
  Library: `pardus_gp.set_language("tr")`; the library never reads the settings file by itself,
  frontends resolve the order above and call `set_language()`.
- **Settings file:** `$XDG_CONFIG_HOME/pardus-gp/settings.ini` (default `~/.config/pardus-gp/settings.ini`),
  stdlib `configparser` (reads and writes, no dependency). Missing/broken file → defaults, never a crash.
  `[ui] language = system | en | tr`, `[ui] theme = system | light | dark` (§13). Only *our* preferences live here; portals stay in GlobalProtect's files (§11).
- **Settings file rules (#24):** `settings.py` with `Settings` (values as written: `system`, `on`, …),
  `load_settings()` never fails (missing/oversized/unparsable file → defaults; a wrong value → that key's
  default; logged), `save_settings()` keeps unknown keys and sections, renames an unparsable file to
  `settings.ini.broken` instead of overwriting it, and replaces the file atomically (temp file +
  rename). Keys: `[ui] language`, `theme`, `notifications = on | off`, `[log] level`; CLI names
  `language`, `theme`, `notifications`, `log-level`. `XDG_CONFIG_HOME` that is not absolute is ignored.
- **Changing it:** GUI Settings dialog (language dropdown: System default / English / Türkçe); TUI Settings
  screen; CLI `pardus-gp config list | get NAME | set NAME VALUE`. Change applies on next start (the GUI/TUI offer a restart).
- **What is translated:** every user-facing text: exception messages, CLI help/output, TUI and GUI labels,
  dialogs, `.desktop` file (Name/Comment).
- **What is not translated:** API names, enum values, log files, machine-readable output (`-m`).
  Exceptions keep a stable `code` attribute (e.g. `"challenge_cancelled"`) so programs never parse
  translated text.
- **globalprotect output:** parsing must not depend on the user's language. The UI build 6.2.8 prints
  English regardless of `LANG`/`LANGUAGE` (checked 2026-12-14), so the runner leaves the locale alone.
  Re-check on the CLI-only client; if it localizes, the runner sets `LC_MESSAGES=C.UTF-8` for parsed commands.
  Text from the portal (MFA messages) is shown as-is, untranslated.
- **Files:** `po/pardus-gp.pot` (generated), `po/tr.po` (committed). `.mo` files are built at package time:
  into `pardus_gp/locale/` for the wheel, into `/usr/share/locale/<lang>/LC_MESSAGES/` for the .deb.
  Tools: `xgettext` / `msgfmt` (GNU gettext, already on Pardus); no Babel.
- **Turkish casing:** never use `.lower()`/`.upper()` on user-facing text for matching (dotted/dotless i:
  `I`→`ı`, `i`→`İ`). Prompt matching uses `re.IGNORECASE`, which matches `I`/`ı` and `İ`/`i` both ways, so
  Turkish prompt words match in any case (`KULLANICI ADI:`); the rules also spell `ı` as `[ıi]` (#20).
- **Adding a language later** = add `po/<lang>.po`; no code changes.

### 13. Appearance (dark / light mode)
TUI and GUI support **dark and light mode**. Setting `[ui] theme = system | light | dark` (default `system`),
override per run with `--theme system|light|dark`. Same order as language: `--theme` > settings > system > light.

- **System preference:** read from the XDG desktop portal (`org.freedesktop.appearance` / `color-scheme`
  over D-Bus: 1 = dark, 2 = light, 0 = no preference). Works on KDE and GNOME. XFCE (Pardus's desktop)
  always answers 0, so then XFCE's GTK theme decides: xfconf `xsettings` `/Net/ThemeName` over D-Bus, a name
  with a "dark" part (`pardus-xfce-dark`) is dark (#46). Neither → light.
  Watch the portal's `SettingChanged` and xfconf's `PropertyChanged` signals so `system` follows the desktop live.
- **GUI (GTK 4 + libadwaita):** `Adw.StyleManager` `color-scheme`: `FORCE_LIGHT` / `FORCE_DARK` from
  `resolve_theme` (our own `system` detection above, not libadwaita's `DEFAULT`: that reads only the portal,
  which on XFCE always says "no preference", so it would stay light). Our icons are symbolic so they recolor
  with the theme. Switching applies live, no restart.
- **TUI (Textual):** switch between Textual's built-in light and dark themes (API differs by Textual version:
  `App.dark` in old versions, `App.theme` in new ones; check against the Debian 13 version). Applies live.
  `system` uses the portal when a desktop session exists, otherwise light.
- **CLI:** no themes. Colors only on a TTY, and never when `NO_COLOR` is set.
- **Settings UI:** GUI Settings dialog and TUI Settings screen get a theme dropdown (System / Light / Dark);
  CLI `pardus-gp config set theme dark`.

### 14. Tech stack
- **Python ≥ 3.13** (`requires-python = ">=3.13"`); tested on 3.13 and 3.14. Core uses only the standard library.
  3.13 because it is the system Python of Debian 13, so the .deb can use the system `python3` and `python3-gi`.
- **Distribution: pip and .deb.**
  - pip: `pip install pardus-gp` (core, no dependencies) plus **combinable extras**, e.g.
    `pip install "pardus-gp[test,docs,gui]"`:
    - runtime: `tui` (`textual==2.1.2`), `gui` (`PyGObject==3.50.0`), `keyring` (`PyGObject==3.50.0`; system
      `gir1.2-secret-1` needed)
    - development: `test` (pytest, pytest-cov), `lint` (ruff), `type` (mypy), `docs` (ruff, checks docstrings),
      `dev` (tox + test, lint, type, docs)
    - `all`: every extra above
    Transitive dev dependencies are pinned in `constraints-dev.txt` (used by tox via `PIP_CONSTRAINT`).
  - .deb (#59): **one package `pardus-gp` that carries wheels**, built by `tools/build_deb.py`. Our wheel (with
    the compiled translations) and the pure-Python dependency wheels (Textual and its own) go to
    `/usr/lib/pardus-gp/wheels` (not `/opt`: Debian packages may not use it); `postinst` builds
    `/usr/lib/pardus-gp/venv` from them with `pip --no-index
    --ignore-installed`, so installing never contacts PyPI and the system Python is not changed. GTK and
    the keyring come from Debian's `python3-gi` through `--system-site-packages` (no pip-built
    PyGObject). `/usr/bin/pardus-gp` runs the venv's command; `prerm`/`postrm` remove the venv.
    Depends: `python3 (>= 3.13)`, `python3-venv`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1` (tight
    ranges), `gir1.2-secret-1`, `globalprotect (>= 6.2.8)`; Recommends `gnome-keyring`, `firefox-esr`. Two
    desktop entries (desktop app, terminal app), AppStream metadata, a man page `pardus-gp(1)`, and
    `DEBIAN/md5sums`. No tray icon.
  - **lintian** passes at `--pedantic` with `--fail-on error,warning,info,pedantic`; the one override is
    `initial-upload-closes-no-bugs` (not for the Debian archive, no ITP bug). `.github/workflows/deb.yml`
    builds the .deb in a `debian:trixie` container and runs that lintian on every push (no bundle: the
    GlobalProtect .deb is not in git); the .deb is kept as an artifact for 7 days.
  - **Bundle:** `pardus-gp-bundle_<version>.tar.gz` holds our .deb, GlobalProtect's CLI-only .deb and
    `install.sh` (one `sudo apt install` of both): a package cannot install another package from its own
    scripts. GlobalProtect's .deb is not in git; the build takes its path (`--globalprotect`). Check that
    you may hand GlobalProtect out before sharing a bundle outside the organization.
- **Dependency versions: no loose dependencies.**
  - Core library: no third-party dependencies at all.
  - pip extras and dev tools: **exact pins** (`==`), e.g. `pardus-gp[tui]` → `textual==X.Y.Z`,
    `pardus-gp[gui]` → `PyGObject==X.Y.Z`, `dev` → `pytest==…`, `ruff==…`. Pin to the versions Debian 13 ships,
    so pip and .deb users run the same code.
  - .deb: **tight range** from the Debian 13 version up to (not including) the next minor version,
    e.g. `python3-textual (>= 2.1.2), python3-textual (<< 2.2)`. Exact `=` would block Debian security
    updates (`+deb13uN`) and is discouraged by Debian policy.
  - Every pin bump is deliberate and gets a row in **Change**.
- **TUI toolkit: Textual.** Clickable widgets, focus, scrolling and keyboard navigation built in.
  `connect` and other blocking calls run in Textual workers (`@work(thread=True)`); MFA challenges open a modal
  screen (message + code input + Cancel). Textual version = the one in Debian 13: **2.1.2** (checked on
  sources.debian.org; PyGObject there is 3.50.0, setuptools 78.1.1).
- **TUI layout (#48–#50):** fits a standard **80×24** terminal: labels to the left of one-line fields, no
  header clock icon, no `^p palette` in the footer, every footer key visible. The main screen shows the login
  form (portal with its ▼ list, username, Remember password) while disconnected; **while connected the form is
  hidden** and a status panel shows portal, gateway, assigned IP and connected since (from `show --details`,
  read once on Connected and on F5). **One action button**, Connect or Disconnect by state; Quit only through
  Ctrl+Q and the footer. Colours: Textual's built-in light and dark themes, no own theme.
  **Every full screen** (main, Advanced, Settings and any later one) has the same frame: header, the copyright
  line on the footer, compact footer. Full screens derive from `widgets.PageScreen` (the main screen uses
  its `page_frame`); a test fails for any screen class that is neither a `PageScreen` nor a dialog. The
  command palette is off (Ctrl+P does nothing). The Advanced menu is 37 columns, so no Turkish item wraps.
  **Connection panel (#48):** a bordered box under the status line, labels sized to the longest: portal (the
  one `pangpa.xml` says was used last, else the form's), gateway (`name (address)`), assigned address,
  connected since (`HH:MM (H:MM:SS)`, with the date when not today), DNS servers and DNS suffixes in use (#60,
  read-only). `show --details` is read in a worker when
  the panel comes up and on **F5 Refresh**, which the footer lists only while the panel is shown; the time
  counts on every second without asking GlobalProtect. Values read as `…`, empty ones as `-`; a failed read
  shows one red line in the panel. Focus goes to Disconnect, and back to the portal when the form returns.
  With F5 the Turkish footer uses 79 of 80 columns while connected.
  **Action button (#49):** one button, `Disconnect` (red) while connected and `Connect` in every other
  state, dimmed while it cannot be used; Disconnect asks first as before (#43). In a state the library
  does not know, both actions are allowed: the button connects and F3 still disconnects. No Quit button.
- **Documentation language: English only** (README, docs, docstrings, CHANGELOG). The *software* is still
  translated (§12); only the docs are English-only.
- **Docs = `README.md` + docstrings.** No generated API site (no Sphinx). Every public module, class and
  function has a docstring (args, return value, exceptions raised). README covers install (pip, .deb),
  quick start for library/CLI/TUI/GUI, and the not-affiliated notice.
- **Releases:**
  - **SemVer** `MAJOR.MINOR.PATCH`: PATCH = bug fixes, MINOR = new features (backward compatible),
    MAJOR = breaking API changes. Start at `0.1.0`; `1.0.0` when the API is stable. Before 1.0 anything may change.
  - **`CHANGELOG.md`** in Keep a Changelog format (Added / Changed / Fixed / Removed / Security), English,
    `Unreleased` section at the top. Different from todo.md's **Change** table (design decisions vs. what shipped).
  - **Git tag** per release: `vX.Y.Z`.
  - **.deb** version = same number + Debian revision (`1.4.2-1`); `debian/changelog` is generated from the release.
  - Single source of the version number: `pardus_gp.__version__` (read by `pyproject.toml`).
  - **PyPI (#58):** `python -m build` makes the sdist, then the wheel from it. `setup.py` (a `build_py`
    hook, nothing else) compiles `po/*.po` into the wheel with `msgfmt --check`; no `msgfmt` or no `po/`
    stops the build, so a wheel never ships without Turkish. Editable installs skip it (they use
    `tools/i18n.py build`). The sdist (`MANIFEST.in`) carries `po/`, the tests, tools and packaging, and
    never compiled `.mo` files. Building needs GNU gettext, so every CI tox job installs it.
  - **Release workflow** `.github/workflows/release.yml`: a `v*` tag runs the tox envs (`tox.yml` as a
    reusable workflow), builds once, `twine check --strict`, checks the tag matches the version, the wheel
    has the `.mo` and the sdist `po/tr.po`, smoke-tests the wheel in a venv, then uploads to PyPI
    with trusted publishing (environment `pypi`, no token); no TestPyPI. Run by hand it builds and checks
    only. The trusted publisher has to be set up on pypi.org first.
- **License: GNU GPL v3 or later (`GPL-3.0-or-later`).** Full text in `LICENSE`; SPDX id in `pyproject.toml`
  (`license = "GPL-3.0-or-later"`) and `debian/copyright`; header `# SPDX-License-Identifier: GPL-3.0-or-later`
  in every source file.
  GPL v3 also lets us reuse code from GPL-3.0 projects such as `cwaldbieser/globalprotect_cli` (with attribution).
- pytest for tests, ruff for linting/formatting
- GUI toolkit: **GTK 4 + libadwaita** via PyGObject (`gi.require_version('Gtk', '4.0')`,
  `gi.require_version('Adw', '1')`). Debian 13 versions (checked on the Pardus 25.2 VM, 2026-12-16):
  `gir1.2-gtk-4.0` 4.18.6, `gir1.2-adw-1` 1.7.6, `python3-gi` 3.50.0; .deb ranges `(>= 4.18.6), (<< 4.19)` and
  `(>= 1.7.6), (<< 1.8)`. **No tray icon** and no Ayatana AppIndicator (abandoned 2026-12-16).
- **One window** (`Adw.Application` + `Adw.ApplicationWindow`, single instance: starting the GUI again
  raises the open window). Header bar with the title and a ☰ menu: Advanced, Settings, About, Quit.
  - **Main page** mirrors the TUI's main screen in libadwaita widgets: a status line coloured by state; while
    not connected the login form as rows (portal entry with a ▼ list of `known_portals()`, last used filled
    in and marked; username; Remember password switch); **one pill button**, Connect, or Disconnect (red)
    while connected (#49). While connected the form gives way to the **connection panel** (#48): portal,
    gateway `name (address)`, assigned address, connected since `HH:MM (H:MM:SS)`, counted on every second,
    DNS servers and DNS suffixes in use (#60, read-only);
    `show --details` read when it comes up and on F5. Like the TUI it reads the status on start: if
    GlobalProtect is already connected it shows the panel with Disconnect.
  - **Busy:** while an action of ours runs or GlobalProtect is busy, a spinner with the same message as the
    TUI's busy notice ("Connecting…", "GlobalProtect is busy with another command…") covers the main page.
  - **Questions** (login prompts, MFA codes, yes/no) open libadwaita dialogs over the window
    (`Adw.AlertDialog`, with an entry for answers; secrets hidden), No/Cancel focused for yes/no.
  - **Advanced** is a page that slides in inside the window (a `Gtk.Stack` page with ← back in the header;
    not `Adw.NavigationView`, which needs libadwaita 1.4): a sidebar list with the TUI's information views
    and actions (#38) and the chosen one beside it; the window widens while it is shown. F4 opens and
    closes it, Escape goes back.
  - **Settings** is a page in the window, like Advanced (← back, Escape): language, theme, notifications (as the TUI's, #39), saved
    at once; a new language offers a restart.
  - **About** is `Adw.AboutDialog` with `output.about_lines` (version, copyright, GPL-3.0-or-later).
  - **Copyright line** `© TÜBİTAK BİLGEM` at the bottom of the main window; a click opens About (#42).
- **Keys:** the TUI's keys work the same (F1 About, F2 Connect, F3 Disconnect, F4 Advanced, F5 Refresh,
  F6 Settings, Ctrl+Q Quit), plus the GNOME ones (Ctrl+, Settings, Ctrl+? shortcuts window, Escape closes a
  dialog or goes back from Advanced).
- **App icon: a placeholder** for now, the icon theme's `network-vpn-symbolic`, named in one constant
  (`gui/utils.py`) so an own icon can replace it later without other changes. Used for the window, the
  `.desktop` file and notifications.
- **Closing the main window** (title-bar close or Ctrl+Q) asks first, like the TUI's Quit (#43): a yes/no
  dialog with No focused, saying the VPN connection is left as it is. Yes quits the GUI only; nothing stays
  running in the background, and reopening the GUI finds the connection as above.
- The core stays GTK-free; GTK is an optional extra (`pardus-gp[gui]`).
- GUI must not block the main loop: CLI calls run in a worker thread, results go back via `GLib.idle_add`.
- Available on the dev machine (Pardus 23 / Debian 12): GTK 3.24, GTK 4.8, libadwaita 1.2,
  Ayatana AppIndicator (GTK3 only, not used), system `python3-gi` 3.42 for the system Python.
- **GUI environment:** GUI development and .deb testing happen in a **Pardus (Debian 13) VM**, using the system
  Python 3.13 + `python3-gi` (same as the .deb). The dev machine's `.venv` (pyenv Python 3.14, no system
  site-packages, cannot import `python3-gi`) is for core + CLI work only. No pip-built PyGObject.

### 15. Testing
- Unit tests: parser on captured output fixtures; client with `FakeRunner`
- i18n: `.pot` is up to date with the source; `tr.po` has no untranslated/fuzzy entries; placeholders match;
  smoke test of CLI/TUI under `LANG=tr_TR.UTF-8` and `LANG=en_US.UTF-8`.
- MFA: `FakeRunner` replays scripted conversations (password → `Challenge:` → wrong code → `Challenge:` → connected),
  plus cancel, timeout, no-handler and unknown-prompt cases. No real portal needed.
- Manual integration test against the real client on the dev machine
- **Hosting:** **GitHub is the main repo** (commits, issues, pull requests). **Bitbucket is a read-only mirror**,
  updated automatically from GitHub (push mirror on every push to `main` and tags).
- **Now: tox, run locally.** `tox.ini` envs: `py313`, `py314` (tests + coverage), `lint` (ruff), `type` (mypy),
  `i18n` (`.pot` up to date, `tr.po` complete). `tox` itself is a dev dependency, pinned exactly (§14). Python 3.13 and 3.14 come from pyenv.
- **Type checking: mypy, `strict = true`** from day one, for all code. GTK: `pygobject-stubs==2.20.0`, built from
  source with `PYGOBJECT_STUB_CONFIG=Gtk4,Gdk4,Soup3` and `--no-deps` (its PyGObject dependency needs C headers;
  its wheel has GTK 3 types). `tox -e type` installs it; the README shows the same line for a dev venv.
- **Coverage: ≥ 90 % branch coverage** (`pytest-cov`, `--cov-branch --cov-fail-under=90`) for the core library, CLI
  and TUI (TUI tested headless with Textual's `Pilot`).
  GUI: GTK window code is **excluded from the gate**; the GUI keeps windows thin and puts all decisions in
  plain Python view-model classes (no GTK imports), which *are* counted. GTK windows get a manual test checklist.
- **GitHub Actions** (main repo only, #56): `.github/workflows/tox.yml` runs the same tox envs, one job each, on
  every push and pull request; `deb.yml` builds the .deb in a Debian 13 container and runs lintian (#59);
  `release.yml` publishes to PyPI (#58). Every action they use runs on Node.js 24 (#61): `checkout@v5`,
  `setup-python@v6`, `upload-artifact@v7`, `download-artifact@v8`; `pypa/gh-action-pypi-publish@release/v1`
  is a composite action. Bitbucket runs no CI.

### 16. Milestones
- [x] M0 Project scaffold (pyproject, src layout, pytest, ruff, `LICENSE` with GPL v3 text, gettext setup + `po/`)
- [x] M0 `tox.ini` (py313, py314, lint, type, i18n), run locally
- [x] M0 GitHub repo + Bitbucket mirror
- [x] GitHub Actions running the tox envs (#56)
- [x] M1 Runner + version / supported-command detection (works with the current UI build)
  - Finding: `globalprotect` exits with **code 0 even for rejected commands**. Rejection is detected from the
    text `Cannot parse your input.` followed by the accepted commands (fixtures in
    `tests/fixtures/ui-6.2.8-1057/`). Non-zero exit codes still raise `GPCommandFailed`.
- [x] M2 Install the CLI-only package (on the Pardus 25.2 VM); capture real output as fixtures (§2a)
- [x] M2 Work through issues #1–#15 (§2a)
- [x] M2 Status / connect / disconnect
  - `connect()` is wired (arguments, auth, prompts, MFA) and checks for the `Connected` line; `disconnect()`
    checks for `GlobalProtect Status: Disconnected`; `status()` reads `show --status` (#22). Recorded from the
    real client: `show --status` while connected (`GlobalProtect status: Connected`) and `show --details`
    while connected (#34).
- [x] M2 All other subcommands from §10 (#27; outputs while connected: #34, `report-issue`: #32)
- [x] M2 `Authentication`, `UsernameAuth`, `CertificateAuth`, `SAMLAuth` — built and tested with fakes
  - [ ] verify the `import-certificate` passphrase prompt and success text against the real client (left
    open: it needs a certificate in GlobalProtect on the VM; the login prompts were checked in #11)
- [x] M2 pty runner with prompt detection; MFA challenges (`Challenge`, `on_challenge`) — tested with stand-in
  programs (echo off, timeouts, process-group kill, answering time not counted)
  - [x] verify against the real client (#11): the tty; after a wrong code `Invalid username or password:`,
    which fails the login (#47)
- [x] M2 `known_portals()` reader for `pangpa.xml` — works on the UI build's file
  - [x] verify the CLI-only client writes the same file (#11: yes, on the VM and the user's machine)
- [x] M3 `pardus-gp` command-line tool (§10a)
  - [x] command and the implemented commands, text + JSON output, `--lang`, Turkish (#23)
  - [x] settings file and `config` (#24)
  - [x] journal logging and `--log-level` (#25)
  - [x] keyring: `--remember`, `forget` (#26)
  - [x] remaining commands (#27)
- [x] M4 TUI (full-screen terminal app with mouse support: status, connect/disconnect, MFA prompts, advanced commands, settings: language + dark/light)
  - [x] `StatusWatcher` in the library (#36)
  - [x] main screen: `--tui`, live status, connect/disconnect, login and MFA modals, remember password (#37)
  - [x] advanced screen: the remaining commands (#38)
  - [x] settings screen, theme, notifications (#39)
  - [x] layout: status panel while connected (#48), one Connect/Disconnect button (#49), fit 80×24 (#50)
- [x] M5 Create the Pardus (Debian 13) VM for GUI/.deb work (user)
- [x] M5 GTK 4 + libadwaita desktop app (one window: main page with login, connect/disconnect and connection panel; Advanced and Settings pages; About dialog; dark/light; asks before closing; no tray icon)
  - [x] app window and main page while disconnected (#51)
  - [x] connection panel and Disconnect while connected (#52)
  - [x] Advanced page (#53)
  - [x] Settings page, theme and language (#54)
- [x] M6 Turkish translation complete (`po/tr.po`) for library, CLI, TUI, GUI
- [x] M6 Packaging: PyPI package and .deb for Pardus (Debian 13), including compiled translations
  - [x] PyPI package: sdist and wheel with compiled translations, release workflow (#58); 0.1.0, 0.1.1 and 0.1.2 on PyPI
  - [x] .deb package for Pardus (Debian 13): `pardus-gp` with wheels and its own venv, desktop files, bundle
    with GlobalProtect (#59); built and installed on the VM; lintian clean; built and checked in CI

## Open questions
> When a question is decided: remove it here, update the design section, and add a dated row to **Change**.

- **Gateway DNS (#60): the stale `gpd0` profile.** PanGPS's `nmcli connection modify` leaves
  `/etc/NetworkManager/system-connections/gpd0.nmconnection` behind. Whether and how to deal with it is not decided.

## Change
> Append-only. ISO dates, newest at the bottom.

| Date       | Decision | Notes |
|------------|----------|-------|
| 2026-12-14 | Project is a Python wrapper for the GlobalProtect CLI; GUI comes later | from user |
| 2026-12-14 | `todo.md` is the design document; Change log is an append-only table | from user |
| 2026-12-14 | Backend: CLI-only GlobalProtect package (replaces the UI build); not log parsing, not openconnect | from user |
| 2026-12-14 | Auth: `Authentication` base class with `UsernameAuth` and `CertificateAuth`; passed to `GlobalProtect` (default) and overridable in `connect()` | from user; SAML deferred to Open questions |
| 2026-12-14 | Portals: no own config file; read GlobalProtect's `~/.GlobalProtect/pangpa.xml` read-only (tolerant parser, fail soft) | from user |
| 2026-12-14 | GUI toolkit: GTK (PyGObject), not Qt; core stays GTK-free, GUI is an optional extra | from user; GTK version and GUI Python env moved to Open questions |
| 2026-12-14 | GUI is a system tray app: GTK 3 + Ayatana AppIndicator (GTK 4 / libadwaita dropped, no tray support) | from user |
| 2026-12-14 | Python ≥ 3.13 (Debian 13 system Python; tested on 3.13 and 3.14). Distribution: pip and .deb (.deb uses system `python3` + `python3-gi`) | from user; 3.14-only rejected because Debian 13 has no Python 3.14 |
| 2026-12-14 | License: GNU GPL v3 | from user; "only" vs "or later" moved to Open questions |
| 2026-12-14 | License SPDX id: `GPL-3.0-or-later` | from user |
| 2026-12-14 | Purpose: a working replacement for the broken official GlobalProtect UI on Pardus; not a graduation project, no external deadlines | from user |
| 2026-12-14 | Auth scope: support every method the `globalprotect` CLI supports; adds `SAMLAuth` (browser login via Firefox) | from user |
| 2026-12-14 | GUI dev environment: Pardus (Debian 13) VM with system Python 3.13 + `python3-gi`; `.venv` on the dev machine for core/CLI only | from user; VM to be created later |
| 2026-12-14 | MFA: runner uses a pty and detects prompts; unknown prompts become challenges; `connect(on_challenge=...)` callback answers SMS/OTP codes; CLI uses getpass, GUI a dialog | from user |
| 2026-12-14 | Names: product "Pardus GP Client"; PyPI/CLI `pardus-gp`, import `pardus_gp`; Debian `python3-pardus-gp` + `pardus-gp`; not-affiliated notice | from user; "Pardus Global Protect" dropped (trademark) |
| 2026-12-14 | No user switching: pardus-gp always runs `globalprotect` as the invoking user (no `run_as`, no root-mode GUI) | from user; multi-user / sudo GUI idea rejected |
| 2026-12-14 | Support every `globalprotect` subcommand and option (§10 Command reference); yes/no prompts handled as `CONFIRM` challenges, security questions never auto-accepted | from user |
| 2026-12-14 | Four parts: Python library, CLI, full-screen TUI (`--tui`) and GTK GUI (`--gui`); frontends only call the library | from user; TUI toolkit moved to Open questions |
| 2026-12-14 | TUI must support mouse clicks (and stay fully usable by keyboard) | from user |
| 2026-12-14 | TUI toolkit: Textual (optional `pardus-gp[tui]`; .deb depends on `python3-textual`) | from user; chosen over curses for built-in mouse support |
| 2026-12-14 | Dependency versions: core has none; pip extras + dev tools pinned exactly (`==`, Debian 13 versions); .deb uses tight ranges (`>= ver, << next minor`); bumps logged here | from user |
| 2026-12-14 | Multi-language support in library, CLI, TUI and GUI via gettext; English + Turkish now; stable error `code`s; `--lang` / `set_language()` override | from user (requirement); gettext design proposed by Claude |
| 2026-12-14 | Language order: `--lang` > settings file > system locale > English. Own settings file `~/.config/pardus-gp/settings.ini` (configparser); set from GUI, TUI or CLI | from user (order, settings); file path/format proposed by Claude |
| 2026-12-14 | Dark/light mode for TUI and GUI: `[ui] theme = system \| light \| dark`, `--theme`; system preference from the XDG desktop portal; live switching | from user (requirement); portal/live-switch design proposed by Claude |
| 2026-12-14 | Errors: raise Python built-ins when one fits (`ValueError`, `FileNotFoundError`, …); own `GPError` subclasses only otherwise; dual inheritance where both apply (`GPNotInstalled` + `FileNotFoundError`, `GPTimeout` + `TimeoutError`); added `GPCommandFailed` | from user (rule); class details proposed by Claude |
| 2026-12-14 | Notifications on state changes (GUI desktop notifications, TUI toasts; translated; can be turned off) | from user; mechanism proposed by Claude |
| 2026-12-14 | Run alongside the official GlobalProtect UI; never stop/hide/replace it | from user |
| 2026-12-14 | Minimum GlobalProtect client 6.2.8 (tested 6.2.8-1057); older → `GPUnsupportedVersion` | from user (installed version); new exception by Claude |
| 2026-12-14 | Save passwords in the system keyring (Secret Service via libsecret / GNOME Keyring; Pardus ships GNOME or XFCE, never KDE); opt-in, never plaintext, MFA codes never stored | from user (keyring); libsecret + details proposed by Claude |
| 2026-12-14 | No autostart: tray app not started at login, no auto-connect on start | from user |
| 2026-12-14 | Output: human-readable by default; machine-readable with `-m` / `machine_readable=True` (JSON, stable keys, untranslated) | from user (flag); JSON format proposed by Claude |
| 2026-12-14 | Sync API only; no asyncio API (frontends use worker threads) | from user |
| 2026-12-14 | Status detection: `show --status` is the source of truth with adaptive polling; event-log mtime only triggers an immediate poll, log text never parsed | from user (approved Claude's recommendation) |
| 2026-12-14 | `utils.py` in every package: UPPER_CASE constants, `Fixer` (static, returns corrected value) and `Checker` (static, raises, never returns bool); sub-package versions inherit from the parent's | from user; `Final` typing and error details proposed by Claude |
| 2026-12-14 | `Checker` methods (`is_…`) return `bool` and never raise; the caller raises the error. Replaces the earlier "Checker raises" rule | from user |
| 2026-12-14 | Logging to the systemd journal via stdlib `SysLogHandler` (ident `pardus-gp`); no own log file; level setting; secrets never logged; library adds no handlers | from user (journal); design proposed by Claude |
| 2026-12-14 | Hosting: GitHub main repo, Bitbucket read-only mirror. CI: GitHub Actions only, Python 3.13 + 3.14 | from user |
| 2026-12-14 | Tests run with tox locally for now (py313, py314, lint, i18n); GitHub Actions added later | from user; replaces "CI: GitHub Actions" for now |
| 2026-12-14 | Code quality: mypy strict; ≥ 90 % branch coverage for core, CLI, TUI; GTK window code excluded (logic in counted view models) | from user (mypy, 90 %); scope proposed by Claude |
| 2026-12-14 | Releases: SemVer from `0.1.0`, `CHANGELOG.md` (Keep a Changelog), tags `vX.Y.Z`, .deb `X.Y.Z-N` | from user (approved Claude's recommendation) |
| 2026-12-14 | Documentation in English only (software UI stays translated) | from user; API-docs tool still open |
| 2026-12-14 | Docs: README + docstrings only, no generated API docs | from user |
| 2026-12-14 | Combinable pip extras: `tui`, `gui`, `keyring`, `test`, `lint`, `type`, `docs`, `dev`, `all` | from user |
| 2026-12-14 | Pinned to Debian 13 versions: `textual==2.1.2`, `PyGObject==3.50.0`, build `setuptools==78.1.1`; dev tools pinned exactly, transitive ones in `constraints-dev.txt` | M0; versions checked on sources.debian.org and PyPI |
| 2026-12-14 | M0 scaffold done: package, `utils.py` (Fixer/Checker), gettext i18n (en, tr), tox green (py313, py314, lint, type, i18n; 100 % branch coverage) | M0 |
| 2026-12-14 | M1 done: `SubprocessRunner`, `GlobalProtect.version()/check_version()/commands()/supports()/is_cli_build()`, errors, parser, real UI-build fixtures; rejected commands detected by text (exit code is always 0) | M1 |
| 2026-12-14 | M2 (without real client): `PtyRunner`, `PromptPatterns` (per-command rules: `passcode` = certificate passphrase for `import-certificate`, MFA code for `connect`; strong MFA words before `password`), `Challenge`/`on_challenge`, auth classes, `connect()`, `import_certificate()`. A credential asked twice = rejected (`GPAuthError`); answers must be one line; portal/gateway must look like a host (no leading `-`); time spent answering does not count toward the timeout | Claude, during M2 |
| 2026-12-14 | `Checker.is_number` is typed `TypeIs[int \| float]` so callers need no second `isinstance` | from user's review |
| 2026-12-14 | `known_portals()` returns `KnownPortal(address, username, is_last_used)`, last-used first; read with regular expressions (file is not valid XML), read-only, fails soft to `()`; files over 1 MiB ignored; option-like names (leading `-`) skipped; test fixture is made-up, never a copy of a real file | Claude, during M2 |
| 2026-12-14 | Replaces the official UI instead of running alongside it: the UI build's CLI cannot connect and both builds are the same `globalprotect` package. Users install the CLI-only package (`./gp_install.sh --cli-only`); on a UI build frontends show a clear "install the CLI-only package" error. Replaces the 2026-12-14 "runs alongside" decision | from user |
| 2026-12-14 | Dev/test target for M2+ is a Pardus 25.2 VM (Debian 13, Python 3.13.5, XFCE, snapshot) with the CLI-only build installed; the dev machine keeps the UI build. Findings and library gaps recorded in §2a; fixtures in `tests/fixtures/cli-6.2.8-1057/` | from user |
| 2026-12-14 | Bugs and enhancements are never fixed directly: every finding becomes a GitHub issue (created with `gh` as mshemuni on mshemuni/pardus-gp, existing labels); work happens per issue. VM findings filed as #1–#15 | from user |
| 2026-12-14 | `supports(cmd, options)` takes options from a per-release table copied from `man globalprotect` (§10) when `help` lists none; the man page is never parsed at runtime | #6 |
| 2026-12-14 | Errors are detected from the output, since the CLI-only build always exits 0: `Error: …` → `GPCommandFailed(reason=…)`; usage messages → new `GPUsageError(GPCommandFailed)`; empty output of a `show` option → `GPCommandFailed`; `help` and `show --error` output is data | #7 |
| 2026-12-14 | `disconnect` with nothing connected (`Configuration was not downloaded, …`) raises new `GPNotConnected(GPCommandFailed)`, code `not_connected`, client text as `reason`; not a success, but catchable on its own | #17 (user chose the subclass) |
| 2026-12-14 | `disconnect(*, reason, passcode, ticket, on_challenge)`: reason/ticket as options (one line, not starting with `-`); the passcode is a secret and only answers a passcode prompt, never argv, even though the man page shows `--passcode`; with nothing connected it still raises `GPNotConnected` (#17), not "already disconnected" as #13 proposed | #13 (user chose prompt-only and to keep #17) |
| 2026-12-14 | `show --error` is read by `last_error() -> str \| None` (replaces planned `errors()`): the last remembered error, never the current state; state comes only from `show --status`; frontends show it as "last error" and notify only when it changes; empty output = no error | #14 |
| 2026-12-14 | `ssl_only() -> SslOnlySetting(enabled, changeable)` reads `show --ssl-only`; `set_config(*, ssl_only: bool)` runs `set-config --ssl-only yes\|no` (the binary's usage text, not the man page's toggle), reads the setting first and raises new `GPNotAllowed(GPError, PermissionError)`, code `not_allowed`, if the portal locks it. Syntax still to be verified on a portal that allows the change | #12 |
| 2026-12-14 | `set-config --ssl-only yes\|no` verified on the VM: the man page's bare toggle is rejected with the usage text. A failed set prints `Set ssl-only is failed, error is <reason>` (exit 0); `set_config()` reads it (`Not allowed from portal.` → `GPNotAllowed`, others → `GPCommandFailed`) and no longer reads `show --ssl-only` first. Success output still unrecorded (no portal that allows the change) | #12 |
| 2026-12-14 | A credential asked twice is rejected only when the same host asks: the host comes from the last `<host> - … Enter login credentials` line (`parser.find_login_host()`), so the gateway may ask once more after the portal; no host named = one host. Refines the M2 rule | #19 |
| 2026-12-14 | Prompts in the portal's language: the default `connect` prompt rules gain Turkish words (username, password, one-time/verification, code; SMS hints `telefon`, `kısa mesaj`); no `prompt_rules=` argument for now. Only `OTP Kodunu Giriniz:` is recorded; the other Turkish texts are guesses | #20 (user chose Turkish words only) |
| 2026-12-14 | `connect(portal=X)` refuses with new `GPPortalChanged(GPError)`, code `portal_changed`, when X is not the last-used portal in `pangpa.xml`, because GlobalProtect would send that portal's saved password to X; `forget_saved=True` runs new `remove_user()` (`remove-user`, answered `y`) first. Gateway-only connects are not checked | #21 (user chose refuse unless asked) |
| 2026-12-14 | `status() -> Status(state, text)` reads `show --status` (`GlobalProtect status: <state>`, any case; last line counts); unknown words → `UNKNOWN` with the text kept, no line → `GPParseError`; `OnDemand mode.` counts as DISCONNECTED. `connect()` raises `GPCommandFailed` unless the output has a `Connected` line; `disconnect()` unless it has a DISCONNECTED status line. Both still return `CommandResult` | #22 (Claude; on-demand mapping open to change) |
| 2026-12-14 | CLI uses short verbs of its own (`status`, `connect`, `portals`, …), not `globalprotect`'s names; password by hidden prompt or `--password-stdin`, never argv; M3 split into issues #23–#27 | from user (#23) |
| 2026-12-14 | `pardus-gp` built (#23): `output.py` with `format_result()` (text or JSON, `"schema": 1`, `"type"` key per result), `cli.py`, `python -m pardus_gp`; questions on `/dev/tty` through the file descriptor; usage errors in JSON too with `-m`; `Status` text shown in parentheses only when it says more than the English state name | Claude, during #23 |
| 2026-12-14 | `show --error` `No error.` means no error (`last_error()` → None); connect steps in `show --status` (`Discovering network...`, and `Retrieving configuration...` as a guess) count as CONNECTING | #28, #29 |
| 2026-12-14 | After a `connect()` that stops once the client started (`GPAuthError` family, `GPTimeout`, Ctrl-C), the library runs `disconnect` (best effort, no passcode asked, its failure only logged) and re-raises the original error; errors before the client starts skip it. Checked once on the VM (stopped at the username prompt, ended Disconnected); the OTP-stage case is covered by tests only | from user (#30) |
| 2026-12-14 | Settings file (#24): `config list\|get\|set`, CLI names `language`/`theme`/`notifications`/`log-level`; reading never fails, writing keeps unknown keys, an unparsable file is kept as `settings.ini.broken`, atomic replace; CLI language order `--lang` > settings > system | Claude, during #24 |
| 2026-12-14 | Journal logging (#25): `journal.log_to_journal()`, `--log-level` > `log-level` setting > info; without `/dev/log` the CLI logs to stderr only with `--log-level` (replaces "falls back to stderr"); the journal socket is probed before use; tests never write to the real journal | Claude, during #25 |
| 2026-12-14 | Saved passwords (#26): libsecret without unlock prompts (locked/missing keyring = unavailable, ask every time); rejected saved password → ask again, retry once, offer to save; `forget [PORTAL] [-u USER]` instead of `forget --portal X`; `remove-user` also clears ours for the last-used portal | Claude, during #26 |
| 2026-12-14 | The remaining §10 commands (#27): one method each; `rediscover_network()` refuses unless connected (it never ends while disconnected); `set_preferred_gateway()` always passes `--name`; `report-issue` not wrapped (#32); outputs while connected to be recorded (#34). CLI names: `details`, `statistics`, `host-state`, `notifications`, `welcome-page`, `gateways`, `prefer-gateway`, `rediscover`, `resubmit-hip`, `collect-log`, `client-log`, `dirs` | from user (#27: which commands may run on the VM; leave `report-issue` out), Claude |
| 2026-12-14 | #27 commands checked while connected (#34): `show --details`/`--statistics`/`--manual-gateway`, `--notification`/`--welcome-page` and `rediscover-network` match the parsers, no code change; fixtures and docs record it. `set-preferred-gateway` success, `set-log` output and the Preferred-column mark stay unrecorded | from user (connected output in #34), Claude |
| 2026-12-14 | M4 split into issues #36 (`StatusWatcher`, library) → #37 (main screen) → #38 (advanced screen) → #39 (settings); TUI checked on the VM with Debian's `python3-textual` 2.1.2 over ssh, no real connects (fakes and `Pilot` for those) | from user |
| 2026-12-14 | `StatusWatcher` (#36): first `on_change` has `old=None`; UNKNOWN polled fast; event log appearing rings the doorbell; handler exceptions logged, never stop the thread; intervals become settings with #39 | Claude, during #36 |
| 2026-12-16 | The CLI runs one session at a time (#41): the "Unable to establish a new GlobalProtect connection…" refusal (exit 1) raises new `GPBusy(GPCommandFailed)`, code `busy`; `StatusWatcher` gets `on_busy` (not an error, fast polls); TUI covers its main screen while GlobalProtect is busy and shows "Connecting…"/"Disconnecting…" for its own actions; CLI adds a hint | from user (fix #40, #41), Claude |
| 2026-12-16 | `StatusWatcher` reports the first good poll after a failed or busy one even with the same state (#40); frontends toast only on a state change | from user (fix #40, #41), Claude |
| 2026-12-16 | TUI asks before Disconnect and Quit (#43): yes/no dialogs with No focused; Quit says the VPN connection is left as it is; one question at a time; Ctrl+Q also works over the busy notice | from user |
| 2026-12-16 | TUI portal field becomes an editable dropdown (#44): text field + ▼ button and Down key open the list of `known_portals()` in the `pardus-gp portals` format (`*` = last used, filled in and highlighted); choosing fills the portal and its username; Escape or leaving the list closes it; the list opens inline below the field | from user, Claude |
| 2026-12-16 | Copyright and About (#42): `© TÜBİTAK BİLGEM` in every frontend, one shared About text; CLI `--version` prints it; TUI copyright line above the key footer, About dialog on F1 or a click on the line (F1 works over the busy notice too); the GUI part waits for M5 | from user (#42), Claude |
| 2026-12-16 | `--version` prints only the version; the `version` command is renamed `about` and prints everything: both versions, description, copyright, license (JSON `type: about`); a client that cannot be asked only leaves its version out (#42) | from user |
| 2026-12-16 | TUI Advanced screen (#38): F4 from the main screen; a menu of information views (details, statistics, host state as a tree, gateways with Make preferred, notifications, welcome page, last error, directories, versions) and actions (SSL only, rediscover, resubmit HIP, GlobalProtect log level, support archive, import certificate, remove saved credentials). Views read when first shown and on F5/Refresh and show the CLI text; actions always ask first and run under the busy notice. The work behind CLI commands and these actions moved to `frontend.py`, shared. Our own threads still collide on the one-session lock (#45) | from user (#38), Claude |
| 2026-12-16 | Our own commands take turns (#45): every `globalprotect` run of this process holds one re-entrant lock shared by all `GlobalProtect` objects (the client's session is per user). A command waits up to `session_wait` (10 s) for the one before it, then raises `GPBusy` without running; so a status poll behind a connect waiting for an OTP is reported as busy, as before. `GPBusy` from another program is unchanged, and the Advanced screen keeps its short retry for those | from user (#45), Claude |
| 2026-12-16 | TUI Settings screen (#39): F6 from the main screen; language (System default / English / Türkçe, each name in its own language), theme (System / Light / Dark) and notifications, each saved at once. The theme applies live; a new language offers a restart, which starts the same command again (`os.execv`, labels are translated at import). Under `--lang` the language is only saved, and the screen says so. `--theme system\|light\|dark` for this run, only with `--tui`. `system` reads the portal through PyGObject (`appearance.py`, core, optional like the keyring): `ReadOne`, then `Read` for older portals (KDE on the dev machine has only `Read`); it follows `SettingChanged` in its own GLib thread. On Pardus XFCE the portal answers 0 (no preference) even with the dark Pardus theme, so `system` shows light there | from user (#39, PyGObject), Claude |
| 2026-12-16 | System theme on XFCE (#46): when the portal has no preference (XFCE always answers 0), XFCE's GTK theme decides, read from xfconf (`xsettings` `/Net/ThemeName`) over D-Bus; a name with a "dark" part is dark. The portal still comes first. xfconf, not gsettings: it is XFCE's own store (Pardus copies the name to gsettings too). The monitor also listens to xfconf's `PropertyChanged` and reads both again on any change. Checked on the VM: dark at start, follows switches both ways | from user (#46), Claude |
| 2026-12-16 | `report-issue` is never wrapped (#32 closed as not planned): we do not help Palo Alto gather reports. `collect-log` (a local archive) is unaffected | from user (#32), Claude |
| 2026-12-16 | Connected outputs (#35), on the user's machine: `set-log --level debug` → `Set is successful.`, now required (other output raises). `set-preferred-gateway --name` → `Invalid response from PanGPA.` while connected too (portal with one manual gateway), so it never succeeded and the Preferred mark stays unrecorded; the parsers keep their current rules. Fixtures added | from user (#35, connected; approved `set-log --level debug`), Claude |
| 2026-12-16 | Real login checks closed (#11): the CLI build writes `pangpa.xml`; codes are read from the tty. After a wrong OTP the client prints `Invalid username or password:` (fixture `connect-wrong-otp-terminal.txt`); `connect()` answers it instead of failing the login, filed as #47. Not tried again on purpose: each failed login makes GlobalProtect forget the saved credentials | from user (#11, typed one wrong OTP), Claude |
| 2026-12-16 | A rejected login fails at once (#47): `Invalid username or password` (after a wrong OTP, looks like a prompt) is never answered, so no password or typed text is sent in reply; `GPAuthError` "GlobalProtect rejected the login: wrong username, password or code. Try again.", also when the command ends with that text; `connect` then disconnects as for other failures. Tested on the recorded bytes, not again live (each failed login drops the saved credentials) | #47, Claude |
| 2026-12-16 | TUI layout: fit 80×24 (one-line fields with labels on the left, no clock icon or `^p palette`, #50); while connected the login form gives way to a status panel with portal, gateway, IP and connected since from `show --details` (#48); one Connect/Disconnect button, Quit only by Ctrl+Q/footer (#49); Textual's own themes stay, no Pardus theme | from user (chose each), Claude (proposals from 100×30 and 80×24 renders) |
| 2026-12-16 | TUI fits 80×24 (#50): one-line fields with labels on the left, compact footer, no header icon, command palette off. Every full screen (main, Advanced, Settings and later ones) has the copyright line on the footer through one shared frame, `PageScreen`; a test keeps future screens to it. Advanced menu widened to 37 columns so no Turkish item wraps. Checked headless at 80×24 in English and Turkish, also on the VM with Debian's Textual 2.1.2 | from user (#50 and its comment), Claude |
| 2026-12-16 | TUI connection panel (#48): while connected the form gives way to a panel with portal (last used per `pangpa.xml`, else the form's), gateway with address, assigned address and connected since, counted on every second; `show --details` read on Connected and F5 (Refresh, listed only while connected); a failed read shows a red line and `-`. Checked at 80×24 in English and Turkish, also on the VM | from user (#48), Claude |
| 2026-12-16 | TUI one action button (#49): Connect or Disconnect by state, Disconnect only while connected (an unknown state shows Connect; F3 still disconnects); Quit button removed, Ctrl+Q and the footer keep it. Checked at 80×24 in English and Turkish, also on the VM | from user (#49), Claude |
| 2026-12-16 | M4 (TUI) closed: main screen, Advanced, Settings, theme, notifications and the 80×24 layout (#36–#39, #48–#50) are done. The command stays `pardus-gp` only; a short `pgp` alias was dropped as redundant | from user |
| 2026-12-16 | Tray icon abandoned: the GUI is ordinary GTK windows, no tray icon, no Ayatana AppIndicator dependency. Reopens GTK 3 vs GTK 4 and what closing the main window does (Open questions) | from user |
| 2026-12-16 | GUI toolkit: GTK 4 + libadwaita (replaces GTK 3, which was only for the tray). Debian 13: GTK 4.18.6, libadwaita 1.7.6; .deb depends on `gir1.2-gtk-4.0` and `gir1.2-adw-1`. Dark mode through `Adw.StyleManager`, forced from our own `system` detection (libadwaita's default would miss XFCE's dark theme) | from user (GTK 4, libadwaita), Claude (versions from the VM, dark-mode note) |
| 2026-12-16 | Closing the GUI's main window asks first like the TUI's Quit, then quits; the VPN connection is left as it is and nothing runs in the background. On start the GUI reads the status and shows Disconnect if already connected | from user |
| 2026-12-16 | GUI layout: one window (single instance) with a ☰ menu; the main page mirrors the TUI's main screen (login rows, one Connect/Disconnect button, connection panel while connected, F5); Advanced is a page in the window, Settings an `Adw.PreferencesDialog`, About `Adw.AboutDialog`; copyright line at the bottom opens About. Keys: the TUI's F-keys plus GNOME's (Ctrl+, Ctrl+?, Escape). App icon is a placeholder (`network-vpn-symbolic`, one constant) until an own icon | from user (window, main page, keys, placeholder icon), Claude (single instance, busy spinner, dialogs) |
| 2026-12-16 | M5 split into issues #51 (app window, main page while disconnected) → #52 (connected view) → #53 (Advanced page) → #54 (Settings); built and checked on the Pardus 25.2 VM with the system Python and `python3-gi` | from user |
| 2026-12-16 | GUI app window and main page while disconnected (#51): `pardus-gp --gui` (`--theme` now with `--tui` or `--gui`; both at once is a usage error), single instance with application id `tr.org.pardus.PardusGP`. The question bridge moved from `tui/bridge.py` to the core `pardus_gp.dialogs` (no UI toolkit), used by both apps. Decisions in `gui/model.py`, GTK in `gui/windows/`. Checked on the VM with the real client: portal list, prompts as dialogs, busy spinner, cancel toast, About, shortcuts, asking before closing, second start, English/Turkish, light/dark | from user (#51), Claude (app id, dialogs module, stubs install) |
| 2026-12-16 | The GUI also runs on Pardus 23 (Debian 12: GTK 4.8, libadwaita 1.2), so it works on the dev machine: `gui/windows/compat.py` uses the newer widget where libadwaita has it (ToolbarView, AlertDialog, AboutDialog, SwitchRow, Spinner, plain-text toasts) and the 1.2 one otherwise; the shortcuts window is built from a Builder description (adding shortcuts in code needs GTK 4.14). In a venv, PyGObject 3.50.0 (the `gui` extra) builds against the system's girepository 1.0. The .deb still targets Pardus 25 | from user (run locally), Claude (compat layer) |
| 2026-12-16 | GUI connected view (#52), as the TUI's #48/#49: while connected the login rows give way to a panel (portal, gateway with address, assigned address, connected since counted every second; values selectable), read on connect and on F5; a failed read shows a red line and `-`. The one button is a red Disconnect while connected (asks first; F3 too). Keys only work when their action can run. Checked on the VM (libadwaita 1.7) and locally (1.2) against a scripted connected client, since a real connect needs the account's password and OTP | from user (#52), Claude |
| 2026-12-16 | GUI Advanced page (#53): F4 / ☰ → Advanced slides in a page (list of the TUI's views and actions, the chosen one beside it; the window widens), ← / Escape / F4 go back. Views read when first shown and on F5 or Refresh; host state as expandable rows; each gateway has Make preferred; actions ask first and run under the busy spinner. Import certificate has Browse… (`Gtk.FileDialog` from GTK 4.10, else `Gtk.FileChooserNative`). `when_free` moved from the TUI to `frontend.py`, shared. Failed actions now show their message in an error dialog (a toast cut long GlobalProtect errors), also for Connect / Disconnect; a cancelled question stays a toast. Checked on the VM (real client for the views, a scripted client for the actions) and locally on libadwaita 1.2 | from user (#53), Claude (page instead of NavigationView, Browse…, error dialog) |
| 2026-12-16 | GUI Settings page (#54): F6, Ctrl+, or ☰ → Settings slides in a page like Advanced (not a dialog: libadwaita 1.2 has only a separate preferences window, so it is one look on every version); ←, Escape or F6 go back, F4 switches to Advanced. Not while an action runs; F2/F3 work only on the main page. Language, theme and notifications, each saved at once to `settings.ini`; the theme applies at once and System follows the desktop live (XFCE included). A new language asks to restart, and the same command starts again in its place (`run_gui` now returns `GuiExit(status, restart)`); under `--lang` it is only saved, with a note on the page and a "Saved." toast. Checked on the VM (XFCE dark/light switch, Light, English after restart, `--lang tr`, keys) and locally on libadwaita 1.2 | from user (#54; a page, not a dialog), Claude (restart in place) |
| 2026-12-16 | GUI known-portal list (#55): a long line (portal and username) shortens in the middle when the list is narrow, with the whole line as its tooltip; GTK no longer warns at start. Checked on the VM | from user (#55), Claude (middle ellipsis) |
| 2026-12-16 | The CLI does not echo the OTP either (#10): a real MFA login on the VM (CLI-only 6.2.8-1057) through `PtyRunner`, the code typed hidden by the user, gave `OTP Kodunu Giriniz:` then `Connecting...` / `Connected` with the code nowhere in the output. With the password result, secrets never reach `CommandResult.stdout`, so the runner needs no redaction | from user (confirm #10), Claude (probe) |
| 2026-12-16 | M5 closed: the GTK 4 + libadwaita desktop app is done (#51-#55: main page, connected panel, Advanced and Settings pages, About, dark/light, asks before closing), built and checked on the Pardus 25.2 VM and on Pardus 23 (libadwaita 1.2). Next: M6 (Turkish translation complete, packaging) | from user |
| 2026-12-16 | M2 nearly closed: issues #1–#15 are all done; `show --status` while connected recorded from a real MFA connect on the VM (`show--status-connected.txt`, raw bytes; the parser reads it as is). Left open: checking `import-certificate`'s passphrase prompt and success text, which needs a certificate in GlobalProtect on the VM | from user (skip the certificate), Claude |
| 2026-12-16 | M6 Turkish translation done: `po/tr.po` covers library, CLI, TUI and GUI (288 messages, none untranslated or fuzzy), judged good enough by the user. Next: packaging | from user |
| 2026-12-16 | Unsupported system languages fall back to English (#57): an unsupported locale (`de_DE.UTF-8`, `C.UTF-8` on GitHub's runners) crashed every frontend with a RecursionError at the first message, because the "unsupported language" error was itself translated. `resolve_system_language` now checks with `Fixer.language_code`, which never raises or translates; `Fixer.language` still raises for `--lang`/API callers | from user (English fallback), Claude (found by #56's CI) |
| 2026-12-16 | CI on GitHub Actions (#56): `.github/workflows/tox.yml` runs every tox env (`py313`, `py314`, `lint`, `type`, `i18n`) as its own job on every push and pull request (Ubuntu 24.04, `tox==4.68.4`, gettext for `i18n`); no GlobalProtect or GTK needed. Its first run found #57. Green on the branch with #57's fix | from user (green check on GitHub), Claude (one job per env) |
| 2026-12-16 | M0 GitHub repo + Bitbucket mirror and GitHub Actions (#56) ticked. M6 packaging split into issues #58 (PyPI: sdist and wheel with compiled translations, release workflow) and #59 (.deb: `python3-pardus-gp` + `pardus-gp`, desktop file, build check in a Debian 13 container) | from user |
| 2026-12-16 | .deb design (#59): one package `pardus-gp` instead of `python3-pardus-gp` + `pardus-gp`. It ships wheels (ours with translations, plus Textual and its dependencies) and builds its own venv in `/opt/pardus-gp` at install with `pip --no-index --ignore-installed`: no PyPI at install, system Python untouched, GTK from Debian's `python3-gi`. Desktop entries for the GUI and the TUI, AppStream metadata, app id `tr.org.pardus.PardusGP` confirmed. Shipped with GlobalProtect's CLI-only .deb in a bundle installed by one `apt install` (a .deb cannot install another). Checked on the VM: install, upgrade (-1 → -2), menu entries, launch from the menu entry, remove leaves nothing | from user (wheels, venv, GlobalProtect alongside, desktop files, app id), Claude (venv at install, bundle, --ignore-installed) |
| 2026-12-17 | PyPI build (#58): translations compiled by a `setup.py` `build_py` hook (not a workflow step), so every wheel, also one built from the sdist, has them; the sdist has `po/`, not `.mo`. Release workflow on `v*` tags: tox, build, checks, TestPyPI, then PyPI, trusted publishing. `tools/build_deb.py` now relies on the hook | Claude (hook over workflow step); issue #58 |
| 2026-12-17 | First release 0.1.0 on PyPI (https://pypi.org/project/pardus-gp/0.1.0/), uploaded by hand with an API token from a clean export of `09ac26f`; TestPyPI skipped (the user had PyPI tokens only). Checked: hashes match the local build, a fresh 3.13 venv with `pardus-gp[tui]==0.1.0` from PyPI runs `--version`, Turkish `--help`, `-m status` and the TUI. Open questions of #58 answered: first upload by hand, 0.1.0 released before the .deb. The release workflow skips existing files; later releases go through it once trusted publishers are set up | from user (straight to PyPI), Claude |
| 2026-12-17 | Release workflow uploads to PyPI only: the TestPyPI job is gone (no TestPyPI account; its failed run for `v0.1.0` was deleted). A tag runs tox, build, checks, then PyPI; run by hand it only builds and checks | from user |
| 2026-12-17 | .deb (#59) moves from `/opt/pardus-gp` to `/usr/lib/pardus-gp` (lintian `dir-or-file-in-opt`: Debian packages may not use `/opt`). Also a man page, `DEBIAN/md5sums`, a year in the copyright, and an override for `initial-upload-closes-no-bugs`; lintian `--pedantic` clean. CI job `deb.yml`: build + lintian in `debian:trixie`. Checked on the VM: upgrade from the `/opt` build removes `/opt/pardus-gp`, `0.1.0-1` runs (CLI, man page, GUI from the menu), removal leaves nothing. M6 done | from user (`/usr/lib`), Claude |
| 2026-12-17 | Gateway DNS (#60) is fixed with nmcli, not systemd-resolved, because Pardus ships NetworkManager and not systemd-resolved. After connecting, `nmcli device modify gpd0 ipv4.dns <servers> ipv4.dns-priority 50` applies the servers to the live device, and NetworkManager writes `/etc/resolv.conf` itself. That file is never copied or edited by hand. Open: where the servers come from, and who runs the command (library or dispatcher script) | from user (nmcli; no hand edits to resolv.conf), Claude (`device modify`, tested on the VM with a dummy tun device) |
| 2026-12-17 | Gateway DNS (#60): the library runs `nmcli device modify` right after `connect()`, as the user (polkit `network-control` allows it for active and inactive sessions, checked on the VM), so it works for PyPI and .deb installs alike; no NetworkManager dispatcher script. The servers are read from PanGPS's generated `network/config/resolv.conf` (the lines under `### Added by GlobalProtect ###`), never copied or installed; not from `PanGPS.log`. Still open: the stale `gpd0.nmconnection` | from user (Claude's recommendation) |
| 2026-12-17 | Gateway DNS (#60) is shown, never modified: the connection panel (TUI, GUI) gets a DNS row with the servers in use, read from NetworkManager (`nmcli -g IP4.DNS device show gpd0`), and the CLI's details output and `-m` JSON get the same field. Users cannot add, change or remove DNS servers, and there is no setting to turn the step off | from user (no modification, no setting), Claude (panel row, read from NetworkManager) |
| 2026-12-17 | Gateway DNS (#60) also applies the gateway's DNS suffixes, as `ipv4.dns-search` in the same `nmcli device modify`, read from the `search` line PanGPS writes under `### Added by GlobalProtect ###`; the panel and the details output show them as a second read-only row (`dns_suffixes`). Correction: NetworkManager allows the step for local sessions only; over SSH it is refused and logged, and the connection stays up. Also applied after `rediscover_network()` | from user (suffixes), Claude (rediscover, SSH finding) |
| 2026-12-17 | Release 0.1.1 (the gateway DNS fix, #60): a patch version, though it also adds API (`NetworkManager`, `DnsSettings`, the `dns_*` details fields). Tag `v0.1.1` at `f8a3c35`; the release workflow uploaded to PyPI by trusted publishing, its first upload that way (https://pypi.org/project/pardus-gp/0.1.1/). GitHub release with the .deb built from the tag, the PyPI files and `SHA256SUMS`. Checked: PyPI's files match the workflow's build; a fresh 3.13 venv with `pardus-gp[tui]==0.1.1` from PyPI runs `--version`, Turkish `--help` and imports the new API; the .deb upgrades 0.1.0 on the VM; CI built the .deb from the tag and lintian passed. The DNS step itself was tested by the user on their machine with a venv, not with the .deb | from user (0.1.1, release), Claude (steps, checks) |
| 2026-12-17 | CI actions on Node.js 24 (#61): `upload-artifact` v4 → v7 (`deb.yml`, `release.yml`), `download-artifact` v4 → v8 (`release.yml`); v4 targets the deprecated Node.js 20 and warned on the `v0.1.1` run. The hand-off by name into `dist/` is unchanged; v8 fails on a digest mismatch where v4 warned. Checked on the branch: tox and deb on push, `release.yml` run by hand (builds and uploads `dist/`), and, since the PyPI job runs only on tags, a temporary branch with the same upload → download steps (both files there, checksums match); no annotations on any of these runs. The design note on GitHub Actions also drops its stale "still to come: .deb check (#59)" | from user (#61), Claude |
| 2026-12-18 | One GlobalProtect user per machine (#62): the agent's `GlobalProtect is running for user <name>.` refusal (exit 0, every command but `show --version` and `help`) raises new `GPOtherUser(GPCommandFailed)`, code `other_user`, with `user`, also for `show --error`, so `last_error()` no longer returns it. `StatusWatcher` gets `on_other_user` (slow polls, logged once; falls back to `on_error`). TUI and GUI show "GlobalProtect is in use by user …" as the status, with Connect and Disconnect off and no busy cover; the CLI hint adds that `su`/`sudo` users cannot use it. The open point of the issue: pardus-gp only says to log out and back in (GlobalProtect's own advice); it neither prints `systemctl --user restart gpa` nor restarts the agent itself. README and man page note the limit. Recorded fixture `show--status-other-user.txt` | from user (#62), Claude (no takeover) |
| 2026-12-18 | Release 0.1.2 (the other-user messages, #62; CI actions on Node.js 24, #61): a patch version, though it also adds API (`GPOtherUser`, `StatusWatcher(on_other_user=…)`). Tag `v0.1.2` at `39b402d`; the release workflow uploaded to PyPI by trusted publishing (https://pypi.org/project/pardus-gp/0.1.2/). GitHub release with the .deb built locally from the tag, the PyPI files and `SHA256SUMS`. Checked: PyPI's files match the workflow's build; a fresh 3.13 venv with `pardus-gp[tui]==0.1.2` from PyPI runs `--version`, Turkish `--help`, imports the new API and has the Turkish other-user text; the .deb upgrades 0.1.1 on the VM; CI built the .deb from the tag and lintian passed; the release's files pass `sha256sum -c` after download. The man page date moved to 2026-12-18 for its NOTES section | from user (0.1.2, release), Claude (steps, checks) |
