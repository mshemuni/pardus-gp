# SPDX-License-Identifier: GPL-3.0-or-later
"""What the desktop app's Advanced page shows and does, without GTK (#53).

The same items as the terminal app's Advanced screen (#38): information views, read when first
shown and on Refresh, showing the CLI's text (`pardus_gp.output.to_text`); and actions, which ask
first and run under the busy spinner. The work itself is in `pardus_gp.frontend`, shared with the
CLI and the TUI.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.dialogs import DialogHost, DialogTerminal, dialog_challenge_handler
from pardus_gp.errors import GPError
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
    when_free,
)
from pardus_gp.gui.model import Confirm, Outcome, Question
from pardus_gp.i18n import _
from pardus_gp.keyring import PasswordKeyring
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
from pardus_gp.utils import GP_LOG_LEVELS

# Errors a view or action reports in the page instead of failing.
EXPECTED_ERRORS = (GPError, OSError, ValueError)


class Kind(Enum):
    """How an item is drawn."""

    TEXT = "text"  # a view: text
    TREE = "tree"  # a view: the host-state tree
    GATEWAYS = "gateways"  # a view: gateways, each with Make preferred
    SSL_ONLY = "ssl-only"  # a view: the setting, with Turn on / Turn off
    ACTION = "action"  # an action: one button per choice
    CERTIFICATE = "certificate"  # an action with a file field


@dataclass(frozen=True)
class Item:
    """One entry of the Advanced page's list.

    Attributes:
        id: stable name, e.g. ``"details"`` (as in the TUI).
        title: shown in the list and above the item.
        kind: how it is drawn.
        help: what an action does (shown above its buttons).
        choices: an action's buttons, as (label, value).

    """

    id: str
    title: str
    kind: Kind
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()

    @property
    def is_information(self) -> bool:
        """Return True for an information view (listed first; never asks, except Make preferred)."""
        return self.kind in (Kind.TEXT, Kind.TREE, Kind.GATEWAYS)

    @property
    def reads(self) -> bool:
        """Return True if the item shows data read from GlobalProtect (SSL only does too)."""
        return self.is_information or self.kind is Kind.SSL_ONLY


@dataclass(frozen=True)
class ViewRead:
    """What reading a view found; `text` is also why there is nothing (or the error).

    Attributes:
        text: the text to show (for every kind but a filled tree or gateway list).
        error: the read failed; `text` says why.
        nodes: the host-state tree.
        gateways: the manual gateways, with `labels` to show for them.
        can_turn_on: SSL only can be turned on now.
        can_turn_off: SSL only can be turned off now.

    """

    text: str = ""
    error: bool = False
    nodes: tuple[InfoNode, ...] = ()
    gateways: tuple[ManualGateway, ...] = ()
    labels: tuple[str, ...] = ()
    can_turn_on: bool = False
    can_turn_off: bool = False


@dataclass(frozen=True)
class ActionRequest:
    """An action to ask about and run: `question` first, `busy` while it runs.

    `reload` is True when the item's view is read again afterwards (gateways, SSL only).
    """

    item: str
    value: str
    question: Confirm
    busy: str
    reload: bool = False


def advanced_items() -> tuple[Item, ...]:
    """Return every item, information views first, in the TUI's order (translated)."""
    return (
        Item("details", _("Connection details"), Kind.TEXT),
        Item("statistics", _("Statistics"), Kind.TEXT),
        Item("host-state", _("Host state"), Kind.TREE),
        Item("gateways", _("Gateways"), Kind.GATEWAYS),
        Item("notifications", _("Notifications"), Kind.TEXT),
        Item("welcome-page", _("Welcome page"), Kind.TEXT),
        Item("last-error", _("Last error"), Kind.TEXT),
        Item("directories", _("Directories"), Kind.TEXT),
        Item("about", _("Versions"), Kind.TEXT),
        Item("ssl-only", _("SSL only"), Kind.SSL_ONLY),
        Item(
            "rediscover",
            _("Rediscover network"),
            Kind.ACTION,
            _("Drops the tunnel and connects again to the best gateway. Only while connected."),
            ((_("Rediscover"), ""),),
        ),
        Item(
            "resubmit-hip",
            _("Resubmit HIP"),
            Kind.ACTION,
            _("Sends the host information (HIP report) to the gateway again."),
            ((_("Resubmit"), ""),),
        ),
        Item(
            "client-log",
            _("GlobalProtect log level"),
            Kind.ACTION,
            _(
                "GlobalProtect's own logging (not ours). Only debug and dump are offered; "
                "there is no way back to a quieter level."
            ),
            tuple((level, level) for level in GP_LOG_LEVELS),
        ),
        Item(
            "collect-log",
            _("Support archive"),
            Kind.ACTION,
            _(
                "Saves GlobalProtect's logs in an archive for the help desk. It contains "
                "details of this computer."
            ),
            ((_("Save archive"), ""),),
        ),
        Item(
            "import-certificate",
            _("Import certificate"),
            Kind.CERTIFICATE,
            _("Imports a client certificate (.p12). Its passphrase is asked if needed."),
            ((_("Import"), ""),),
        ),
        Item(
            "remove-user",
            _("Remove saved credentials"),
            Kind.ACTION,
            _(
                "Clears GlobalProtect's saved username and password, and the password saved "
                "here for its portal. GlobalProtect also disconnects."
            ),
            ((_("Remove"), ""),),
        ),
    )


