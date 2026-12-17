# SPDX-License-Identifier: GPL-3.0-or-later
"""Widgets of the terminal app: screen frame (#50), portal field (#44), connection panel (#48)."""

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.suggester import SuggestFromList
from textual.widget import Widget
from textual.widgets import Button, Footer, Header, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from pardus_gp.i18n import _
from pardus_gp.models import ConnectionDetails, KnownPortal
from pardus_gp.output import duration_text, to_text
from pardus_gp.tui.utils import (
    FIELD_LABEL_WIDTH,
    FIELD_MAX_WIDTH,
    PANEL_TICK_SECONDS,
    PORTAL_LIST_ROWS,
    PORTAL_PLACEHOLDER,
)
from pardus_gp.utils import APP_COPYRIGHT


class CopyrightLine(Static):
    """The ``© TÜBİTAK BİLGEM`` line above the key footer (#42); a click opens About."""

    DEFAULT_CSS = """
    CopyrightLine {
        dock: bottom; margin-bottom: 1; width: 100%; height: 1; padding: 0 1;
        content-align: right middle; color: $text-muted;
    }
    """

    def __init__(self) -> None:
        """Show the copyright; the id ``copyright`` is what the app's click handler looks for."""
        super().__init__(APP_COPYRIGHT, id="copyright", markup=False)


def compact_footer() -> Footer:
    """Return the key footer in its compact style, so every key fits in 80 columns (#50)."""
    footer = Footer()
    footer.compact = True  # Textual 2.1.2's Footer takes no `compact` argument
    return footer


def page_frame(body: Iterable[Widget]) -> Iterable[Widget]:
    """Put `body` in the frame of every full screen: header, copyright line and footer (#50)."""
    yield Header()
    yield from body
    yield CopyrightLine()
    yield compact_footer()


class PageScreen(Screen[None]):
    """A full screen (not a dialog): its `compose_page` body inside `page_frame` (#50).

    Every full screen of the app derives from this, so each has the copyright line.
    """

    def compose(self) -> ComposeResult:
        """Build the frame around `compose_page`."""
        yield from page_frame(self.compose_page())

    def compose_page(self) -> ComposeResult:
        """Build the screen's own widgets (override)."""
        yield from ()


class PortalField(Vertical):
    """A text field for the portal with a ▼ button that lists the portals GlobalProtect knows.

    Any portal can be typed. Choosing a known one (click, or Down then Up/Down and Enter) fills
    the field and posts `PortalField.Chosen`; Escape closes the list without a change. The
    last-used portal is marked ``*``, as in ``pardus-gp portals``, and highlighted when the list
    opens. The text field keeps the id ``portal``.
    """

    DEFAULT_CSS = f"""
    PortalField {{ height: auto; width: auto; }}
    PortalField > Horizontal {{ height: auto; width: 100%; }}
    PortalField #portal {{ width: 1fr; }}
    PortalField #portal-toggle {{ min-width: 3; width: 3; height: 1; border: none; }}
    PortalField #portal-list {{ display: none; width: 100%; max-height: {PORTAL_LIST_ROWS + 2}; }}
    PortalField #portal-list.open {{ display: block; }}
    """

    class Chosen(Message):
        """A known portal was chosen from the list."""

        def __init__(self, portal: KnownPortal) -> None:
            """Carry the chosen portal."""
            super().__init__()
            self.portal = portal

    def __init__(self, *, id: str | None = None) -> None:
        """Start with no known portals; `set_known` fills the list."""
        super().__init__(id=id)
        self.known: tuple[KnownPortal, ...] = ()

    def compose(self) -> ComposeResult:
        """Build the field, the ▼ button and the (hidden) list."""
        with Horizontal():
            yield Input(placeholder=PORTAL_PLACEHOLDER, id="portal")
            toggle = Button("▼", id="portal-toggle", tooltip=_("Known portals"), disabled=True)
            toggle.can_focus = False  # clicking it must not take the focus from the open list
            yield toggle
        yield OptionList(id="portal-list", markup=False)

    @property
    def input(self) -> Input:
        """Return the text field."""
        return self.query_one("#portal", Input)

    @property
    def options(self) -> OptionList:
        """Return the list of known portals."""
        return self.query_one("#portal-list", OptionList)

    @property
    def is_open(self) -> bool:
        """Return True while the list is shown."""
        return self.options.has_class("open")

    def set_known(self, known: Sequence[KnownPortal]) -> None:
        """List `known` (completion too) and fill in the last-used one."""
        self.known = tuple(known)
        self.input.suggester = SuggestFromList(
            [portal.address for portal in self.known], case_sensitive=False
        )
        options = self.options
        options.clear_options()
        options.add_options([Option(to_text([portal])) for portal in self.known])
        self.query_one("#portal-toggle", Button).disabled = not self.known
        last = next((portal for portal in self.known if portal.is_last_used), None)
        if last is not None:
            self.input.value = last.address

    def open(self) -> None:
        """Show the list with the portal in the field (else the last-used one) highlighted."""
        if not self.known or self.is_open:
            return
        typed = self.input.value.strip().casefold()
        index = next(
            (i for i, portal in enumerate(self.known) if portal.address.casefold() == typed),
            next((i for i, portal in enumerate(self.known) if portal.is_last_used), 0),
        )
        options = self.options
        options.add_class("open")
        options.highlighted = index
        options.focus()

    def close(self) -> None:
        """Hide the list; the focus goes back to the text field."""
        if not self.is_open:
            return
        self.options.remove_class("open")
        self.input.focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """▼ opens or closes the list."""
        event.stop()
        if self.is_open:
            self.close()
        else:
            self.open()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        """Fill in the chosen portal and tell the app."""
        event.stop()
        portal = self.known[event.option_index]
        self.input.value = portal.address
        self.close()
        self.post_message(self.Chosen(portal))

    def on_key(self, event: events.Key) -> None:
        """Down in the field opens the list; Escape in the list closes it."""
        if event.key == "down" and self.input.has_focus and not self.is_open:
            event.stop()
            self.open()
        elif event.key == "escape" and self.is_open:
            event.stop()
            self.close()

    def on_descendant_blur(self, event: events.DescendantBlur) -> None:
        """Close the list when the focus leaves it (a click or Tab elsewhere)."""
        if event.widget is self.options and self.is_open:
            self.options.remove_class("open")


