# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and the `Fixer` / `Checker` helpers of the desktop app (todo.md §5, #51)."""

from collections.abc import Mapping
from typing import Final

from pardus_gp import utils
from pardus_gp.models import ConnectionState

# Application id: the D-Bus name that keeps one instance, and the name notifications go out under.
APP_ID: Final = "tr.org.pardus.PardusGP"
# The app's icon: a placeholder from the icon theme until an own icon replaces it (todo.md §14).
APP_ICON: Final = "network-vpn-symbolic"
# Size the main window opens with.
WINDOW_WIDTH: Final = 460
WINDOW_HEIGHT: Final = 560
# Smallest size of the window while the Advanced page is shown (list and item side by side).
ADVANCED_WIDTH: Final = 860
ADVANCED_HEIGHT: Final = 600
# Widest the main page's content grows on a wide window.
CONTENT_MAX_WIDTH: Final = 520
# Seconds between updates of the panel's "connected since" time.
PANEL_TICK_SECONDS: Final = 1
# Id under which the state-change notification is sent: a new one replaces the last.
NOTIFICATION_ID: Final = "connection"
# libadwaita style class of the status line for each state ("busy": another command holds it).
BUSY_STYLE: Final = "busy"
STATE_STYLES: Final[Mapping[str, str]] = {
    ConnectionState.CONNECTED.value: "success",
    ConnectionState.CONNECTING.value: "warning",
    ConnectionState.DISCONNECTING.value: "warning",
    BUSY_STYLE: "warning",
    ConnectionState.ERROR.value: "error",
    ConnectionState.UNKNOWN.value: "error",
}
# States in which GlobalProtect is busy: the main page is covered and cannot be used.
BUSY_STATES: Final = frozenset({ConnectionState.CONNECTING, ConnectionState.DISCONNECTING})
# Seconds the app waits for the status watcher to stop when it quits.
WATCHER_STOP_TIMEOUT: Final = 3.0
# Keyboard shortcuts (todo.md §14): the TUI's keys plus GNOME's. Every action is the app's
# (one window).
ACCELS: Final[Mapping[str, tuple[str, ...]]] = {
    "app.connect": ("F2",),
    "app.disconnect": ("F3",),
    "app.advanced": ("F4",),
    "app.refresh": ("F5",),
    "app.back": ("Escape",),
    "app.settings": ("F6", "<Control>comma"),
    "app.about": ("F1",),
    "app.shortcuts": ("<Control>question",),
    "app.quit": ("<Control>q",),
}


class Fixer(utils.Fixer):
    """Value fixes of the desktop app (none of its own yet)."""


class Checker(utils.Checker):
    """Value checks of the desktop app (none of its own yet)."""
