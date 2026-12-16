# SPDX-License-Identifier: GPL-3.0-or-later
"""The Advanced screen of the terminal app: the remaining commands (#38).

A menu on the left, the chosen item on the right. Information views load when chosen and again
on F5 (or Refresh); they show the same text as the CLI (`pardus_gp.output.to_text`). Actions
ask first, then run in a thread worker under the app's busy notice; their questions (passphrase,
OTP) open dialogs like Connect's. The work itself is in `pardus_gp.frontend`, shared with the CLI.
"""

import logging
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    Button,
    ContentSwitcher,
    Footer,
    Header,
    Input,
    Label,
    OptionList,
    Static,
    Tree,
)
from textual.widgets.option_list import Option

from pardus_gp import __version__
from pardus_gp.challenge import ChallengeHandler
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPBusy, GPError
from pardus_gp.frontend import (
    TerminalAuth,
    collect_log,
    import_certificate,
    prefer_gateway,
    rediscover,
    remove_saved_credentials,
    resubmit_hip,
    set_client_log,
    set_ssl_only,
)
from pardus_gp.i18n import _
from pardus_gp.models import HostState, InfoNode, ManualGateway, SslOnlySetting
from pardus_gp.output import (
    AboutReport,
    ActionDone,
    GatewayList,
    LastError,
    Notifications,
    WelcomePage,
    to_text,
)
from pardus_gp.tui.bridge import ScreenTerminal, dialog_challenge_handler
from pardus_gp.tui.screens import ConfirmScreen, QuestionScreen
from pardus_gp.tui.utils import BUSY_RETRIES, BUSY_RETRY_SECONDS
from pardus_gp.utils import GP_LOG_LEVELS, LOGGER_NAME

if TYPE_CHECKING:
    from textual.widgets.tree import TreeNode

    from pardus_gp.tui.app import PardusGPApp

logger = logging.getLogger(f"{LOGGER_NAME}.tui")


def when_free[T](call: Callable[[], T]) -> T:
    """Run `call`; if GlobalProtect is busy (e.g. our own status poll), try again a few times.

    `GPBusy` means nothing was run, so trying again is safe.
    """
    for _attempt in range(BUSY_RETRIES - 1):
        try:
            return call()
        except GPBusy:
            time.sleep(BUSY_RETRY_SECONDS)
    return call()


def _question(message: str, prompt: str, secret: bool) -> QuestionScreen:
    return QuestionScreen(message, prompt, secret=secret)


class Pane(Vertical):
    """One item of the Advanced screen: a title, then the item's own widgets."""

    DEFAULT_CSS = """
    Pane { padding: 0 1; }
    Pane .pane-title { text-style: bold; margin-bottom: 1; }
    Pane .pane-help { color: $text-muted; margin-bottom: 1; }
    Pane .pane-buttons { height: auto; margin-top: 1; }
    Pane .pane-buttons Button { margin-right: 2; }
    """

    def __init__(self, title: str, *, id: str) -> None:
        """Show `title` above the pane."""
        super().__init__(id=id)
        self.title = title
        self.loaded = False

    @property
    def gp_app(self) -> "PardusGPApp":
        """Return the app (it has the client, keyring and busy notice)."""
        return self.app  # type: ignore[return-value]

    @property
    def client(self) -> GlobalProtect:
        """Return the GlobalProtect client."""
        return self.gp_app.client

    def reload(self) -> None:
        """Read what the pane shows again; panes without data do nothing."""
        self.loaded = True

    def confirm_and_run(
        self, question: str, busy_message: str, action: Callable[[], ActionDone], after: str = ""
    ) -> None:
        """Ask `question`; on Yes run `action` in a worker under the busy notice.

        The result or error is a toast; `after` is "reload" to read the pane again afterwards.
        """
        app = self.gp_app
        if app.busy:
            return

        def answered(yes: bool | None) -> None:
            if not yes or app.busy:
                return
            app.set_busy(True, busy_message)
            self.run_worker(lambda: self._act(action, after), thread=True, group="action")

        app.push_screen(ConfirmScreen("", question), answered)

    def _act(self, action: Callable[[], ActionDone], after: str) -> None:
        """Run `action` (in a worker thread) and report it."""
        app = self.gp_app
        try:
            done = when_free(action)
            app.call_from_thread(app.notify, to_text(done))
        except (GPError, OSError, ValueError) as error:
            logger.warning("advanced action failed: %s", getattr(error, "code", "invalid"))
            app.call_from_thread(app.notify, str(error), severity="error")
        finally:
            app.call_from_thread(app.set_busy, False)
            app.watcher.poll_now()
            if after == "reload":
                app.call_from_thread(self.reload)


