# SPDX-License-Identifier: GPL-3.0-or-later
"""What the desktop app's main page shows and does, without GTK (#51).

The GTK windows (`pardus_gp.gui.windows`) only draw what `MainModel` says and pass on what the
person does; every decision lives here, so it is tested without a display (todo.md §15). The
rules follow the terminal app's main screen (#37, #41, #43, #45).
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.dialogs import (
    DialogHost,
    DialogTerminal,
    dialog_challenge_handler,
    dialog_confirm,
    wait_for_dialog,
)
from pardus_gp.errors import GPError, GPPortalChanged
from pardus_gp.frontend import connect_flow
from pardus_gp.gui.utils import ACCELS, BUSY_STATES, BUSY_STYLE, STATE_STYLES
from pardus_gp.i18n import _
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import ConnectionState, KnownPortal, Status
from pardus_gp.output import about_lines, to_text
from pardus_gp.settings import Settings
from pardus_gp.utils import APP_NAME


@dataclass(frozen=True)
class Question:
    """A dialog that asks for text: `message` (may be empty) above `prompt`; `secret` hides it."""

    message: str
    prompt: str
    secret: bool


@dataclass(frozen=True)
class Confirm:
    """A yes/no dialog: `message` (may be empty) above `question`; No is the default."""

    message: str
    question: str


@dataclass(frozen=True)
class Outcome:
    """What an action ended with: `message` for the person; `error` if it failed."""

    message: str
    error: bool = False


@dataclass(frozen=True)
class PortalChoice:
    """One known portal in the ▼ list: its address and the line shown for it."""

    address: str
    label: str
    last_used: bool


def _question(message: str, prompt: str, secret: bool) -> Question:
    return Question(message, prompt, secret)


class MainModel:
    """The main page: status line, login form, the action button and the busy notice.

    Status events and the person's actions arrive on the main loop; `connect` runs in a worker
    thread and asks its questions through a `DialogHost`.
    """

    def __init__(
        self,
        client: GlobalProtect,
        keyring: PasswordKeyring,
        settings: Settings,
    ) -> None:
        """Show `client`'s connection; save passwords in `keyring`; follow `settings`."""
        self.client = client
        self.keyring = keyring
        self.settings = settings
        self.status: Status | None = None
        self.status_line = _("Status: …")
        self.status_style: str | None = None
        self.busy = False  # an action of ours runs
        self.busy_message = ""
        self.gp_busy = False  # another globalprotect command holds the client (#41)
        self.known: tuple[KnownPortal, ...] = ()

    # ------------------------------------------------------------ status

    def on_change(self, old: Status | None, new: Status) -> str | None:
        """Show `new`; return the text of a desktop notification, or None for none.

        A notification only for a change of state after the first one, when they are on.
        """
        self.status = new
        self.gp_busy = False
        self._show(to_text(new), new.state.value)
        changed = old is not None and old.state is not new.state
        return to_text(new) if changed and self.settings.notifications_enabled else None

    def on_error(self, error: Exception) -> None:
        """Say why the status cannot be read."""
        self.gp_busy = False
        reason = _("Status unknown: {reason}").format(reason=error)
        self._show(reason, ConnectionState.UNKNOWN.value)

    def on_busy(self) -> None:
        """Another globalprotect command runs: ours (say what it does) or another program's."""
        self.gp_busy = True
        self._show(self.busy_message or self._busy_text(), BUSY_STYLE)

    def _show(self, text: str, state: str) -> None:
        self.status_line = text
        self.status_style = STATE_STYLES.get(state)

    @property
    def state(self) -> ConnectionState | None:
        """Return the last state read, None before the first."""
        return None if self.status is None else self.status.state

    @property
    def working(self) -> bool:
        """Return True while an action of ours runs or GlobalProtect is busy."""
        return self.busy or self.gp_busy or self.state in BUSY_STATES

    @property
    def can_connect(self) -> bool:
        """Return True unless something runs or GlobalProtect is already connected."""
        return not self.working and self.state is not ConnectionState.CONNECTED

    @property
    def busy_text(self) -> str | None:
        """Return what the busy notice says, or None while the page can be used."""
        if not self.working:
            return None
        return self.busy_message or self._busy_text()

    def _busy_text(self) -> str:
        if self.gp_busy:
            return _("GlobalProtect is busy with another command…")
        return to_text(self.status) if self.status is not None else ""

    def start_action(self, message: str) -> None:
        """Mark an action of ours as running; `message` goes on the busy notice."""
        self.busy = True
        self.busy_message = message

    def end_action(self) -> None:
        """Mark our action as done; it was our own command that held the client."""
        self.busy = False
        self.busy_message = ""
        self.gp_busy = False

    # ------------------------------------------------------------ portals

    def load_portals(self) -> None:
        """Read the portals GlobalProtect knows (last used first)."""
        self.known = self.client.known_portals()

    @property
    def last_used(self) -> KnownPortal | None:
        """Return the portal GlobalProtect used last, if it knows one."""
        return next((portal for portal in self.known if portal.is_last_used), None)

    @property
    def portal_choices(self) -> list[PortalChoice]:
        """Return the ▼ list, as ``pardus-gp portals`` prints it (``*`` marks the last used)."""
        return [
            PortalChoice(portal.address, to_text([portal]), portal.is_last_used)
            for portal in self.known
        ]

    def username_for(self, address: str) -> str | None:
        """Return the username GlobalProtect remembers for portal `address` (any case)."""
        wanted = address.strip().casefold()
        for portal in self.known:
            if portal.address.casefold() == wanted:
                return portal.username
        return None

    # ------------------------------------------------------------ actions

    @staticmethod
    def check_portal(portal: str) -> str | None:
        """Return why Connect cannot start with `portal` (a message), or None if it can."""
        if not portal.strip():
            return _("Type a portal to connect to.")
        return None

    def connect(
        self,
        host: DialogHost,
        portal: str,
        username: str | None,
        remember: bool,
    ) -> Outcome:
        """Connect to `portal`; ask on `host` (from a worker thread, never the main loop).

        If GlobalProtect would send another portal's saved credentials, ask to clear them and
        try once more (#21).
        """
        terminal = DialogTerminal(host, _question)
        handler = dialog_challenge_handler(host, _question, Confirm)
        confirm = dialog_confirm(host, Confirm)
        forget_saved = False
        try:
            while True:
                try:
                    result = connect_flow(
                        self.client,
                        self.keyring,
                        terminal,
                        portal=portal.strip(),
                        username=(username or "").strip() or None,
                        forget_saved=forget_saved,
                        remember=remember,
                        on_challenge=handler,
                        confirm=confirm,
                    )
                except GPPortalChanged as error:
                    if forget_saved or not self._clear_saved(host, error):
                        raise
                    forget_saved = True
                    continue
                return Outcome(result.message)
        except (GPError, ValueError) as error:
            return Outcome(str(error), error=True)

    @staticmethod
    def _clear_saved(host: DialogHost, error: GPPortalChanged) -> bool:
        question = _(
            "GlobalProtect would send the saved credentials of {old} to {new}. "
            "Clear them and connect?"
        ).format(old=error.remembered, new=error.portal)
        return wait_for_dialog(host, lambda: Confirm(str(error), question)) is True

    # ------------------------------------------------------------ quit and About

    @staticmethod
    def quit_question() -> Confirm:
        """Return the question asked before the window closes (#43)."""
        return Confirm(
            _("Quitting does not change the VPN connection."),
            _("Quit {app}?").format(app=APP_NAME),
        )

    @staticmethod
    def about() -> Sequence[str]:
        """Return the About text: name and version, what it is, copyright, license (#42)."""
        return about_lines(APP_NAME, __version__)


def shortcut_titles() -> dict[str, str]:
    """Return what each action with a key does, for the shortcuts window (translated)."""
    return {
        "app.connect": _("Connect"),
        "app.about": _("About"),
        "app.shortcuts": _("Keyboard Shortcuts"),
        "app.quit": _("Quit"),
    }


def shortcut_rows() -> list[tuple[str, str]]:
    """Return ``(accelerators, title)`` for every key of the app, in `ACCELS` order."""
    titles = shortcut_titles()
    return [(" ".join(keys), titles[action]) for action, keys in ACCELS.items()]
