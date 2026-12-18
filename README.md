# Pardus GP Client

A Python library, command-line tool, terminal UI and desktop (GTK) app for the
**GlobalProtect** Linux CLI (`globalprotect`), made for Pardus.

> **Status: pre-alpha.** The library, CLI, TUI and GUI work; the latest release is 0.1.2.
> See [`todo.md`](https://github.com/mshemuni/pardus-gp/blob/main/todo.md) for the full design, open questions and the dated log of decisions.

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
- NetworkManager (`nmcli`), as on Pardus: after connecting, pardus-gp gives the tunnel the
  gateway's DNS servers and suffixes through it, because GlobalProtect's own step does not reach
  the resolver there. This works from a desktop session; over SSH NetworkManager refuses it.
- One user at a time: GlobalProtect runs for one user per computer, in that user's own login
  session. While it runs for someone else, pardus-gp says "GlobalProtect is in use by user …";
  once they log out, log out and back in. A user switched to with `su` or `sudo` cannot use it.

## Install

From [PyPI](https://pypi.org/project/pardus-gp/):

```bash
pip install pardus-gp            # library + CLI
pip install "pardus-gp[tui]"     # + terminal UI (Textual)
pip install "pardus-gp[gui]"     # + GTK desktop app (PyGObject)
```

The wheel carries the compiled translations. The GTK app and the keyring use PyGObject; on Pardus
install Debian's `python3-gi` instead of building it with pip.

On Pardus (Debian 13), the bundle installs Pardus GP Client together with the GlobalProtect
CLI-only client:

```bash
tar -xzf pardus-gp-bundle_<version>.tar.gz
pardus-gp-bundle_<version>/install.sh    # one `sudo apt install` of both packages
```

The `pardus-gp` package runs in its own virtual environment in `/usr/lib/pardus-gp`, built at install
time from the wheels it carries: nothing is downloaded from PyPI and the system Python is not
changed. It adds Pardus GP Client and Pardus GP Client (Terminal) to the applications menu.

## Command line

```bash
pardus-gp status                         # Status: Disconnected
pardus-gp connect vpn.example.com -u ali # asks for the password and MFA code
pardus-gp connect                        # the last-used portal
pardus-gp connect -u ali --remember      # save the password in the system keyring
pardus-gp forget                         # remove it again
pardus-gp disconnect
pardus-gp portals                        # portals GlobalProtect remembers
pardus-gp details                        # gateway, addresses, DNS settings, uptime (also: statistics)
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

Build the sdist and the wheel (`pip install build==1.6.1`). Building the wheel compiles `po/*.po`
itself (`setup.py`, needs `msgfmt`), so a wheel always has the translations:

```bash
python -m build              # dist/pardus_gp-<version>.tar.gz and -py3-none-any.whl
```

A `v<version>` tag runs `.github/workflows/release.yml`: the tox envs, the build and the upload
to PyPI, with trusted publishing (no token in the repository).

Build the Debian package (needs `msgfmt` and `dpkg-deb`; downloads the dependency wheels from PyPI
at build time only), and the bundle when GlobalProtect's CLI-only package is given:

```bash
.venv/bin/python tools/build_deb.py --globalprotect /path/to/GlobalProtect_deb-6.2.8.1-1057.deb
```

The results go to `dist/`. The maintainer comes from `DEBFULLNAME` / `DEBEMAIL`, else git's
`user.name` / `user.email`.

## License

GPL-3.0-or-later. See [`LICENSE`](https://github.com/mshemuni/pardus-gp/blob/main/LICENSE).
