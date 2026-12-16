# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app (``pardus-gp --gui``), GTK 4 + libadwaita (todo.md §1, §14, #51).

The core package never imports this sub-package, and GTK is imported only when the app runs, so
``import pardus_gp`` works without it. On Pardus/Debian it needs ``python3-gi``,
``gir1.2-gtk-4.0`` and ``gir1.2-adw-1``. The windows live in `pardus_gp.gui.windows`; what they
show and do is decided in `pardus_gp.gui.model`, which needs no GTK.
"""

from pardus_gp.client import GlobalProtect
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.settings import Settings


def run_gui(
    *,
    client: GlobalProtect | None = None,
    keyring: PasswordKeyring | None = None,
    settings: Settings | None = None,
    theme: str | None = None,
) -> int:
    """Run the desktop app until the person quits; return its exit status.

    A second start only brings the running window to the front. `theme` is ``--theme`` (this run
    only).

    Raises:
        ImportError: PyGObject is not installed.
        ValueError: GTK 4 or libadwaita is not installed (``gi.require_version`` refuses).

    """
    from pardus_gp.gui.windows.app import GuiApp

    return GuiApp(client=client, keyring=keyring, settings=settings, theme=theme).run()