class TextPane(Pane):
    """A read-only view: `load(client)` returns the text to show."""

    def __init__(self, title: str, load: Callable[[GlobalProtect], str], *, id: str) -> None:
        """Show what `load` returns."""
        super().__init__(title, id=id)
        self.load = load

    def compose(self) -> ComposeResult:
        """Build the view."""
        yield Label(self.title, classes="pane-title")
        with VerticalScroll():
            yield Static("", classes="pane-text", markup=False)
        with Horizontal(classes="pane-buttons"):
            yield Button(_("Refresh"), classes="refresh")

    @property
    def text(self) -> Static:
        """Return the widget that shows the text."""
        return self.query_one(".pane-text", Static)

    def reload(self) -> None:
        """Read again in a worker."""
        super().reload()
        self.text.update(_("Loading…"))
        self.run_worker(self._read, thread=True, exclusive=True, group="read")

    def _read(self) -> None:
        """Read (in a worker thread) and show the text or the error."""
        try:
            text = when_free(lambda: self.load(self.client))
        except (GPError, OSError, ValueError) as error:
            text = str(error)
        self.app.call_from_thread(self.text.update, text)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Refresh reads again."""
        event.stop()
        self.reload()


class HostStatePane(Pane):
    """The host information sent for HIP checks, as a tree."""

    def compose(self) -> ComposeResult:
        """Build the view."""
        yield Label(self.title, classes="pane-title")
        yield Tree(_("Host state"), id="host-state-tree")
        with Horizontal(classes="pane-buttons"):
            yield Button(_("Refresh"), classes="refresh")

    def reload(self) -> None:
        """Read again in a worker."""
        super().reload()
        tree = self.query_one(Tree)
        tree.clear()
        tree.root.set_label(_("Loading…"))
        self.run_worker(self._read, thread=True, exclusive=True, group="read")

    def _read(self) -> None:
        """Read the report (in a worker thread) and show it."""
        try:
            report: HostState | str | None = when_free(self.client.host_state)
        except (GPError, OSError, ValueError) as error:
            report = str(error)
        self.app.call_from_thread(self._show, report)

    def _show(self, report: HostState | str | None) -> None:
        """Fill the tree, or show why there is nothing."""
        tree = self.query_one(Tree)
        tree.clear()
        if isinstance(report, str):
            tree.root.set_label(report)
            return
        if report is None or not report.report:
            tree.root.set_label(to_text(HostState(())))
            return
        tree.root.set_label(_("Host state"))
        for node in report.report:
            self._add(tree.root, node)
        tree.root.expand()

    def _add(self, parent: "TreeNode[None]", node: InfoNode) -> None:
        label = node.name if node.value is None else f"{node.name}: {node.value}"
        if node.children:
            branch = parent.add(label, expand=False)
            for child in node.children:
                self._add(branch, child)
        else:
            parent.add_leaf(label)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Refresh reads again."""
        event.stop()
        self.reload()


