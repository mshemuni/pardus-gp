# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app (``pardus-gp --gui``), GTK 4 + libadwaita (todo.md §1, §14, #51).

The core package never imports this sub-package, and GTK is imported only when the app runs, so
``import pardus_gp`` works without it. On Pardus/Debian it needs ``python3-gi``,
``gir1.2-gtk-4.0`` and ``gir1.2-adw-1``. The windows live in `pardus_gp.gui.windows`; what they
show and do is decided in `pardus_gp.gui.model`, which needs no GTK.
"""

from typing import NamedTuple

from pardus_gp.client import GlobalProtect
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.settings import Settings


class GuiExit(NamedTuple):
    """How the desktop app ended: its exit `status`, and whether a `restart` was asked for."""

    status: int
    restart: bool = False


def run_gui(
    *,
    client: GlobalProtect | None = None,
    keyring: PasswordKeyring | None = None,
    settings: Settings | None = None,
    theme: str | None = None,
    language: str | None = None,
) -> GuiExit:
    """Run the desktop app until the person quits; return how it ended.

    A second start only brings the running window to the front. `theme` and `language` are
    ``--theme`` and ``--lang`` (this run only). A restart is asked for after a new language
    (Settings, #54): the caller starts the same command again.

    Raises:
        ImportError: PyGObject is not installed.
        ValueError: GTK 4 or libadwaita is not installed (``gi.require_version`` refuses).

    """
    from pardus_gp.gui.windows.app import GuiApp

    app = GuiApp(client=client, keyring=keyring, settings=settings, theme=theme, language=language)
    status = app.run()
    return GuiExit(status, app.restart)
