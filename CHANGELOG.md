# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.2] - 2026-12-18

Clear messages when GlobalProtect runs for another user.

### Fixed

- When GlobalProtect runs for another user, every command now says so: "GlobalProtect is in use by
  user …", with what to do (#62). It failed with "Cannot understand the output" or "failed (exit code
  0)" before, and `pardus-gp last-error` showed GlobalProtect's refusal as the last VPN error. The
  TUI and GUI show the message as their status and keep Connect and Disconnect off until it ends;
  the CLI adds that a user switched to with `su` or `sudo` cannot use GlobalProtect.

### Added

- `GPOtherUser(GPCommandFailed)`, code `other_user`, with the `user` GlobalProtect runs for (#62).
- `StatusWatcher(on_other_user=…)`: a poll refused for another user; without it, `on_error` gets it.

### Changed

- CI: the workflows use `actions/upload-artifact@v7` and `actions/download-artifact@v8`, which run on
  Node.js 24; v4 targeted the deprecated Node.js 20 (#61). In the release workflow a digest mismatch of
  the downloaded sdist and wheel now stops the upload to PyPI; v4 only warned.

## [0.1.1] - 2026-12-17

The gateway's DNS servers and suffixes now work on Pardus.

### Fixed

- The gateway's DNS servers and DNS suffixes now reach the resolver on Pardus (#60). GlobalProtect only
  edits a stored NetworkManager profile there, so after `connect()` and `rediscover_network()` the
  library gives the tunnel device the gateway's settings itself with `nmcli device modify gpd0 …`, and
  NetworkManager writes `/etc/resolv.conf`. Nothing writes that file by hand. It works from a desktop
  session; over SSH NetworkManager refuses it, which is logged, and the connection stays up.

### Added

- `NetworkManager` and `DnsSettings`: apply the gateway's DNS settings and read back those in use (#60).
- `ConnectionDetails.dns_servers` and `dns_suffixes`, shown read-only in the connection panel (TUI and
  GUI) and in `pardus-gp details` (`-m`: lists `dns_servers`, `dns_suffixes`).

### Changed

- The release workflow uploads to PyPI only, no longer to TestPyPI first.
- The .deb installs to `/usr/lib/pardus-gp` instead of `/opt/pardus-gp` (Debian packages may not use
  `/opt`); upgrading removes the old folder. It now has a man page, `pardus-gp(1)`, and passes lintian.
  A CI job builds it and runs lintian in a Debian 13 container (#59).
- The .deb recommends `network-manager`, for the gateway's DNS settings (#60).
- `SubprocessRunner`'s log lines name the program they run (`nmcli` too), not always `globalprotect`.

## [0.1.0] - 2026-12-17

First release.

### Added

- Project scaffold: `pyproject.toml`, `src/pardus_gp` package, GPL-3.0-or-later license.
- `pardus_gp.utils`: constants, `Fixer` and `Checker`.
- `pardus_gp.i18n`: gettext setup with English and Turkish.
- tox environments for tests (Python 3.13, 3.14), lint (ruff), type check (mypy) and translations.
- `GlobalProtect` client: `version()`, `check_version()` (requires 6.2.8+), `commands()`, `supports()`,
  `is_cli_build()`.
- `SubprocessRunner` and the `Runner` protocol for running `globalprotect` (timeouts, no shell).
- Exceptions: `GPError`, `GPNotInstalled`, `GPTimeout`, `GPCommandUnavailable`, `GPCommandFailed`,
  `GPParseError`, `GPUnsupportedVersion` (stable `code`, translated messages).
- `PtyRunner`: runs commands that ask questions in a pseudo-terminal, detects prompts and answers them
  (echo off, so secrets never appear in output).
- Prompts and MFA: `PromptPatterns`, `Prompt`, `Challenge`, `ChallengeKind` and the `on_challenge` callback.
- Login methods: `Authentication`, `UsernameAuth`, `CertificateAuth`, `SAMLAuth` (secrets masked in `repr`).
- `GlobalProtect.connect()` and `import_certificate()` (output format still to be verified on the
  CLI-only client).
- Exceptions: `GPAuthError`, `GPChallengeRequired`, `GPChallengeCancelled`.
- `GlobalProtect.known_portals()` and `KnownPortal`: portals GlobalProtect remembers, read-only from
  `~/.GlobalProtect/pangpa.xml`, last-used first.

- `GlobalProtect.known_options()` and `utils.GP_KNOWN_OPTIONS`: the options each command accepts, per client
  release, from `man globalprotect` (6.2.8) (#6).
- `GPUsageError` (a `GPCommandFailed`, code `wrong_usage`): the client rejected a command's options; and
  `GPCommandFailed.reason`, the client's own error text (#7).
- `GPNotConnected` (a `GPCommandFailed`, code `not_connected`) and `parser.find_not_connected()`: the client
  found no connection to act on (#17).
- `GlobalProtect.disconnect(*, reason=None, passcode=None, ticket=None, on_challenge=None)`: `reason` and
  `ticket` go to `--reason`/`--ticket`; the passcode, a secret, is never put on the command line and only
  answers the client's passcode prompt. Also `Checker.is_option_value()` (#13).
- `GlobalProtect.last_error()`: the last error the client remembers (`show --error`), or None. It is
  history, not the current connection state (#14).
- `GlobalProtect.ssl_only()` reads `show --ssl-only` into `SslOnlySetting(enabled, changeable)`; the
  CLI-only build prints `no(Not allowed to change)` when the portal locks the setting (#12).
- `GlobalProtect.set_config(*, ssl_only)` runs `set-config --ssl-only yes|no`. The man page describes a
  bare toggle, but 6.2.8 rejects that with its usage text and accepts `yes`/`no`. Its failure text
  (`Set ssl-only is failed, error is  Not allowed from portal.`, exit code 0) is detected: a portal that
  locks the setting raises the new `GPNotAllowed` (a `PermissionError`, code `not_allowed`), other reasons
  `GPCommandFailed`. The success output is not recorded yet (#12).
- `connect()` recognizes Turkish prompts, since portals ask in their own language (a real portal asks
  `OTP Kodunu Giriniz:`): `Kullanıcı adı:` is a username, `Parola:`/`Şifre:` a password, `Tek kullanımlık
  şifre:`, `Doğrulama kodu:` and other `kod…` prompts are challenges, and `telefon` or `kısa mesaj` in the
  message makes a challenge an SMS code. Before, such prompts were unknown, so a Turkish password prompt went
  to `on_challenge` instead of the login (#20).
- `remove_user()` runs `remove-user` (clears the saved credentials and disconnects), answering its `(y/n)?`
  question with `y` (#21).
- `connect(portal=…)` refuses a portal other than the last-used one in `pangpa.xml` with the new
  `GPPortalChanged` (code `portal_changed`): after a login, GlobalProtect sends that portal's saved username and
  password to any portal named next, without asking, even with `--username`. `forget_saved=True` runs
  `remove_user()` first. Connects with only a gateway are not checked (#21).
- `GlobalProtect.status()` reads `show --status` into `Status(state, text)` with the new `ConnectionState`
  enum; `parser.parse_status()`, `find_status()` and `reports_connected()`. A state word the library does not
  know gives `UNKNOWN` and keeps the client's text; `OnDemand mode.` (an on-demand portal, not connected)
  counts as `DISCONNECTED` (#22).
- The `pardus-gp` command (also `python -m pardus_gp`): `status`, `connect`, `disconnect`, `portals`,
  `last-error`, `version`, `ssl-only [on|off]`, `remove-user`, `import-certificate`. `connect` without a
  portal uses the last-used one. Passwords, MFA codes and passcodes are asked on the terminal (hidden), or
  the password is read with `--password-stdin`; never from the command line. `-m` prints JSON
  (`"schema": 1`), `--lang en|tr` picks the language. Exit codes 0, 1 (error), 2 (usage), 130 (Ctrl-C)
  (#23).
- `pardus_gp.format_result(result, machine_readable=False, color=False)`: a result as translated text or as
  JSON (#23).
- Settings file `$XDG_CONFIG_HOME/pardus-gp/settings.ini` (`~/.config/…` by default): `language`, `theme`,
  `notifications`, `log-level`. `pardus_gp.Settings`, `load_settings()` (never fails: a missing, broken or
  wrong value gives the default), `save_settings()` (keeps unknown keys, keeps an unparsable file as
  `settings.ini.broken`, replaces the file in one step) and `settings_path()`. CLI: `pardus-gp config
  list|get|set`; the language order is now `--lang` > settings > system > English (#24).
- Logging to the systemd journal (`journalctl --user -t pardus-gp`): `pardus_gp.journal.log_to_journal()`
  sends the `pardus_gp` logger to `/dev/log` with the tag `pardus-gp`. The CLI uses it at the level from
  `--log-level warning|info|debug` or the `log-level` setting (default info); without a journal it writes
  to stderr only when `--log-level` is given. The library logs connect, disconnect and other changes at
  info, commands and timings at debug, failures with their `code`; never passwords, codes or answers (#25).
- Saved passwords in the system keyring (GNOME Keyring, through libsecret; needs `python3-gi` and
  `gir1.2-secret-1`, imported only when used): `pardus_gp.keyring.PasswordKeyring` (`lookup`, `save`,
  `forget`) and `GPKeyringUnavailable` (code `keyring_unavailable`). A locked or missing keyring counts as
  unavailable: no unlock dialog that would hang over SSH, and never a file instead. CLI: `connect
  --remember`; a saved password is used for the password prompt; if it is rejected it is asked again, the
  connect tried once more, and saving the new one offered. `pardus-gp forget [PORTAL] [-u USER]`;
  `remove-user` also removes our saved passwords for the last-used portal (#26).
- The remaining `globalprotect` commands (#27): `details()` (`ConnectionDetails`), `statistics()`
  (`Statistics`), `host_state(category)` (`HostState`, a tree of `InfoNode`), `notifications()`,
  `welcome_page()`, `manual_gateways()` (`ManualGateway`), `directories()` (`Directories`),
  `collect_log()` (returns the archive's path), `resubmit_hip()`, `set_log(level)`,
  `set_preferred_gateway(name)`, `launch_ui(recover=)` (UI build only) and `rediscover_network()`, which
  refuses unless connected: while disconnected the client never ends and leaves the agent at
  "Discovering network...". CLI: `details`, `statistics`, `host-state [CATEGORY]`, `notifications`,
  `welcome-page`, `gateways`, `prefer-gateway NAME`, `rediscover`, `resubmit-hip`, `collect-log`,
  `client-log debug|dump`, `dirs`. Outputs while connected are not recorded yet (#34); `report-issue` is
  left out (#32).
- `StatusWatcher`: polls `show --status` in a thread and calls `on_change(old, new)` when the connection
  state changes (first call with `old=None`); every 1.5 s while connecting/disconnecting, 10 s otherwise,
  at once after `poll_now()` or when the client's event log changes (its text is never read). Poll
  errors go to `on_error` and the watcher keeps going (#36).
- Terminal app, `pardus-gp --tui` (Textual, the `tui` extra): connect and disconnect with the known portals
  in an editable list, MFA prompts, an Advanced screen with the remaining commands, a Settings screen
  (language, theme, notifications) and an About text; fits an 80x24 terminal and works with the mouse.
- Desktop app, `pardus-gp --gui` (GTK 4 + libadwaita; Debian's `python3-gi`): connection panel with the
  known portals, MFA prompts, Advanced and Settings pages, light and dark theme, English and Turkish; runs
  on GTK 4.8 / libadwaita 1.2 (Pardus 23) and GTK 4.18 / libadwaita 1.7 (Pardus 25). No tray icon.
- Turkish translation of the library, CLI, TUI and GUI.
- Packaging: the wheel's build compiles the translations (`setup.py`, GNU `msgfmt`), so every wheel
  has Turkish; the sdist carries `po/` and the tests, never compiled files. A `v*` tag runs the release
  workflow: tox envs, build, `twine check`, smoke test, upload to TestPyPI then PyPI with trusted
  publishing (#58).
- Packaging: `tools/build_deb.py` builds the `pardus-gp` .deb, which carries wheels and builds its own
  venv in `/opt/pardus-gp` at install (no PyPI, system Python untouched), with menu entries for the
  desktop app and the terminal app; and a bundle with GlobalProtect's CLI-only .deb and `install.sh`
  (#59).

### Changed

- `connect()` raises `GPCommandFailed` unless the client reports `Connected`, and `disconnect()` unless it
  reports `GlobalProtect Status: Disconnected`; before, any output without an error line counted as success
  (#22).

### Fixed

- `GPKeyringUnavailable` is exported from `pardus_gp` like the other errors (#33).
- A `connect()` that stops once the client has started (question not answered or cancelled, credentials
  rejected, timeout, Ctrl-C) now runs `disconnect` before raising: the agent kept the attempt going and
  `show --status` stayed at `Discovering network...`. Best effort; a failing disconnect never replaces the
  original error (#30).
- `status()` reads the step a connect is at (`Discovering network...`, `Retrieving configuration...`) as
  `CONNECTING`; it was `UNKNOWN` (#29).
- `last_error()` returns None for `No error.`, which `show --error` prints when no error is remembered;
  `pardus-gp last-error` showed it as if it were the last error (#28).
- Runners refuse an empty argument list (`ValueError`): a bare `globalprotect` starts the CLI's interactive
  `>>` mode and waited until the timeout (#8).
- Runner output no longer starts with the CLI's spinner clear (`\r` + spaces + `\r`): carriage-return
  overwrites are resolved to the text a terminal would show (`parser.clean_output()`); `SubprocessRunner` no
  longer turns each `\r` into a new line (#4).
- Runner output no longer contains terminal escape sequences (ANSI colors, underline), which the CLI prints
  even into a pipe, e.g. in `help`; `parser.clean_output()` removes them (#5).
- On the CLI-only build, `help` lines such as `connect  -- connect to server` no longer give every command
  the option `--`: the description after a lone `--` is ignored, so `supports("show", ["--status"])` is
  True there (#1).
- On the CLI-only build, a rejected command (`Cannot parse command line.`) now raises
  `GPCommandUnavailable` (with an empty `supported` list) instead of returning as a success (#2).
- `GlobalProtect.connect()` no longer takes `ssl_only`: it passed `--ssl-only`, which `connect` does not
  have. SSL-only is a separate setting (`set-config --ssl-only`, see #12) (#3).
- `GlobalProtect.supports(command, options)` checks options on the CLI-only build too: its `help` lists none,
  so any option was accepted (`supports("show", ["--bogus"])` was True). Options now come from the known-options
  table (#6).
- On the CLI-only build, which exits with code 0 on errors too, failures are read from the text: an
  `Error: …` line raises `GPCommandFailed` (e.g. `connect` to a host that is not a GlobalProtect portal),
  `Wrong usage, …`, `Usage: …` and `Unknown debug level. …` raise `GPUsageError`, and empty output from a
  `show` option raises `GPCommandFailed`. The output of `help` and `show --error` is data and not checked (#7).
- `GlobalProtect.connect()` no longer returns as a success when the client stops right after a yes/no question,
  e.g. after `n` to the untrusted-certificate question (exit code 0, nothing printed after it): it raises
  `GPChallengeCancelled`. The client's output decides, not the answer text (#9).
- `disconnect` with nothing connected (`Configuration was not downloaded, cannot be disconnected.`, exit
  code 0) no longer counts as a success: it raises `GPNotConnected`, which callers that only want the tunnel
  down can catch (#17).
- `GlobalProtect.connect()` no longer fails a login where the gateway asks for username and password again
  after the portal (`<gateway> - Authentication Failed. Enter login credentials`), as a real portal does
  before its OTP: a credential asked again is a rejection (`GPAuthError`) only when the same host asks. The
  host is read from the client's `<host> - … Enter login credentials` line (`parser.find_login_host()`) (#19).
