# SPDX-License-Identifier: GPL-3.0-or-later
"""The main screen of the terminal app: live status, connect and disconnect (#37).

Everything is clickable and works from the keyboard (Tab between fields, Enter to connect).
Blocking library calls run in thread workers; questions open dialogs (`pardus_gp.dialogs`).
"""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import ClassVar, TypeVar

from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Button, Checkbox, Input, Label, Static

from pardus_gp import __version__
from pardus_gp.appearance import ColorSchemeMonitor, desktop_color_scheme, resolve_theme
from pardus_gp.client import GlobalProtect
from pardus_gp.dialogs import (
    DialogTerminal,
    dialog_challenge_handler,
    dialog_confirm,
    wait_for_dialog,
)
from pardus_gp.errors import GPBusy, GPError, GPNotConnected, GPOtherUser, GPPortalChanged
from pardus_gp.frontend import connect_flow
from pardus_gp.i18n import _
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import ConnectionDetails, ConnectionState, KnownPortal, Status
from pardus_gp.output import about_lines, other_user_text, to_text
from pardus_gp.settings import Settings, load_settings
from pardus_gp.tui.advanced import AdvancedScreen
from pardus_gp.tui.screens import AboutScreen, BusyScreen, ConfirmScreen, QuestionScreen
from pardus_gp.tui.settings import SettingsScreen
from pardus_gp.tui.utils import (
    BUSY_CLASS,
    BUSY_STATES,
    FIELD_LABEL_WIDTH,
    FIELD_MAX_WIDTH,
    STATE_CLASS_PREFIX,
    TEXTUAL_THEMES,
    WATCHER_STOP_TIMEOUT,
)
from pardus_gp.tui.widgets import ConnectionPanel, PortalField, page_frame
from pardus_gp.utils import APP_NAME, GP_EVENT_LOG, LOGGER_NAME
from pardus_gp.watcher import StatusWatcher

logger = logging.getLogger(f"{LOGGER_NAME}.tui")

W = TypeVar("W", bound=Widget)


def _question(message: str, prompt: str, secret: bool) -> QuestionScreen:
    return QuestionScreen(message, prompt, secret=secret)


class StatusChanged(Message):
    """The watcher saw a new state (posted from its thread)."""

    def __init__(self, old: Status | None, new: Status) -> None:
        """Carry the previous and the new status."""
        super().__init__()
        self.old = old
        self.new = new


class StatusFailed(Message):
    """The watcher could not read the status (posted from its thread)."""

    def __init__(self, error: Exception) -> None:
        """Carry the error."""
        super().__init__()
        self.error = error


class DesktopSchemeChanged(Message):
    """The desktop switched between dark and light (posted from the monitor's thread, #39)."""

    def __init__(self, scheme: str | None) -> None:
        """Carry ``"dark"``, ``"light"`` or None (no preference)."""
        super().__init__()
        self.scheme = scheme


class StatusBusy(Message):
    """Another ``globalprotect`` command holds the client, so the status cannot be read (#41)."""


class StatusOtherUser(Message):
    """GlobalProtect runs for another user, so this one cannot use it (#62)."""

    def __init__(self, user: str) -> None:
        """Carry the name of the user GlobalProtect runs for."""
        super().__init__()
        self.user = user


