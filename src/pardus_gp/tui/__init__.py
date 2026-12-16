# SPDX-License-Identifier: GPL-3.0-or-later
"""The full-screen terminal app (``pardus-gp --tui``), built with Textual (todo.md §1, §14, #37).

The core package never imports this sub-package, and this module imports Textual only when the
app runs, so ``import pardus_gp`` works without Textual. Install it with ``python3-textual`` on
Pardus/Debian, or ``pip install "pardus-gp[tui]"``.
"""

from pardus_gp.client import GlobalProtect
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.settings import Settings


def run_tui(
    *,
    client: GlobalProtect | None = None,
    keyring: PasswordKeyring | None = None,
    settings: Settings | None = None,
) -> None:
    """Run the terminal app until the person quits.

    Raises:
        ImportError: Textual is not installed.

    """
    from pardus_gp.tui.app import PardusGPApp

    PardusGPApp(client=client, keyring=keyring, settings=settings).run()
