# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and the `Fixer` / `Checker` helpers of the terminal app (todo.md §5)."""

import re
from collections.abc import Mapping
from typing import Final

from pardus_gp import utils
from pardus_gp.models import ConnectionState

# Textual theme for each `[ui] theme` value; "system" follows the desktop from #39 on.
TEXTUAL_THEMES: Final[Mapping[str, str]] = {
    "system": "textual-light",
    "light": "textual-light",
    "dark": "textual-dark",
}
# A yes/no question's own hint, dropped when the TUI shows Yes/No buttons instead.
YES_NO_HINT_PATTERN: Final = re.compile(
    r"\s*(\[\s*y\s*/\s*N\s*\]|\(\s*y\s*/\s*n\s*\))\s*\??\s*$", re.I
)
# Seconds the app waits for the status watcher to stop when it quits.
WATCHER_STOP_TIMEOUT: Final = 3.0
# Seconds a waiting worker sleeps between checks that the app still runs.
DIALOG_POLL_SECONDS: Final = 0.2
# Placeholder of the portal field.
PORTAL_PLACEHOLDER: Final = "vpn.example.com"
# A command refused because GlobalProtect is busy (e.g. our own status poll) is tried this many
# times, this many seconds apart, before the Advanced screen reports it (#38).
BUSY_RETRIES: Final = 4
BUSY_RETRY_SECONDS: Final = 0.5
# Rows of the known-portals list before it scrolls (#44).
PORTAL_LIST_ROWS: Final = 6
# States in which GlobalProtect is busy: the main screen is covered and cannot be used.
BUSY_STATES: Final = frozenset({ConnectionState.CONNECTING, ConnectionState.DISCONNECTING})
# CSS classes of the status line, one per connection state value.
STATE_CLASS_PREFIX: Final = "state-"
# Status line class (after the prefix) while another globalprotect command holds the client (#41).
BUSY_CLASS: Final = "busy"


class Fixer(utils.Fixer):
    """Value fixes of the terminal app (none of its own yet)."""


class Checker(utils.Checker):
    """Value checks of the terminal app (none of its own yet)."""
