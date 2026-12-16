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
    theme: str | None = None,
    language: str | None = None,
) -> bool:
    """Run the terminal app until the person quits; return True if they asked for a restart.

    `theme` and `language` are ``--theme`` and ``--lang`` (this run only). A restart is needed
    for a new language: labels are translated when the app's modules load (#39).

    Raises:
        ImportError: Textual is not installed.

    """
    from pardus_gp.tui.app import PardusGPApp

    app = PardusGPApp(
        client=client, keyring=keyring, settings=settings, theme=theme, language=language
    )
    app.run()
    return app.restart
