# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app (#51): one instance, one window, actions and keys, status and notifications.

Library calls that block run in worker threads; their results come back to the main loop with
`GLib.idle_add`. Questions from those threads open dialogs through `GtkDialogHost`.
"""

import logging
import threading
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402 - after require_version

from pardus_gp import __version__  # noqa: E402
from pardus_gp.appearance import ColorSchemeMonitor, desktop_color_scheme  # noqa: E402
from pardus_gp.client import GlobalProtect  # noqa: E402
from pardus_gp.errors import GPBusy, GPOtherUser  # noqa: E402
from pardus_gp.gui.advanced import ActionRequest, AdvancedModel, ViewRead  # noqa: E402
from pardus_gp.gui.model import (  # noqa: E402
    Confirm,
    DetailsRead,
    MainModel,
    Outcome,
    shortcut_rows,
)
from pardus_gp.gui.settings import Saved, SettingsModel  # noqa: E402
from pardus_gp.gui.utils import (  # noqa: E402
    ACCELS,
    APP_ICON,
    APP_ID,
    NOTIFICATION_ID,
    PANEL_TICK_SECONDS,
    WATCHER_STOP_TIMEOUT,
)
from pardus_gp.gui.windows import compat  # noqa: E402
from pardus_gp.gui.windows.advanced import AdvancedPage  # noqa: E402
from pardus_gp.gui.windows.dialogs import GtkDialogHost  # noqa: E402
from pardus_gp.gui.windows.main import (  # noqa: E402
    ADVANCED_PAGE,
    MAIN_PAGE,
    SETTINGS_PAGE,
    MainWindow,
)
from pardus_gp.gui.windows.settings import SettingsPage  # noqa: E402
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
        language: str | None = None,
    ) -> None:
        """Use `client`, `keyring` and `settings` (new or loaded ones by default).

        `theme` and `language` are ``--theme`` and ``--lang``: for this run, over the settings
        (the language is already set; Settings only needs to know that it is held).
        """
        client = GlobalProtect() if client is None else client
        settings = load_settings() if settings is None else settings
        keyring = PasswordKeyring() if keyring is None else keyring
        self.model = MainModel(client, keyring, settings)
        self.advanced_model = AdvancedModel(client, keyring)
        self.advanced: AdvancedPage | None = None
        self.settings_model = SettingsModel(self.model, theme=theme, language_override=language)
        self.settings_page: SettingsPage | None = None
        self.restart = False  # quit to start again (a new language, #54)
        self.desktop_scheme: str | None = None
        self.window: MainWindow | None = None
        self.actions: dict[str, Gio.SimpleAction] = {}
        self.asking = False  # a Disconnect or Quit question is open
        self.quitting = False  # the person said Yes: let the window close
        self.host = GtkDialogHost(lambda: None if self.window is None else self.window.window)
        self.app = Adw.Application(application_id=APP_ID)
        self.app.connect("startup", self._startup)
        self.app.connect("activate", self._activate)
        self.app.connect("shutdown", self._shutdown)
        self.watcher = StatusWatcher(
            client,
            self._post_change,
            on_error=self._post_error,
            on_busy=self._post_busy,
            on_other_user=self._post_other_user,
        )
        self.monitor = ColorSchemeMonitor(self._post_scheme)

    # These run in the watcher's and the monitor's threads: hand over to the main loop.

    def _post_change(self, old: Status | None, new: Status) -> None:
        GLib.idle_add(self._status_changed, old, new)

    def _post_error(self, error: Exception) -> None:
        GLib.idle_add(self._status_failed, error)

    def _post_busy(self, _error: GPBusy) -> None:
        GLib.idle_add(self._status_busy)

    def _post_other_user(self, error: GPOtherUser) -> None:
        GLib.idle_add(self._status_other_user, error.user)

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
            "disconnect": self.request_disconnect,
            "refresh": self.refresh,
            "advanced": self.toggle_advanced,
            "back": self.go_back,
            "settings": self.toggle_settings,
        }
        for name, handler in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _param, run=handler: run())
            self.app.add_action(action)
            self.actions[name] = action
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
        self.advanced = AdvancedPage(
            self.advanced_model,
            parent=lambda: None if self.window is None else self.window.window,
            on_read=self.read_view,
            on_action=self.request_action,
            on_problem=self._toast,
        )
        self.settings_page = SettingsPage(
            self.settings_model, on_theme=self._apply_theme, on_saved=self._setting_saved
        )
        self.window = MainWindow(
            self.app,
            self.model,
            self.advanced.widget,
            self.settings_page.widget,
            on_connect=self.connect,
            on_action=self.press_action,
            on_about=self.show_about,
            on_close=self._close_allowed,
        )
        self.model.load_portals()
        self.window.fill_portals()
        self.window.refresh()
        self.window.window.present()
        self.window.focus_portal()
        GLib.timeout_add_seconds(PANEL_TICK_SECONDS, self._tick)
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
        dark = self.settings_model.theme_shown(self.desktop_scheme) == THEME_DARK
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
        was_shown = self.model.panel_shown
        came_up = self.model.sync_panel()
        self._refresh()
        if self.window is not None:
            if came_up:
                self.refresh_details()
                self.window.focus_action()
            elif was_shown and not self.model.panel_shown:
                self.window.focus_portal()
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

    def _status_other_user(self, user: str) -> bool:
        self.model.on_other_user(user)
        self._refresh()
        return GLib.SOURCE_REMOVE

    def _refresh(self) -> None:
        """Show the model in the window; keys work only when their action can run."""
        if self.window is not None:
            self.window.refresh()
        page = MAIN_PAGE if self.window is None else self.window.page
        free = not self.model.working
        on_main = page == MAIN_PAGE
        refreshable = {MAIN_PAGE: self.model.panel_shown, ADVANCED_PAGE: True}
        enabled = {
            # as in the TUI, F2 / F3 work only on the main page
            "connect": self.model.can_connect and on_main,
            "disconnect": self.model.can_disconnect and on_main,
            "refresh": free
            and refreshable.get(page, False)
            and (page != ADVANCED_PAGE or self.advanced_model.can_refresh),
            "advanced": free,
            "settings": free,
            "back": not on_main and free,
        }
        for name, on in enabled.items():
            if name in self.actions:
                self.actions[name].set_enabled(on)

    def _tick(self) -> bool:
        """Count the panel's connected-since time on, every second."""
        if self.window is not None and self.model.panel_shown:
            self.window.show_panel_values()
        return GLib.SOURCE_CONTINUE

    def _toast(self, message: str) -> None:
        if self.window is not None:
            self.window.toast(message)

    def refresh(self) -> None:
        """Read again what is shown (F5): the Advanced item, else the connection details."""
        if self.window is not None and self.window.advanced_shown:
            self.read_view(self.advanced_model.current)
        else:
            self.refresh_details()

    # ------------------------------------------------------------ Settings

    def toggle_settings(self) -> None:
        """Open the Settings page (F6, Ctrl+comma, the menu), or go back from it (F6 again)."""
        if self.window is None or self.settings_page is None or self.model.working:
            return
        if self.window.settings_shown:
            self.go_back()
            return
        self.window.show_page(SETTINGS_PAGE)
        self._refresh()
        self.settings_page.open()

    def _setting_saved(self, saved: Saved) -> None:
        """Say why a setting was not saved; offer a restart after a new language."""
        if saved.problem is not None:
            self.show_error(saved.problem)
        elif saved.note is not None:
            self._toast(saved.note)
        elif saved.restart:
            self._ask(self.settings_model.restart_question(), self._restart)

    def _restart(self) -> None:
        """Quit so that `run_gui`'s caller starts the app again."""
        if self.model.working:  # an action started while the question was open
            return
        logger.info("gui restarting")
        self.restart = True
        self._quit()

    # ------------------------------------------------------------ Advanced page

    def toggle_advanced(self) -> None:
        """Open the Advanced page (F4, the menu), or go back from it (F4 again)."""
        if self.window is None or self.advanced is None or self.model.working:
            return
        if self.window.advanced_shown:
            self.go_back()
            return
        self.window.show_page(ADVANCED_PAGE)
        self._refresh()
        self.advanced.open()

    def go_back(self) -> None:
        """Go back to the main page (←, Escape)."""
        if self.window is None or self.window.main_shown:
            return
        self.window.show_page(MAIN_PAGE)
        self._refresh()
        if self.model.panel_shown:
            self.window.focus_action()
        else:
            self.window.focus_portal()

    def read_view(self, item_id: str) -> None:
        """Read the Advanced item `item_id` in a worker (when first shown, Refresh, F5)."""
        if self.advanced is None:
            return
        self.advanced.loading(item_id)
        threading.Thread(
            target=self._view_worker, args=(item_id,), name="pardus-gp-view", daemon=True
        ).start()

    def _view_worker(self, item_id: str) -> None:
        read = self.advanced_model.read(item_id)
        if read.error:
            logger.warning("advanced view %s not read", item_id)
        GLib.idle_add(self._view_done, item_id, read)

    def _view_done(self, item_id: str, read: ViewRead) -> bool:
        if self.advanced is not None:
            self.advanced.show(item_id, read)
        return GLib.SOURCE_REMOVE

    def request_action(self, request: ActionRequest) -> None:
        """Ask, then run an Advanced action in a worker under the busy spinner."""
        if self.model.working:
            return

        def run() -> None:
            if self.model.working:  # something started while the question was open
                return
            self.model.start_action(request.busy)
            self._refresh()
            threading.Thread(
                target=self._action_worker, args=(request,), name="pardus-gp-action", daemon=True
            ).start()

        self._ask(request.question, run)

    def _action_worker(self, request: ActionRequest) -> None:
        outcome = self.advanced_model.run(request, self.host)
        if outcome.error:
            logger.warning("advanced action %s failed", request.item)
        GLib.idle_add(self._action_done, outcome)
        if request.reload:
            GLib.idle_add(self._reload_after, request.item)

    def _reload_after(self, item_id: str) -> bool:
        self.read_view(item_id)
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------ details

    def refresh_details(self) -> None:
        """Read the connection details again, in a worker (F5; when the panel comes up)."""
        if self.window is None or not self.model.panel_shown:
            return
        self.model.start_details(self.window.portal_text)
        self.window.show_panel_values()
        threading.Thread(target=self._details_worker, name="pardus-gp-details", daemon=True).start()

    def _details_worker(self) -> None:
        read = self.model.read_details()
        if read.error is not None:
            logger.warning("details failed: %s", read.error.code)
        GLib.idle_add(self._details_done, read)

    def _details_done(self, read: DetailsRead) -> bool:
        if self.window is not None:
            self.model.finish_details(read, self.window.portal_text)
            self.window.show_panel_values()
        return GLib.SOURCE_REMOVE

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

    def press_action(self) -> None:
        """Press the one button: Disconnect while connected, else Connect (#49)."""
        if self.model.connected:
            self.request_disconnect()
        else:
            self.connect()

    def request_disconnect(self) -> None:
        """Ask, then disconnect in a worker (F3, the button while connected)."""
        if self.model.can_disconnect:
            self._ask(self.model.disconnect_question(), self._disconnect)

    def _disconnect(self) -> None:
        if not self.model.can_disconnect:  # changed while the question was open
            return
        self.model.start_action(_("Disconnecting…"))
        self._refresh()
        threading.Thread(
            target=self._disconnect_worker, name="pardus-gp-disconnect", daemon=True
        ).start()

    def _disconnect_worker(self) -> None:
        outcome = self.model.disconnect(self.host)
        if outcome.error:
            logger.warning("disconnect failed")
        GLib.idle_add(self._action_done, outcome)

    def _connect_worker(self, portal: str, username: str, remember: bool) -> None:
        outcome = self.model.connect(self.host, portal, username, remember)
        if outcome.error:
            logger.warning("connect failed")
        GLib.idle_add(self._action_done, outcome)

    def _action_done(self, outcome: Outcome) -> bool:
        self.model.end_action()
        self._refresh()
        if self.window is not None:
            if outcome.error and not outcome.cancelled:
                self.show_error(outcome.message)
            else:
                self.window.toast(outcome.message)
        self.watcher.poll_now()
        return GLib.SOURCE_REMOVE

    def show_error(self, message: str) -> None:
        """Show why an action failed in full (a toast would cut a long message)."""
        compat.alert(
            None if self.window is None else self.window.window,
            _("Error"),
            message,
            [("ok", _("OK"))],
            default="ok",
            close="ok",
            on_response=lambda _response: None,
        )

    def show_about(self) -> None:
        """Show the About dialog (F1, the menu, or a click on the copyright line)."""
        _name, description, copyright_line, _license = self.model.about()
        compat.about(
            None if self.window is None else self.window.window,
            name=APP_NAME,
            icon=APP_ICON,
            version=__version__,
            comments=description,
            copyright_line=copyright_line,
        )

    def show_shortcuts(self) -> None:
        """Show the keyboard shortcuts (Ctrl+?)."""
        compat.shortcuts_window(
            None if self.window is None else self.window.window,
            _("Keyboard Shortcuts"),
            shortcut_rows(),
        ).present()

    # ------------------------------------------------------------ quit

    def _close_allowed(self) -> bool:
        """Let the window close only after Yes; otherwise ask (title-bar close, #43)."""
        if self.quitting:
            return True
        self.request_quit()
        return False

    def request_quit(self) -> None:
        """Ask, then quit; the VPN connection is left as it is (Ctrl+Q, the menu, closing)."""
        self._ask(self.model.quit_question(), self._quit)

    def _quit(self) -> None:
        self.quitting = True
        self.app.quit()

    def _ask(self, question: Confirm, on_yes: Callable[[], None]) -> None:
        """Ask a yes/no question (one at a time) and call `on_yes` on Yes."""
        if self.asking:
            return
        self.asking = True

        def answered(yes: object) -> None:
            self.asking = False
            if yes is True:
                on_yes()

        self.host.push_screen(question, answered)
