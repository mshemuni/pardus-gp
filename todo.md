# pardus-gp — Python wrapper for GlobalProtect CLI

## Software design

### 1. Goal & scope
- Wrap the Palo Alto GlobalProtect Linux CLI (`/usr/bin/globalprotect`) in a typed Python API,
  plus our own command-line tool (`pardus-gp`).
- Phase 2: a desktop GUI built on the same API.
- Non-goals (for now): reimplementing the VPN protocol; Windows/macOS support.

### 2. Environment (observed on the dev machine, 2026-12-14)
- OS: Pardus GNU/Linux 23.5 (yirmiuc). Dev Python: 3.14.2 (`.venv`).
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
  replaced by the CLI-only build on dev/target machines. The wrapper still detects the UI build
  and raises `GPCommandUnavailable` with a clear message.
- `globalprotect-openconnect` 2.5.1 (`gpclient`) is also installed. It is a possible alternative backend.
- Possible status sources: `PanGPS.log`, `pan_gp_event.log`, `pangps.xml` in the install dir.

### 3. Requirements
**Functional**
- Version info (`show --version`)
- Connection status / details
- Connect (portal, optional username) / disconnect
- Import certificate, collect logs, launch UI
- Status polling / change notification (needed for the GUI)
- Detect which commands the installed client supports (UI build vs CLI build)

**Non-functional**
- Never use `shell=True`; arguments passed as a list
- A timeout on every call
- Passwords never appear in argv or logs (send them through stdin)
- Typed results (dataclasses/enums), not raw strings
- Testable without a real VPN (fake runner + captured output fixtures)

### 4. Architecture
```
runner    subprocess execution, timeout, stdin for interactive prompts
  ↓
parser    CLI text output → dataclasses
  ↓
client    GlobalProtect class (public API)
  ↓
frontends pardus-gp CLI (argparse) now · GUI later
```
- A `Backend` Protocol sits between client and runner, so an openconnect backend can be added later.
- The runner is injectable, so tests use a `FakeRunner`.

### 5. Project layout
```
pyproject.toml
src/pardus_gp/
    __init__.py
    runner.py     # subprocess wrapper
    parser.py     # output parsing
    models.py     # dataclasses / enums
    errors.py     # exception hierarchy
    auth.py       # Authentication base class + UsernameAuth, CertificateAuth
    client.py     # GlobalProtect API
    cli.py        # pardus-gp command
tests/
    fixtures/     # captured CLI outputs
```

### 6. Data model
- `ConnectionState` (enum): DISCONNECTED, CONNECTING, CONNECTED, DISCONNECTING, ERROR, UNKNOWN
- `Version`: client version string, build
- `Status`: state, portal, gateway, user
- `ConnectionDetails`: assigned IP, gateway IP, protocol, uptime, …

### 7. Errors
```
GPError
├── GPNotInstalled        # binary not found
├── GPCommandUnavailable  # command not supported by this client build
├── GPTimeout
├── GPParseError
└── GPAuthError
```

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
| `SAMLAuth` (later) | — | see Open questions |

- Passing it: `GlobalProtect(auth=...)` sets the default; `connect(portal, auth=None)` can override it per call.
- Secrets never leak: `__repr__` masks the password/passphrase; they never go into argv or logs.
- Lives in `src/pardus_gp/auth.py`.
- To verify against the real CLI-only client (M2): exact prompt texts, the name of the `--username` option,
  and how `import-certificate` asks for the passphrase.

### 9. Tech stack
- Python ≥ 3.11 (developed on 3.14); core uses only the standard library
- pytest for tests, ruff for linting/formatting
- GUI toolkit: TBD (see Open questions)

### 10. Testing
- Unit tests: parser on captured output fixtures; client with `FakeRunner`
- Manual integration test against the real client on the dev machine

### 11. Milestones
- [ ] M0 Project scaffold (pyproject, src layout, pytest, ruff)
- [ ] M1 Runner + version / supported-command detection (works with the current UI build)
- [ ] M2 Install the CLI-only package on the dev machine; capture real output as fixtures
- [ ] M2 Status / connect / disconnect
- [ ] M2 `Authentication`, `UsernameAuth`, `CertificateAuth` (verify prompts against the real client)
- [ ] M3 `pardus-gp` command-line tool
- [ ] M4 GUI
- [ ] M5 Packaging (.deb for Pardus)

## Open questions
> When a question is decided: remove it here, update the design section, and add a dated row to **Change**.

- [ ] SAML: does our portal use it, and how does the CLI-only client handle the browser login? Add `SAMLAuth`? (2026-12-14)
- [ ] Portal address(es): store them in a config file? Where? (2026-12-14)
- [ ] GUI toolkit: GTK4/libadwaita (Pardus-native), Qt (PySide6), or tray-only? (2026-12-14)
- [ ] Minimum supported Python version? (2026-12-14)
- [ ] Distribution: pip, .deb, or both? License? (2026-12-14)
- [ ] Is this a graduation project? Deadlines or required deliverables? (2026-12-14)

## Change
> Append-only. ISO dates, newest at the bottom.

| Date       | Decision | Notes |
|------------|----------|-------|
| 2026-12-14 | Project is a Python wrapper for the GlobalProtect CLI; GUI comes later | from user |
| 2026-12-14 | `todo.md` is the design document; Change log is an append-only table | from user |
| 2026-12-14 | Backend: CLI-only GlobalProtect package (replaces the UI build); not log parsing, not openconnect | from user |
| 2026-12-14 | Auth: `Authentication` base class with `UsernameAuth` and `CertificateAuth`; passed to `GlobalProtect` (default) and overridable in `connect()` | from user; SAML deferred to Open questions |
