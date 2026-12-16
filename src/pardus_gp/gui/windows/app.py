# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app (#51): one instance, one window, actions and keys, status and notifications.

Library calls that block run in worker threads; their results come back to the main loop with
`GLib.idle_add`. Questions from those threads open dialogs through `GtkDialogHost`.
"""

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402 - after require_version

from pardus_gp import __version__  # noqa: E402
from pardus_gp.appearance import (  # noqa: E402
    ColorSchemeMonitor,
    desktop_color_scheme,
    resolve_theme,
)
from pardus_gp.client import GlobalProtect  # noqa: E402
from pardus_gp.errors import GPBusy  # noqa: E402
from pardus_gp.gui.model import MainModel, Outcome, shortcut_rows  # noqa: E402
from pardus_gp.gui.utils import (  # noqa: E402
    ACCELS,
    APP_ICON,
    APP_ID,
    NOTIFICATION_ID,
    WATCHER_STOP_TIMEOUT,
)
from pardus_gp.gui.windows.dialogs import GtkDialogHost  # noqa: E402
from pardus_gp.gui.windows.main import MainWindow  # noqa: E402
from pardus_gp.i18n import _  # noqa: E402
from pardus_gp.keyring import PasswordKeyring  # noqa: E402
from pardus_gp.models import Status  # noqa: E402
from pardus_gp.settings import Settings, load_settings  # noqa: E402
from pardus_gp.utils import APP_NAME, LOGGER_NAME, THEME_DARK  # noqa: E402
from pardus_gp.watcher import StatusWatcher  # noqa: E402

logger = logging.getLogger(f"{LOGGER_NAME}.gui")


class GuiApp:
    """Pardus GP Client on the desktop."""

    def __init__(
        self,
        *,
        client: GlobalProtect | None = None,
        keyring: PasswordKeyring | None = None,
        settings: Settings | None = None,
        theme: str | None = None,
    ) -> None:
        """Use `client`, `keyring` and `settings` (new or loaded ones by default).

        `theme` is ``--theme``: for this run, over the settings.
        """
        client = GlobalProtect() if client is None else client
        settings = load_settings() if settings is None else settings
        self.model = MainModel(client, PasswordKeyring() if keyring is None else keyring, settings)
        self.theme_choice = theme or settings.theme  # system, light or dark
        self.desktop_scheme: str | None = None
        self.window: MainWindow | None = None
        self.asking = False  # the Quit question is open
        self.quitting = False  # the person said Yes: let the window close
        self.host = GtkDialogHost(lambda: None if self.window is None else self.window.window)
        self.app = Adw.Application(application_id=APP_ID)
        self.app.connect("startup", self._startup)
        self.app.connect("activate", self._activate)
        self.app.connect("shutdown", self._shutdown)
        self.watcher = StatusWatcher(
            client, self._post_change, on_error=self._post_error, on_busy=self._post_busy
        )
        self.monitor = ColorSchemeMonitor(self._post_scheme)

    # These run in the watcher's and the monitor's threads: hand over to the main loop.

    def _post_change(self, old: Status | None, new: Status) -> None:
        GLib.idle_add(self._status_changed, old, new)

    def _post_error(self, error: Exception) -> None:
        GLib.idle_add(self._status_failed, error)

    def _post_busy(self, _error: GPBusy) -> None:
        GLib.idle_add(self._status_busy)

    def _post_scheme(self, scheme: str | None) -> None:
        GLib.idle_add(self._scheme, scheme)

    def run(self) -> int:
        """Run until the window closes; a second start only raises the first one's window."""
        return self.app.run(None)

    # ------------------------------------------------------------ life cycle

    def _startup(self, _app: Adw.Application) -> None:
        """Register actions and keys, and set the theme (only in the first instance)."""
        actions = {
            "about": self.show_about,
            "quit": self.request_quit,
            "shortcuts": self.show_shortcuts,
            "connect": self.connect,
        }
        for name, handler in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _param, run=handler: run())
            self.app.add_action(action)
        for action_name, keys in ACCELS.items():
            self.app.set_accels_for_action(action_name, list(keys))
        self.desktop_scheme = desktop_color_scheme()
        self._apply_theme()

    def _activate(self, _app: Adw.Application) -> None:
        """Show the window; build it the first time and start watching the status."""
        if self.window is not None:
            self.window.window.present()
            return
        self.host.is_running = True
        self.window = MainWindow(
            self.app,
            self.model,
            on_connect=self.connect,
            on_about=self.show_about,
            on_close=self._close_allowed,
        )
        self.model.load_portals()
        self.window.fill_portals()
        self.window.refresh()
        self.window.window.present()
        self.window.focus_portal()
        self.monitor.start()
        self.watcher.start()
        logger.info("gui started")

    def _shutdown(self, _app: Adw.Application) -> None:
        """Stop the threads; waiting workers give up."""
        self.host.is_running = False
        self.watcher.stop(WATCHER_STOP_TIMEOUT)
        self.monitor.stop()

    # ------------------------------------------------------------ appearance

    def _apply_theme(self) -> None:
        """Force light or dark: ``system`` is our own reading of the desktop (XFCE too, #46)."""
        dark = resolve_theme(self.theme_choice, self.desktop_scheme) == THEME_DARK
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT
        )

    def _scheme(self, scheme: str | None) -> bool:
        """Follow the desktop's dark/light switch."""
        self.desktop_scheme = scheme
        self._apply_theme()
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------ status

    def _status_changed(self, old: Status | None, new: Status) -> bool:
        note = self.model.on_change(old, new)
        self._refresh()
        if note is not None:
            notification = Gio.Notification.new(APP_NAME)
            notification.set_body(note)
            notification.set_icon(Gio.ThemedIcon.new(APP_ICON))
            self.app.send_notification(NOTIFICATION_ID, notification)
        return GLib.SOURCE_REMOVE

    def _status_failed(self, error: Exception) -> bool:
        self.model.on_error(error)
        self._refresh()
        return GLib.SOURCE_REMOVE

    def _status_busy(self) -> bool:
        self.model.on_busy()
        self._refresh()
        return GLib.SOURCE_REMOVE

    def _refresh(self) -> None:
        if self.window is not None:
            self.window.refresh()

    # ------------------------------------------------------------ actions

    def connect(self) -> None:
        """Connect to the portal in the form, in a worker thread (F2, Enter, the button)."""
        window = self.window
        if window is None or not self.model.can_connect:
            return
        problem = self.model.check_portal(window.portal_text)
        if problem is not None:
            window.toast(problem)
            window.focus_portal()
            return
        self.model.start_action(_("Connecting…"))
        self._refresh()
        threading.Thread(
            target=self._connect_worker,
            args=(window.portal_text, window.username_text, window.remember_password),
            name="pardus-gp-connect",
            daemon=True,
        ).start()

    def _connect_worker(self, portal: str, username: str, remember: bool) -> None:
        outcome = self.model.connect(self.host, portal, username, remember)
        if outcome.error:
            logger.warning("connect failed")
        GLib.idle_add(self._action_done, outcome)

    def _action_done(self, outcome: Outcome) -> bool:
        self.model.end_action()
        self._refresh()
        if self.window is not None:
            self.window.toast(outcome.message)
        self.watcher.poll_now()
        return GLib.SOURCE_REMOVE

    def show_about(self) -> None:
        """Show the About dialog (F1, the menu, or a click on the copyright line)."""
        _name, description, copyright_line, _license = self.model.about()
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ICON,
            version=__version__,
            comments=description,
            copyright=copyright_line,
            license_type=Gtk.License.GPL_3_0,
        )
        about.present(None if self.window is None else self.window.window)

    def show_shortcuts(self) -> None:
        """Show the keyboard shortcuts (Ctrl+?)."""
        group = Gtk.ShortcutsGroup(title=_("Keyboard Shortcuts"))
        for accelerator, title in shortcut_rows():
            group.add_shortcut(Gtk.ShortcutsShortcut(accelerator=accelerator, title=title))
        section = Gtk.ShortcutsSection(section_name="main")
        section.add_group(group)
        shortcuts = Gtk.ShortcutsWindow(
            modal=True,
            transient_for=None if self.window is None else self.window.window,
        )
        shortcuts.add_section(section)
        shortcuts.present()

    # ------------------------------------------------------------ quit

    def _close_allowed(self) -> bool:
        """Let the window close only after Yes; otherwise ask (title-bar close, #43)."""
        if self.quitting:
            return True
        self.request_quit()
        return False

    def request_quit(self) -> None:
        """Ask, then quit; the VPN connection is left as it is (Ctrl+Q, the menu, closing)."""
        if self.asking:
            return
        self.asking = True

        def answered(yes: object) -> None:
            self.asking = False
            if yes is True:
                self.quitting = True
                self.app.quit()

        self.host.push_screen(self.model.quit_question(), answered)