def _question(message: str, prompt: str, secret: bool) -> Question:
    return Question(message, prompt, secret)


class AdvancedModel:
    """The Advanced page: which item is shown, which were read, what to ask and run."""

    def __init__(self, client: GlobalProtect, keyring: PasswordKeyring) -> None:
        """Work on `client`; `keyring` holds the passwords Remove saved credentials clears."""
        self.client = client
        self.keyring = keyring
        self.items = advanced_items()
        self.current = self.items[0].id
        self.read_once: set[str] = set()

    def item(self, item_id: str) -> Item:
        """Return the item named `item_id`."""
        return next(item for item in self.items if item.id == item_id)

    @property
    def views(self) -> tuple[Item, ...]:
        """Return the information views (listed first)."""
        return tuple(item for item in self.items if item.is_information)

    @property
    def actions(self) -> tuple[Item, ...]:
        """Return the actions (listed after the views; SSL only is one, as in the TUI)."""
        return tuple(item for item in self.items if not item.is_information)

    def show(self, item_id: str) -> bool:
        """Make `item_id` the shown item; return True if it has data not read yet."""
        self.current = item_id
        if not self.item(item_id).reads or item_id in self.read_once:
            return False
        self.read_once.add(item_id)
        return True

    @property
    def can_refresh(self) -> bool:
        """Return True if the shown item has data (F5 reads it again)."""
        return self.item(self.current).reads

    # ------------------------------------------------------------ views

    def read(self, item_id: str) -> ViewRead:
        """Read view `item_id` (in a worker thread); an error becomes the shown text."""
        try:
            return when_free(lambda: self._read(item_id))
        except EXPECTED_ERRORS as error:
            return ViewRead(str(error), error=True)

    def _read(self, item_id: str) -> ViewRead:
        client = self.client
        if item_id == "host-state":
            report = client.host_state()
            if report is None or not report.report:
                return ViewRead(to_text(HostState(())))
            return ViewRead(nodes=report.report)
        if item_id == "gateways":
            gateways = client.manual_gateways()
            if not gateways:
                return ViewRead(to_text(GatewayList(())))
            labels = tuple(to_text(GatewayList((gateway,))) for gateway in gateways)
            return ViewRead(gateways=gateways, labels=labels)
        if item_id == "ssl-only":
            setting: SslOnlySetting = client.ssl_only()
            return ViewRead(
                to_text(setting),
                can_turn_on=setting.changeable and not setting.enabled,
                can_turn_off=setting.changeable and setting.enabled,
            )
        texts: dict[str, Callable[[], str]] = {
            "details": lambda: to_text(client.details()),
            "statistics": lambda: to_text(client.statistics()),
            "notifications": lambda: to_text(Notifications(client.notifications())),
            "welcome-page": lambda: to_text(WelcomePage(client.welcome_page())),
            "last-error": lambda: to_text(LastError(client.last_error())),
            "directories": lambda: to_text(client.directories()),
            "about": lambda: to_text(AboutReport(__version__, client.version())),
        }
        return ViewRead(texts[item_id]())

    # ------------------------------------------------------------ actions

    @staticmethod
    def check_certificate(path: str) -> str | None:
        """Return why the certificate cannot be imported from `path` (a message), or None."""
        if not path.strip():
            return _("Type the certificate file to import.")
        return None

    def request(self, item_id: str, value: str = "") -> ActionRequest:
        """Return what to ask and show for action `item_id` with `value`.

        `value` is the chosen log level, the gateway's name, ``"on"`` / ``"off"`` for SSL only,
        or the certificate's path.
        """
        if item_id == "gateways":
            return ActionRequest(
                item_id,
                value,
                Confirm("", _("Make {name} the preferred gateway?").format(name=value)),
                _("Setting the preferred gateway…"),
                reload=True,
            )
        if item_id == "ssl-only":
            question = _("Turn SSL only on?") if value == "on" else _("Turn SSL only off?")
            return ActionRequest(
                item_id, value, Confirm("", question), _("Changing SSL only…"), reload=True
            )
        asked: dict[str, tuple[str, str]] = {
            "rediscover": (
                _("Drop the tunnel and connect again?"),
                _("Rediscovering the network…"),
            ),
            "resubmit-hip": (_("Send the HIP report again?"), _("Sending the HIP report…")),
            "client-log": (
                _("Set GlobalProtect's log level to {level}?").format(level=value),
                _("Setting the log level…"),
            ),
            "collect-log": (_("Save a support archive?"), _("Saving the support archive…")),
            "import-certificate": (
                _("Import the certificate {path}?").format(path=value.strip()),
                _("Importing the certificate…"),
            ),
            "remove-user": (
                _("Clear the saved credentials and disconnect?"),
                _("Removing the saved credentials…"),
            ),
        }
        question, busy = asked[item_id]
        return ActionRequest(item_id, value, Confirm("", question), busy)

    def run(self, request: ActionRequest, host: DialogHost) -> Outcome:
        """Run `request` (in a worker thread); questions open dialogs on `host`."""
        try:
            done = when_free(lambda: self._run(request, host))
        except EXPECTED_ERRORS as error:
            return Outcome.failed(error)
        return Outcome(to_text(done))

    def _run(self, request: ActionRequest, host: DialogHost) -> ActionDone:
        client = self.client
        handler = dialog_challenge_handler(host, _question, Confirm)
        value = request.value
        runs: dict[str, Callable[[], ActionDone]] = {
            "gateways": lambda: prefer_gateway(client, value),
            "ssl-only": lambda: set_ssl_only(client, value == "on"),
            "rediscover": lambda: rediscover(
                client, TerminalAuth(DialogTerminal(host, _question)), handler
            ),
            "resubmit-hip": lambda: resubmit_hip(client),
            "client-log": lambda: set_client_log(client, value),
            "collect-log": lambda: collect_log(client),
            "import-certificate": lambda: import_certificate(client, value.strip(), handler),
            "remove-user": lambda: remove_saved_credentials(client, self.keyring, handler),
        }
        return runs[request.item]()


def node_label(node: InfoNode) -> str:
    """Return how a host-state node is shown: ``name: value``, or the name of a branch."""
    return node.name if node.value is None else f"{node.name}: {node.value}"