class GatewaysPane(Pane):
    """The manual gateways; one can be marked as preferred."""

    def compose(self) -> ComposeResult:
        """Build the view."""
        yield Label(self.title, classes="pane-title")
        yield Static(
            _("Choose a gateway and press Make preferred."), classes="pane-help", markup=False
        )
        yield OptionList(id="gateway-list", markup=False)
        with Horizontal(classes="pane-buttons"):
            yield Button(_("Make preferred"), id="prefer", variant="primary", disabled=True)
            yield Button(_("Refresh"), classes="refresh")

    def __init__(self, title: str, *, id: str) -> None:
        """Start empty."""
        super().__init__(title, id=id)
        self.gateways: tuple[ManualGateway, ...] = ()

    def reload(self) -> None:
        """Read again in a worker."""
        super().reload()
        options = self.query_one("#gateway-list", OptionList)
        options.clear_options()
        options.add_option(Option(_("Loading…"), disabled=True))
        self.query_one("#prefer", Button).disabled = True
        self.run_worker(self._read, thread=True, exclusive=True, group="read")

    def _read(self) -> None:
        """Read the gateways (in a worker thread) and show them."""
        try:
            gateways: tuple[ManualGateway, ...] | str = when_free(self.client.manual_gateways)
        except (GPError, OSError, ValueError) as error:
            gateways = str(error)
        self.app.call_from_thread(self._show, gateways)

    def _show(self, gateways: tuple[ManualGateway, ...] | str) -> None:
        options = self.query_one("#gateway-list", OptionList)
        options.clear_options()
        if isinstance(gateways, str) or not gateways:
            self.gateways = ()
            text = gateways if isinstance(gateways, str) else to_text(GatewayList(()))
            options.add_option(Option(text, disabled=True))
            return
        self.gateways = gateways
        options.add_options([Option(to_text(GatewayList((gw,)))) for gw in gateways])
        options.highlighted = 0
        self.query_one("#prefer", Button).disabled = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Refresh reads again; Make preferred asks, then marks the highlighted gateway."""
        event.stop()
        if event.button.id != "prefer":
            self.reload()
            return
        self._prefer(self.query_one("#gateway-list", OptionList).highlighted)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        """Enter (or a click) on a gateway is Make preferred."""
        event.stop()
        self._prefer(event.option_index)

    def _prefer(self, index: int | None) -> None:
        """Ask, then mark gateway `index` as preferred."""
        if index is None or not self.gateways:
            return
        name = self.gateways[index].name
        self.confirm_and_run(
            _("Make {name} the preferred gateway?").format(name=name),
            _("Setting the preferred gateway…"),
            lambda: prefer_gateway(self.client, name),
            after="reload",
        )


class SslOnlyPane(Pane):
    """The SSL-only setting: shown, and turned on or off if the portal allows it."""

    def compose(self) -> ComposeResult:
        """Build the view."""
        yield Label(self.title, classes="pane-title")
        yield Static(
            _("SSL only: the tunnel uses SSL and never IPsec."), classes="pane-help", markup=False
        )
        yield Static("", id="ssl-only-value", markup=False)
        with Horizontal(classes="pane-buttons"):
            yield Button(_("Turn on"), id="ssl-on", disabled=True)
            yield Button(_("Turn off"), id="ssl-off", disabled=True)
            yield Button(_("Refresh"), classes="refresh")

    def reload(self) -> None:
        """Read again in a worker."""
        super().reload()
        self.query_one("#ssl-only-value", Static).update(_("Loading…"))
        for button_id in ("#ssl-on", "#ssl-off"):
            self.query_one(button_id, Button).disabled = True
        self.run_worker(self._read, thread=True, exclusive=True, group="read")

    def _read(self) -> None:
        try:
            setting: SslOnlySetting | str = when_free(self.client.ssl_only)
        except (GPError, OSError, ValueError) as error:
            setting = str(error)
        self.app.call_from_thread(self._show, setting)

    def _show(self, setting: SslOnlySetting | str) -> None:
        text = setting if isinstance(setting, str) else to_text(setting)
        self.query_one("#ssl-only-value", Static).update(text)
        if isinstance(setting, SslOnlySetting) and setting.changeable:
            self.query_one("#ssl-on", Button).disabled = setting.enabled
            self.query_one("#ssl-off", Button).disabled = not setting.enabled

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Turn on / Turn off ask, then change it; Refresh reads again."""
        event.stop()
        if event.button.id not in ("ssl-on", "ssl-off"):
            self.reload()
            return
        enabled = event.button.id == "ssl-on"
        question = _("Turn SSL only on?") if enabled else _("Turn SSL only off?")
        self.confirm_and_run(
            question,
            _("Changing SSL only…"),
            lambda: set_ssl_only(self.client, enabled),
            after="reload",
        )


