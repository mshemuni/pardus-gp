# Pardus GP Client

A Python library, command-line tool, terminal UI and desktop (GTK) app for the
**GlobalProtect** Linux CLI (`globalprotect`), made for Pardus.

> **Status: pre-alpha.** Only the project scaffold exists so far. See [`todo.md`](todo.md) for the
> full design, open questions and the dated log of decisions.

Pardus GP Client is a client for Palo Alto Networks GlobalProtect. It is not affiliated with or
endorsed by Palo Alto Networks.

## Why

The official GlobalProtect UI on Linux is currently broken. Pardus GP Client wraps the official
**CLI-only** GlobalProtect client so Pardus users have a working way to connect.

## Parts

| Part | How to start | Notes |
|------|--------------|-------|
| Python library | `import pardus_gp` | typed, synchronous API; no third-party dependencies |
| CLI | `pardus-gp <command>` | `-m` for machine-readable (JSON) output |
| TUI | `pardus-gp --tui` | full-screen terminal app (Textual), mouse and keyboard |
| GUI | `pardus-gp --gui` | GTK desktop app |

Languages: English and Turkish (follows the system locale; can be changed in settings or with `--lang`).

## Requirements

- Pardus based on Debian 13, or another Linux with Python **3.13+**
- GlobalProtect **CLI-only** client **6.2.8** or newer (`./gp_install.sh --cli-only`)

## Install

Not released yet. Planned:

```bash
pip install pardus-gp            # library + CLI
pip install "pardus-gp[tui]"     # + terminal UI (Textual)
pip install "pardus-gp[gui]"     # + GTK desktop app (PyGObject)
```

and a `.deb` package for Pardus.

## Command line

```bash
pardus-gp status                         # Status: Disconnected
pardus-gp connect vpn.example.com -u ali # asks for the password and MFA code
pardus-gp connect                        # the last-used portal
pardus-gp connect -u ali --remember      # save the password in the system keyring
pardus-gp forget                         # remove it again
pardus-gp disconnect
pardus-gp portals                        # portals GlobalProtect remembers
pardus-gp details                        # gateway, addresses, uptime (also: statistics)
pardus-gp gateways                       # manual gateways; prefer-gateway NAME picks one
pardus-gp collect-log                    # support archive for the help desk
pardus-gp -m status                      # JSON: {"schema": 1, "type": "status", ...}
pardus-gp config set language tr         # settings: ~/.config/pardus-gp/settings.ini
pardus-gp config list
```

Passwords are asked with a hidden prompt (or read with `--password-stdin`), never taken from the
command line. `pardus-gp --help` lists every command; `--lang tr` shows Turkish. The log goes to
the systemd journal: `journalctl --user -t pardus-gp -f` (`--log-level debug` for more). Exit codes: 0 ok,
1 error, 2 wrong usage, 130 interrupted.

## Development

```bash
python -m venv .venv
.venv/bin/pip install -c constraints-dev.txt -e ".[dev]"
# GTK 4 type stubs for mypy (the GUI); tox -e type does this itself:
PYGOBJECT_STUB_CONFIG=Gtk4,Gdk4,Soup3 .venv/bin/pip install --no-deps \
    --no-binary pygobject-stubs pygobject-stubs==2.20.0
.venv/bin/tox            # tests (3.13, 3.14), lint, type check, translation check
```

Tests need Python 3.13 and 3.14 on `PATH` (for example via pyenv) and GNU gettext
from the Debian `gettext` package (`xgettext`, `msgfmt`, `msgmerge`). Install it before
running the tests or `tox -e i18n`:

```bash
sudo apt install gettext
```

To run the desktop app (`pardus-gp --gui`) from the venv, build PyGObject into it. It needs
GTK 4 and libadwaita, and their development headers (Pardus 23 and 25, Debian 12 and 13):

```bash
sudo apt install libgirepository1.0-dev libcairo2-dev pkg-config gir1.2-gtk-4.0 gir1.2-adw-1
.venv/bin/pip install -c constraints-dev.txt -e ".[gui]"
```

Translation workflow:

```bash
python tools/i18n.py update   # regenerate po/pardus-gp.pot and merge into po/*.po
python tools/i18n.py check    # fail on outdated template, untranslated or fuzzy entries
python tools/i18n.py build    # compile po/*.po into src/pardus_gp/locale/
```

## License

GPL-3.0-or-later. See [`LICENSE`](LICENSE).
