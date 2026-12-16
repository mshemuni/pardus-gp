# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and the `Fixer` / `Checker` helpers of the terminal app (todo.md §5)."""

import re
from collections.abc import Mapping
from typing import Final

from pardus_gp import utils
from pardus_gp.models import ConnectionState

# Textual theme for each theme `appearance.resolve_theme` gives (#39).
TEXTUAL_THEMES: Final[Mapping[str, str]] = {
    utils.THEME_LIGHT: "textual-light",
    utils.THEME_DARK: "textual-dark",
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
# Main screen (#50): width of the labels left of the fields (the longest label, "Kullanıcı
# adı", plus a space), and the widest a field grows on a wide terminal.
FIELD_LABEL_WIDTH: Final = 15
FIELD_MAX_WIDTH: Final = 64
# Seconds between updates of the connection panel's "connected since" time (#48).
PANEL_TICK_SECONDS: Final = 1.0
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