class ActionPane(Pane):
    """An action: what it does, and one button per choice. Each asks before it runs.

    `run(choice)` does the work in a worker thread; `question(choice)` is what is asked first.
    """

    def __init__(
        self,
        title: str,
        help_text: str,
        choices: Sequence[tuple[str, str]],
        question: Callable[[str], str],
        busy_message: str,
        run: Callable[[str], ActionDone],
        *,
        id: str,
    ) -> None:
        """Offer `choices` as (button label, value) pairs."""
        super().__init__(title, id=id)
        self.help_text = help_text
        self.choices = tuple(choices)
        self.question = question
        self.busy_message = busy_message
        self.run = run

    def compose(self) -> ComposeResult:
        """Build the view."""
        yield Label(self.title, classes="pane-title")
        yield Static(self.help_text, classes="pane-help", markup=False)
        yield from self.compose_extra()
        with Horizontal(classes="pane-buttons"):
            for index, (label, _value) in enumerate(self.choices):
                yield Button(label, id=f"{self.id}-choice-{index}", variant="primary")

    def compose_extra(self) -> ComposeResult:
        """Return more widgets above the buttons (none here)."""
        yield from ()

    def choice_value(self, index: int) -> str | None:
        """Return the value of choice `index`; None stops (subclasses check their fields)."""
        return self.choices[index][1]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Ask, then run the chosen action."""
        event.stop()
        value = self.choice_value(int(str(event.button.id).rsplit("-", 1)[1]))
        if value is None:
            return
        self.confirm_and_run(self.question(value), self.busy_message, lambda: self.run(value))


class ImportCertificatePane(ActionPane):
    """Import a client certificate from a file; its passphrase is asked in a dialog."""

    def compose_extra(self) -> ComposeResult:
        """Add the file field."""
        yield Input(placeholder=_("/path/to/certificate.p12"), id="certificate-path")

    def choice_value(self, index: int) -> str | None:
        """Return the file in the field; if it is empty, say so and stop."""
        path = self.query_one("#certificate-path", Input).value.strip()
        if not path:
            self.app.notify(_("Type the certificate file to import."), severity="warning")
            self.query_one("#certificate-path", Input).focus()
            return None
        return path


ADVANCED_ITEMS: tuple[str, ...] = (
    "details",
    "statistics",
    "host-state",
    "gateways",
    "notifications",
    "welcome-page",
    "last-error",
    "directories",
    "about",
    "ssl-only",
    "rediscover",
    "resubmit-hip",
    "client-log",
    "collect-log",
    "import-certificate",
    "remove-user",
)
INFORMATION_ITEMS = ADVANCED_ITEMS[:9]


class AdvancedScreen(Screen[None]):
    """Every other command: information views, then actions. Escape goes back."""

    CSS = """
    AdvancedScreen > Horizontal { height: 1fr; }
    AdvancedScreen #advanced-menu { width: 30; height: 100%; }
    AdvancedScreen ContentSwitcher { width: 1fr; height: 100%; padding: 0 1; }
    AdvancedScreen #certificate-path { width: 60; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", _("Back")),
        Binding("f4", "back", _("Back"), show=False),
        Binding("f5", "refresh", _("Refresh")),
    ]

    @property
    def gp_app(self) -> "PardusGPApp":
        """Return the app."""
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        """Build the menu and the panes."""
        panes = self._panes()
        yield Header()
        with Horizontal():
            yield OptionList(*self._menu(panes), id="advanced-menu", markup=False)
            with ContentSwitcher(initial="details"):
                yield from panes
        yield Footer()

    @staticmethod
    def _menu(panes: Sequence["Pane"]) -> list[Option]:
        labels = {pane.id: pane.title for pane in panes}
        menu = [Option(_("— Information —"), disabled=True)]
        menu += [Option(labels[item], id=item) for item in INFORMATION_ITEMS]
        menu.append(Option(_("— Actions —"), disabled=True))
        menu += [Option(labels[item], id=item) for item in ADVANCED_ITEMS[len(INFORMATION_ITEMS) :]]
        return menu

    def _panes(self) -> list[Pane]:
        client = self.gp_app.client
        keyring = self.gp_app.keyring

        def handler() -> ChallengeHandler:
            return dialog_challenge_handler(self.app, _question, ConfirmScreen)

        def run_rediscover(_value: str) -> ActionDone:
            auth = TerminalAuth(ScreenTerminal(self.app, _question))
            return rediscover(client, auth, handler())

        def run_remove(_value: str) -> ActionDone:
            return remove_saved_credentials(client, keyring, handler())

        def run_import(path: str) -> ActionDone:
            return import_certificate(client, path, handler())

        return [
            TextPane(_("Connection details"), lambda c: to_text(c.details()), id="details"),
            TextPane(_("Statistics"), lambda c: to_text(c.statistics()), id="statistics"),
            HostStatePane(_("Host state"), id="host-state"),
            GatewaysPane(_("Gateways"), id="gateways"),
            TextPane(
                _("Notifications"),
                lambda c: to_text(Notifications(c.notifications())),
                id="notifications",
            ),
            TextPane(
                _("Welcome page"),
                lambda c: to_text(WelcomePage(c.welcome_page())),
                id="welcome-page",
            ),
            TextPane(
                _("Last error"), lambda c: to_text(LastError(c.last_error())), id="last-error"
            ),
            TextPane(_("Directories"), lambda c: to_text(c.directories()), id="directories"),
            TextPane(
                _("Versions"), lambda c: to_text(AboutReport(__version__, c.version())), id="about"
            ),
            SslOnlyPane(_("SSL only"), id="ssl-only"),
            ActionPane(
                _("Rediscover network"),
                _("Drops the tunnel and connects again to the best gateway. Only while connected."),
                [(_("Rediscover"), "")],
                lambda _v: _("Drop the tunnel and connect again?"),
                _("Rediscovering the network…"),
                run_rediscover,
                id="rediscover",
            ),
            ActionPane(
                _("Resubmit HIP"),
                _("Sends the host information (HIP report) to the gateway again."),
                [(_("Resubmit"), "")],
                lambda _v: _("Send the HIP report again?"),
                _("Sending the HIP report…"),
                lambda _v: resubmit_hip(client),
                id="resubmit-hip",
            ),
            ActionPane(
                _("GlobalProtect log level"),
                _(
                    "GlobalProtect's own logging (not ours). Only debug and dump are offered; "
                    "there is no way back to a quieter level."
                ),
                [(level, level) for level in GP_LOG_LEVELS],
                lambda level: _("Set GlobalProtect's log level to {level}?").format(level=level),
                _("Setting the log level…"),
                lambda level: set_client_log(client, level),
                id="client-log",
            ),
            ActionPane(
                _("Support archive"),
                _(
                    "Saves GlobalProtect's logs in an archive for the help desk. It contains "
                    "details of this computer."
                ),
                [(_("Save archive"), "")],
                lambda _v: _("Save a support archive?"),
                _("Saving the support archive…"),
                lambda _v: collect_log(client),
                id="collect-log",
            ),
            ImportCertificatePane(
                _("Import certificate"),
                _("Imports a client certificate (.p12). Its passphrase is asked if needed."),
                [(_("Import"), "")],
                lambda path: _("Import the certificate {path}?").format(path=path),
                _("Importing the certificate…"),
                run_import,
                id="import-certificate",
            ),
            ActionPane(
                _("Remove saved credentials"),
                _(
                    "Clears GlobalProtect's saved username and password, and the password saved "
                    "here for its portal. GlobalProtect also disconnects."
                ),
                [(_("Remove"), "")],
                lambda _v: _("Clear the saved credentials and disconnect?"),
                _("Removing the saved credentials…"),
                run_remove,
                id="remove-user",
            ),
        ]

    def on_mount(self) -> None:
        """Show the first view."""
        menu = self.query_one("#advanced-menu", OptionList)
        menu.highlighted = 1
        menu.focus()
        self._show("details")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        """Show the chosen item (and read it the first time)."""
        if event.option_list.id != "advanced-menu" or event.option.id is None:
            return
        event.stop()
        self._show(event.option.id)

    def _show(self, item: str) -> None:
        self.query_one(ContentSwitcher).current = item
        pane = self.query_one(f"#{item}", Pane)
        if not pane.loaded:
            pane.reload()

    def action_refresh(self) -> None:
        """Read the shown view again."""
        current = self.query_one(ContentSwitcher).current
        if current is not None:
            self.query_one(f"#{current}", Pane).reload()

    def action_back(self) -> None:
        """Go back to the main screen."""
        self.app.pop_screen()