class ConnectionPanel(Vertical):
    """What the main screen shows instead of the login form while connected (#48).

    Portal, gateway, assigned address, the DNS servers and suffixes in use (#60, read-only) and
    since when the tunnel is up (with how long, counted on by `tick` without asking GlobalProtect
    again). Values are ``…`` while being read and ``-`` when GlobalProtect leaves them empty.
    """

    DEFAULT_CSS = f"""
    ConnectionPanel {{
        height: auto; width: 100%; max-width: {FIELD_LABEL_WIDTH + FIELD_MAX_WIDTH};
        border: round $success; padding: 0 1; margin-bottom: 1;
    }}
    ConnectionPanel > Horizontal {{ height: 1; }}
    ConnectionPanel Label {{ color: $text-muted; }}
    ConnectionPanel .value {{ width: 1fr; }}
    ConnectionPanel #panel-error {{ color: $error; display: none; }}
    """

    def __init__(self, *, id: str | None = None) -> None:
        """Start with every value unknown."""
        super().__init__(id=id)
        self.clock: Callable[[], datetime] = datetime.now  # tests set a fixed one
        self.since: datetime | None = None  # when the tunnel came up, once read
        self.loading = True  # the details are being read

    def compose(self) -> ComposeResult:
        """Build one label and value per row, and a (hidden) line for a failed read."""
        rows = (
            ("portal", _("Portal")),
            ("gateway", _("Gateway")),
            ("ip", _("Assigned address")),
            ("dns", _("DNS servers")),
            ("suffixes", _("DNS suffixes")),
            ("since", _("Connected since")),
        )
        width = max(len(label) for _row, label in rows) + 2  # the longest label, then a gap
        for row, label in rows:
            with Horizontal():
                yield Label(label).set_styles(width=width)
                yield Static("…", id=f"panel-{row}", classes="value", markup=False)
        yield Static("", id="panel-error", markup=False)

    def on_mount(self) -> None:
        """Count the time on every `PANEL_TICK_SECONDS`; the timer stops with the panel."""
        self.set_interval(PANEL_TICK_SECONDS, self.tick)

    def _set(self, row: str, value: str | None) -> None:
        # `query`, not `query_one`: a tick may come while the app is closing and the rows are gone
        for shown in self.query(f"#panel-{row}").results(Static):
            shown.update("-" if value is None else value)

    def show_loading(self, portal: str | None) -> None:
        """Show `portal` (if known) and ``…`` for the rest, while the details are read."""
        self.since = None
        self.loading = True
        self._set("portal", portal or "…")
        for row in ("gateway", "ip", "dns", "suffixes", "since"):
            self._set(row, "…")
        self.query_one("#panel-error", Static).display = False

    def show_details(self, portal: str | None, details: ConnectionDetails) -> None:
        """Show `details` of the connection to `portal`."""
        gateway = details.gateway_name
        if gateway and details.gateway_ip and details.gateway_ip != gateway:
            gateway = f"{gateway} ({details.gateway_ip})"
        self._set("portal", portal)
        self._set("gateway", gateway or details.gateway_ip)
        self._set("ip", details.assigned_ip)
        self._set("dns", ", ".join(details.dns_servers) or None)
        self._set("suffixes", ", ".join(details.dns_suffixes) or None)
        self.since = (
            None if details.uptime is None else self.clock() - timedelta(seconds=details.uptime)
        )
        self.loading = False
        self.query_one("#panel-error", Static).display = False
        self.tick()

    def show_error(self, message: str) -> None:
        """Say why the details could not be read; the values read are shown as unknown."""
        error = self.query_one("#panel-error", Static)
        error.update(message)
        error.display = True
        self.loading = False
        for row in ("gateway", "ip", "dns", "suffixes"):
            self._set(row, None)
        self.tick()

    def tick(self) -> None:
        """Count the time since the tunnel came up on (called every second)."""
        if self.since is None:
            if not self.loading:
                self._set("since", None)
            return
        now = self.clock()
        seconds = max(0, int((now - self.since).total_seconds()))
        pattern = "%H:%M" if self.since.date() == now.date() else "%Y-%m-%d %H:%M"
        self._set("since", f"{self.since.strftime(pattern)} ({duration_text(seconds)})")
