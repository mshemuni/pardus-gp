# Pardus GP Client

A Python library, command-line tool, terminal UI and desktop (GTK 3 tray) app for the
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
| GUI | `pardus-gp --gui` | GTK 3 system tray app |

Languages: English and Turkish (follows the system locale; can be changed in settings or with `--lang`).

## Requirements

- Pardus based on Debian 13, or another Linux with Python **3.13+**
- GlobalProtect **CLI-only** client **6.2.8** or newer (`./gp_install.sh --cli-only`)

## Install

Not released yet. Planned:

```bash
pip install pardus-gp            # library + CLI
pip install "pardus-gp[tui]"     # + terminal UI (Textual)
pip install "pardus-gp[gui]"     # + GTK 3 tray app (PyGObject)
```

and a `.deb` package for Pardus.

## Development

```bash
python -m venv .venv
.venv/bin/pip install -c constraints-dev.txt -e ".[dev]"
.venv/bin/tox            # tests (3.13, 3.14), lint, type check, translation check
```

Tests need Python 3.13 and 3.14 on `PATH` (for example via pyenv) and GNU gettext
from the Debian `gettext` package (`xgettext`, `msgfmt`, `msgmerge`). Install it before
running the tests or `tox -e i18n`:

```bash
sudo apt install gettext
```

Translation workflow:

```bash
python tools/i18n.py update   # regenerate po/pardus-gp.pot and merge into po/*.po
python tools/i18n.py check    # fail on outdated template, untranslated or fuzzy entries
python tools/i18n.py build    # compile po/*.po into src/pardus_gp/locale/
```

## License

GPL-3.0-or-later. See [`LICENSE`](LICENSE).