class PardusGPApp(App[None]):
    """Pardus GP Client in the terminal."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f2", "connect", _("Connect")),
        Binding("f3", "disconnect", _("Disconnect")),
        Binding("f4", "advanced", _("Advanced")),
        Binding("f5", "refresh", _("Refresh")),
        Binding("f6", "settings", _("Settings")),
        Binding("f1", "about", _("About")),
        Binding("ctrl+q", "quit", _("Quit")),
    ]
    # No command palette: its theme switcher and ^p key would compete with Settings (#50).
    ENABLE_COMMAND_PALETTE = False
    # Fits 80x24 (#50): labels left of one-line fields, compact footer, no header icon.
    CSS = f"""
    HeaderIcon {{ display: none; }}
    #main {{ padding: 1 2; height: auto; }}
    #status {{ text-style: bold; margin-bottom: 1; }}
    #status.state-connected {{ color: $success; }}
    #status.state-connecting, #status.state-disconnecting, #status.state-busy {{ color: $warning; }}
    #status.state-error, #status.state-unknown {{ color: $error; }}
    #form {{ height: auto; }}
    #panel {{ display: none; }}
    #main .row {{ height: auto; margin-bottom: 1; }}
    #main .row > Label {{ width: {FIELD_LABEL_WIDTH}; }}
    #main .row > Input, #main PortalField {{ width: 1fr; max-width: {FIELD_MAX_WIDTH}; }}
    #main Input {{ height: 1; border: none; padding: 0 1; }}
    #main Input:focus {{ background-tint: $primary 30%; }}
    #main #remember {{ height: 1; border: none; padding: 0; margin: 0 0 1 {FIELD_LABEL_WIDTH}; }}
    #buttons {{ height: auto; }}
    #buttons Button {{ margin-right: 2; }}
    """

    def __init__(
        self,
        *,
        client: GlobalProtect | None = None,
        keyring: PasswordKeyring | None = None,
        settings: Settings | None = None,
        event_log: Path | None = GP_EVENT_LOG,
        theme: str | None = None,
        language: str | None = None,
    ) -> None:
        """Use `client`, `keyring` and `settings` (new or loaded ones by default).

        `theme` and `language` are ``--theme`` and ``--lang``: for this run, over the settings.
        """
        super().__init__()
        self.client = GlobalProtect() if client is None else client
        self.keyring = PasswordKeyring() if keyring is None else keyring
        self.settings = load_settings() if settings is None else settings
        self.theme_choice = theme or self.settings.theme  # system, light or dark
        self.language_override = language
        self.desktop_scheme: str | None = None  # the desktop's dark/light preference
        self.restart = False  # quit to start again (a new language, #39)
        self._monitor = ColorSchemeMonitor(self._post_scheme)
        self.watcher = StatusWatcher(
            self.client,
            self._post_change,
            on_error=self._post_error,
            on_busy=self._post_busy,
            on_other_user=self._post_other_user,
            event_log=event_log,
        )
        self.known: tuple[KnownPortal, ...] = ()
        self.busy = False
        self.status: Status | None = None
        self.gp_busy = False  # another globalprotect command holds the client (#41)
        self.other_user: str | None = None  # GlobalProtect runs for this user, not ours (#62)
        self.asking = False  # a Disconnect or Quit confirmation is open (#43)
        self._busy_message = ""
        self._busy_screen: BusyScreen | None = None

    def _post_scheme(self, scheme: str | None) -> None:
        """Hand the desktop's new preference from the monitor's thread to the app's."""
        self.post_message(DesktopSchemeChanged(scheme))

    def _post_change(self, old: Status | None, new: Status) -> None:
        """Hand a status change from the watcher's thread to the app's (never blocks)."""
        self.post_message(StatusChanged(old, new))

    def _post_error(self, error: Exception) -> None:
        """Hand a polling error from the watcher's thread to the app's."""
        self.post_message(StatusFailed(error))

    def _post_busy(self, error: GPBusy) -> None:
        """Hand a poll refused by a busy client from the watcher's thread to the app's."""
        self.post_message(StatusBusy())

    def _post_other_user(self, error: GPOtherUser) -> None:
        """Hand a poll refused for another user from the watcher's thread to the app's."""
        self.post_message(StatusOtherUser(error.user))

    def _main(self, selector: str, kind: type[W]) -> W:
        """Return a widget of the main screen, even while a dialog is on top of it.

        `App.query_one` searches only the top screen, which is a dialog while one is open.
        """
        return self.screen_stack[0].query_one(selector, kind)

    # ------------------------------------------------------------ controls

    @property
    def can_connect(self) -> bool:
        """Return True unless an action runs, GlobalProtect is busy, used or already connected."""
        return (
            not self.working
            and self.other_user is None
            and self._state is not ConnectionState.CONNECTED
        )

    @property
    def can_disconnect(self) -> bool:
        """Return True unless an action runs, GlobalProtect is busy, used or disconnected."""
        return (
            not self.working
            and self.other_user is None
            and self._state is not ConnectionState.DISCONNECTED
        )

    @property
    def working(self) -> bool:
        """Return True while an action of ours runs or GlobalProtect is busy."""
        return self.busy or self.gp_busy or self._state in BUSY_STATES

    @property
    def _state(self) -> ConnectionState | None:
        return None if self.status is None else self.status.state

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Dim F2 / F3 when Connect / Disconnect cannot be used; hide them off the main screen."""
        if (
            action in ("connect", "disconnect", "advanced", "settings")
            and self.screen is not self.screen_stack[0]
        ):
            return False
        if action == "refresh":
            return self.panel_shown and self.screen is self.screen_stack[0]
        if action == "connect":
            return True if self.can_connect else None
        if action == "disconnect":
            return True if self.can_disconnect else None
        return True

    def _refresh_controls(self) -> None:
        """Turn the buttons and keys on or off, and show or hide the busy notice."""
        button = self._main("#action", Button)
        if self._state is ConnectionState.CONNECTED:
            button.label, button.variant = _("Disconnect"), "error"
            button.disabled = not self.can_disconnect
        else:
            button.label, button.variant = _("Connect"), "primary"
            button.disabled = not self.can_connect
        self.refresh_bindings()
        self._refresh_busy_screen()

    def _refresh_busy_screen(self) -> None:
        """Cover the main screen while working; uncover it when done.

        The notice is pushed when work starts, before any question, so questions open above it.
        If a question is still open when work ends, the notice closes once that question does.
        """
        shown = self._busy_screen if self._busy_screen in self.screen_stack else None
        if self.working:
            message = self._busy_message or self._busy_text()
            if shown is None:
                self._busy_screen = BusyScreen(message, on_resume=self._refresh_controls)
                self.push_screen(self._busy_screen)
            else:
                shown.set_message(message)
        elif shown is not None and self.screen is shown:
            self.pop_screen()
            self._busy_screen = None

    def _busy_text(self) -> str:
        """Return what the busy notice says when no action of ours runs."""
        if self.gp_busy:
            return _("GlobalProtect is busy with another command…")
        return to_text(self.status) if self.status is not None else ""

    # ------------------------------------------------------------ layout

    def compose(self) -> ComposeResult:
        """Build the main screen in the frame every full screen shares (#50)."""
        yield from page_frame(self._compose_main())

    def _compose_main(self) -> ComposeResult:
        """Build the main screen's own widgets: status, login form and buttons."""
        with Vertical(id="main"):
            yield Static(_("Status: …"), id="status", markup=False)
            with Vertical(id="form"):
                with Horizontal(classes="row"):
                    yield Label(_("Portal"))
                    yield PortalField(id="portal-field")
                with Horizontal(classes="row"):
                    yield Label(_("Username"))
                    yield Input(placeholder=_("asked when needed"), id="username")
                yield Checkbox(_("Remember password"), id="remember", classes="row")
            yield ConnectionPanel(id="panel")
            with Horizontal(id="buttons"):
                # One button that follows the state (#49); Quit is Ctrl+Q and the footer.
                yield Button(_("Connect"), variant="primary", id="action")

    def on_mount(self) -> None:
        """Fill in the last-used portal, set the theme and start watching the status."""
        self.title = APP_NAME
        self.desktop_scheme = desktop_color_scheme()
        self._apply_theme()
        self._monitor.start()
        self.known = self.client.known_portals()
        self._main("#portal-field", PortalField).set_known(self.known)
        last = next((known for known in self.known if known.is_last_used), None)
        if last is not None:
            self._main("#username", Input).value = last.username or ""
        self._refresh_controls()
        self.watcher.start()

    def on_unmount(self) -> None:
        """Stop watching."""
        self.watcher.stop(WATCHER_STOP_TIMEOUT)
        self._monitor.stop()

    # ------------------------------------------------------------ appearance and settings

    def _apply_theme(self) -> None:
        """Show the chosen theme; ``system`` takes the desktop's (light without one)."""
        self.theme = TEXTUAL_THEMES[resolve_theme(self.theme_choice, self.desktop_scheme)]

    def set_theme_choice(self, choice: str) -> None:
        """Switch to theme `choice` (system, light or dark) now."""
        self.theme_choice = choice
        self._apply_theme()

    def on_desktop_scheme_changed(self, message: DesktopSchemeChanged) -> None:
        """Follow the desktop when the theme is ``system``."""
        self.desktop_scheme = message.scheme
        self._apply_theme()

    def action_settings(self) -> None:
        """Open the Settings screen (F6, #39)."""
        if self.screen is self.screen_stack[0]:
            self.push_screen(SettingsScreen())

    def offer_restart(self) -> None:
        """After a language change: offer to start again, unless ``--lang`` holds this run."""
        if self.language_override is not None:
            self.notify(
                _(
                    "Saved. This run keeps --lang {lang}; start without it to use the setting."
                ).format(lang=self.language_override)
            )
            return
        self._ask(
            _(
                "The new language is used from the next start. "
                "Restarting does not change the VPN connection."
            ),
            _("Restart {app} now?").format(app=APP_NAME),
            self._restart,
        )

    def _restart(self) -> None:
        """Quit so that `run_tui`'s caller starts the app again."""
        self.restart = True
        self.exit()

    # ------------------------------------------------------------ status

    def on_status_changed(self, message: StatusChanged) -> None:
        """Show the new state; a toast if the state changed (not the first one, toasts on).

        The watcher also reports the first good poll after a failed or busy one with the same
        state (#40): the line is put back, without a toast.
        """
        self.status = message.new
        self.gp_busy = False
        self.other_user = None
        self._show_status(to_text(message.new), message.new.state.value)
        self._show_panel(message.new.state is ConnectionState.CONNECTED)
        old = message.old
        changed = old is not None and old.state is not message.new.state
        if changed and self.settings.notifications_enabled:
            self.notify(to_text(message.new))
        self._refresh_controls()

    def on_status_failed(self, message: StatusFailed) -> None:
        """Show why the status cannot be read."""
        self.gp_busy = False
        self.other_user = None
        self._show_status(
            _("Status unknown: {reason}").format(reason=message.error),
            ConnectionState.UNKNOWN.value,
        )
        self._refresh_controls()

    def on_status_busy(self, message: StatusBusy) -> None:
        """Another globalprotect command runs: ours (say what it does) or another program's."""
        self.gp_busy = True
        self.other_user = None
        self._show_status(self._busy_message or self._busy_text(), BUSY_CLASS)
        self._refresh_controls()

    def on_status_other_user(self, message: StatusOtherUser) -> None:
        """GlobalProtect runs for another user: say who; Connect and Disconnect stay off (#62)."""
        self.gp_busy = False
        self.other_user = message.user
        self._show_status(other_user_text(message.user), ConnectionState.UNKNOWN.value)
        self._refresh_controls()

    @property
    def panel_shown(self) -> bool:
        """Return True while the connection panel stands in for the login form (#48)."""
        return bool(self._main("#panel", ConnectionPanel).display)

    def _show_panel(self, connected: bool) -> None:
        """Show the connection panel while connected, else the login form (#48).

        The details are read once, when the panel comes up; F5 reads them again.
        """
        if connected == self.panel_shown:
            return
        panel = self._main("#panel", ConnectionPanel)
        form = self._main("#form", Vertical)
        panel.display = connected
        form.display = not connected
        if connected:
            self.action_refresh()
            self._main("#action", Button).focus()
        else:
            self._main("#portal", Input).focus()

    def action_refresh(self) -> None:
        """Read the connection details again (F5, while the panel is shown)."""
        if self.panel_shown:
            panel = self._main("#panel", ConnectionPanel)
            panel.show_loading(self._last_portal(self.known))
            self.details_worker()

    def _last_portal(self, known: Sequence[KnownPortal]) -> str | None:
        """Return the portal GlobalProtect used last, else the one in the form."""
        last = next((portal for portal in known if portal.is_last_used), None)
        if last is not None:
            return last.address
        return self._main("#portal", Input).value.strip() or None

    def _finished_panel(self) -> ConnectionPanel | None:
        """Return the panel for a finished read, or None if the app closed meanwhile."""
        if not self.screen_stack:
            return None
        found = self.screen_stack[0].query("#panel").results(ConnectionPanel)
        return next(found, None)

    def _show_details(self, known: tuple[KnownPortal, ...], details: ConnectionDetails) -> None:
        """Show what `details_worker` read."""
        panel = self._finished_panel()
        if panel is not None:
            panel.show_details(self._last_portal(known), details)

    def _show_details_error(self, error: GPError) -> None:
        """Say in the panel why the details could not be read."""
        panel = self._finished_panel()
        if panel is not None:
            panel.show_error(_("Details not read: {reason}").format(reason=error))

    def _show_status(self, text: str, state: str) -> None:
        """Write `text` on the status line, colored for `state` (a state value or "busy")."""
        status = self._main("#status", Static)
        status.update(text)
        for state_class in [name for name in status.classes if name.startswith(STATE_CLASS_PREFIX)]:
            status.remove_class(state_class)
        status.add_class(STATE_CLASS_PREFIX + state)

    # ------------------------------------------------------------ actions

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Disconnect with the action button while connected, else connect (#49)."""
        if event.button.id != "action":
            return
        if self._state is ConnectionState.CONNECTED:
            self.action_disconnect()
        else:
            self.action_connect()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the portal or username field connects."""
        self.action_connect()

    def on_portal_field_chosen(self, event: PortalField.Chosen) -> None:
        """Use the remembered username of the picked portal, then go on to that field."""
        username = self._main("#username", Input)
        username.value = event.portal.username or ""
        username.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        """Fill in the remembered username of a known portal, if the field is empty."""
        if event.input.id != "portal":
            return
        username = self._main("#username", Input)
        for known in self.known:
            same = known.address.casefold() == event.value.strip().casefold()
            if same and known.username and not username.value:
                username.value = known.username

    def action_connect(self) -> None:
        """Connect to the portal in the form."""
        if not self.can_connect:
            return
        portal = self._main("#portal", Input).value.strip()
        if not portal:
            self.notify(_("Type a portal to connect to."), severity="warning")
            self._main("#portal", Input).focus()
            return
        username = self._main("#username", Input).value.strip() or None
        remember = self._main("#remember", Checkbox).value
        self.set_busy(True, _("Connecting…"))
        self.connect_worker(portal, username, remember)

    def action_disconnect(self) -> None:
        """Ask, then disconnect (#43)."""
        if not self.can_disconnect:
            return
        self._ask("", _("Disconnect from the VPN?"), self._disconnect)

    def _disconnect(self) -> None:
        """Disconnect, if it still can be done now that the question is answered."""
        if not self.can_disconnect:
            return
        self.set_busy(True, _("Disconnecting…"))
        self.disconnect_worker()

    def action_advanced(self) -> None:
        """Open the Advanced screen (F4, #38)."""
        if self.screen is self.screen_stack[0]:
            self.push_screen(AdvancedScreen())

    def action_about(self) -> None:
        """Show the About dialog (F1, or a click on the copyright line, #42)."""
        if not isinstance(self.screen, AboutScreen):
            self.push_screen(AboutScreen(about_lines(APP_NAME, __version__)))

    def on_click(self, event: events.Click) -> None:
        """Open the About dialog when the copyright line is clicked."""
        if event.widget is not None and event.widget.id == "copyright":
            self.action_about()

    async def action_quit(self) -> None:
        """Ask, then quit (Ctrl+Q, #43)."""
        self._confirm_quit()

    def _confirm_quit(self) -> None:
        """Ask whether to quit; the VPN connection is left as it is."""
        self._ask(
            _("Quitting does not change the VPN connection."),
            _("Quit {app}?").format(app=APP_NAME),
            self.exit,
        )

    def _ask(self, message: str, question: str, on_yes: Callable[[], object]) -> None:
        """Show a yes/no question (one at a time) and call `on_yes` on Yes."""
        if self.asking:
            return
        self.asking = True

        def answered(yes: bool | None) -> None:
            self.asking = False
            if yes:
                on_yes()

        self.push_screen(ConfirmScreen(message, question), answered)

    def set_busy(self, busy: bool, message: str = "") -> None:
        """Mark an action of ours as running (`message` on the busy notice) or done."""
        self.busy = busy
        self._busy_message = message if busy else ""
        if not busy:
            self.gp_busy = False  # it was our own command that held the client
        self._refresh_controls()

    # ------------------------------------------------------------ workers

    @work(thread=True, exclusive=True, group="action")
    def connect_worker(self, portal: str, username: str | None, remember: bool) -> None:
        """Connect in a thread; questions open dialogs."""
        terminal = DialogTerminal(self, _question)
        handler = dialog_challenge_handler(self, _question, ConfirmScreen)
        confirm = dialog_confirm(self, ConfirmScreen)
        forget_saved = False
        try:
            while True:
                try:
                    result = connect_flow(
                        self.client,
                        self.keyring,
                        terminal,
                        portal=portal,
                        username=username,
                        forget_saved=forget_saved,
                        remember=remember,
                        on_challenge=handler,
                        confirm=confirm,
                    )
                except GPPortalChanged as error:
                    if forget_saved or not self._ask_clear_saved(error):
                        raise
                    forget_saved = True
                    continue
                break
            self.call_from_thread(self.notify, result.message)
        except (GPError, ValueError) as error:
            logger.warning("connect failed: %s", getattr(error, "code", "invalid"))
            self.call_from_thread(self.notify, str(error), severity="error")
        finally:
            self.call_from_thread(self.set_busy, False)
            self.watcher.poll_now()

    def _ask_clear_saved(self, error: GPPortalChanged) -> bool:
        """Ask (from a worker) whether to clear the other portal's saved credentials."""
        question = _(
            "GlobalProtect would send the saved credentials of {old} to {new}. "
            "Clear them and connect?"
        ).format(old=error.remembered, new=error.portal)
        return wait_for_dialog(self, lambda: ConfirmScreen(str(error), question)) is True

    @work(thread=True, exclusive=True, group="details")
    def details_worker(self) -> None:
        """Read the connection details (and which portal was used) in a thread (#48)."""
        try:
            known = self.client.known_portals()
            details = self.client.details()
        except GPError as error:
            logger.warning("details failed: %s", error.code)
            self.call_from_thread(self._show_details_error, error)
            return
        self.call_from_thread(self._show_details, known, details)

    @work(thread=True, exclusive=True, group="action")
    def disconnect_worker(self) -> None:
        """Disconnect in a thread; a passcode question opens a dialog."""
        try:
            self.client.disconnect(
                on_challenge=dialog_challenge_handler(self, _question, ConfirmScreen)
            )
            self.call_from_thread(self.notify, _("Disconnected"))
        except GPNotConnected:
            self.call_from_thread(self.notify, _("Not connected."), severity="warning")
        except GPError as error:
            logger.warning("disconnect failed: %s", error.code)
            self.call_from_thread(self.notify, str(error), severity="error")
        finally:
            self.call_from_thread(self.set_busy, False)
            self.watcher.poll_now()
