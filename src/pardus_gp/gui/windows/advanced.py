# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app's Advanced page (#53): a list of items on the left, the chosen one beside it.

What each item shows and does is decided in `pardus_gp.gui.advanced`; this page draws it and
passes on what the person does: `on_read(item)` to read a view, `on_action(request)` to ask and
run an action.
"""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402 - after require_version

from pardus_gp.gui.advanced import (  # noqa: E402
    ActionRequest,
    AdvancedModel,
    Item,
    Kind,
    ViewRead,
    node_label,
)
from pardus_gp.gui.windows import compat  # noqa: E402
from pardus_gp.i18n import _  # noqa: E402
from pardus_gp.models import InfoNode  # noqa: E402

SIDEBAR_WIDTH = 230


def scrolled(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """Return `child` in a vertically scrolling area that takes the room left."""
    return Gtk.ScrolledWindow(child=child, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


class Pane:
    """One item's side of the page: title, what it says, its buttons."""

    def __init__(self, page: "AdvancedPage", item: Item) -> None:
        """Build the pane for `item`."""
        self.page = page
        self.item = item
        self.box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=12,
            margin_start=18,
            margin_end=18,
        )
        self.box.append(Gtk.Label(label=item.title, xalign=0, css_classes=["title-2"]))
        if item.help:
            self.box.append(
                Gtk.Label(label=item.help, xalign=0, wrap=True, css_classes=["dim-label"])
            )
        self.buttons = Gtk.Box(spacing=12)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        self.box.append(self.content)
        self.box.append(self.buttons)
        if item.reads:
            refresh = Gtk.Button(label=_("Refresh"))
            refresh.connect("clicked", lambda _button: page.on_read(item.id))
            self.buttons.append(refresh)

    def button(self, label: str, on_click: Callable[[], None], style: str) -> Gtk.Button:
        """Add a button before Refresh."""
        button = Gtk.Button(label=label, css_classes=[style])
        button.connect("clicked", lambda _button: on_click())
        self.buttons.prepend(button)
        return button

    def loading(self) -> None:
        """Say the view is being read."""
        self.show(ViewRead(_("Loading…")))

    def show(self, read: ViewRead) -> None:
        """Show what was read (views override this)."""

    def clear(self) -> None:
        """Remove what the last read showed."""
        child = self.content.get_first_child()
        while child is not None:
            self.content.remove(child)
            child = self.content.get_first_child()

    def text(self, read: ViewRead, *, scroll: bool) -> None:
        """Show `read.text` (selectable; an error in red)."""
        label = Gtk.Label(
            label=read.text, xalign=0, yalign=0, selectable=True, wrap=True, vexpand=scroll
        )
        label.add_css_class("error" if read.error else "monospace")
        if scroll:
            self.content.append(scrolled(label))
        else:
            self.content.append(label)


class TextPane(Pane):
    """A read-only view: text."""

    def show(self, read: ViewRead) -> None:
        """Show the text."""
        self.clear()
        self.text(read, scroll=True)


class TreePane(Pane):
    """The host state: branches open and close."""

    def show(self, read: ViewRead) -> None:
        """Show the tree, or why there is none."""
        self.clear()
        if not read.nodes:
            self.text(read, scroll=True)
            return
        group = Adw.PreferencesGroup()
        for node in read.nodes:
            group.add(self._row(node))
        self.content.append(scrolled(group))

    def _row(self, node: InfoNode) -> Gtk.Widget:
        if not node.children:
            row = Adw.ActionRow(title=node.name, subtitle=node.value or "")
            row.set_subtitle_selectable(True)
            return row
        branch = Adw.ExpanderRow(title=node_label(node))
        for child in node.children:
            branch.add_row(self._row(child))
        return branch


class GatewaysPane(Pane):
    """The manual gateways, each with Make preferred."""

    def show(self, read: ViewRead) -> None:
        """Show one row per gateway, or why there is none."""
        self.clear()
        if not read.gateways:
            self.text(read, scroll=False)
            return
        group = Adw.PreferencesGroup()
        for gateway, label in zip(read.gateways, read.labels, strict=True):
            row = Adw.ActionRow(title=label)
            prefer = Gtk.Button(label=_("Make preferred"), valign=Gtk.Align.CENTER)
            prefer.connect(
                "clicked",
                lambda _button, name=gateway.name: self.page.act(self.item.id, name),
            )
            row.add_suffix(prefer)
            row.set_activatable_widget(prefer)  # Enter or a click on the row is Make preferred
            group.add(row)
        self.content.append(group)


class SslOnlyPane(Pane):
    """The SSL-only setting, turned on or off if the portal allows it."""

    def __init__(self, page: "AdvancedPage", item: Item) -> None:
        """Build the pane with Turn on and Turn off (off until the setting is read)."""
        super().__init__(page, item)
        self.box.insert_child_after(
            Gtk.Label(
                label=_("SSL only: the tunnel uses SSL and never IPsec."),
                xalign=0,
                wrap=True,
                css_classes=["dim-label"],
            ),
            self.box.get_first_child(),
        )
        self.turn_off = self.button(_("Turn off"), lambda: page.act(item.id, "off"), "flat")
        self.turn_on = self.button(_("Turn on"), lambda: page.act(item.id, "on"), "flat")

    def show(self, read: ViewRead) -> None:
        """Show the setting; only the change it allows can be pressed."""
        self.clear()
        self.text(read, scroll=False)
        self.turn_on.set_sensitive(read.can_turn_on)
        self.turn_off.set_sensitive(read.can_turn_off)


class ActionPane(Pane):
    """An action: what it does, and one button per choice. Each asks before it runs."""

    def __init__(self, page: "AdvancedPage", item: Item) -> None:
        """Build one button per choice (Remove in red)."""
        super().__init__(page, item)
        style = "destructive-action" if item.id == "remove-user" else "suggested-action"
        for label, value in reversed(item.choices):
            self.button(label, self._chooser(value), style)

    def _chooser(self, value: str) -> Callable[[], None]:
        return lambda: self.choose(value)

    def choose(self, value: str) -> None:
        """Ask, then run the action with `value`."""
        self.page.act(self.item.id, value)


class CertificatePane(ActionPane):
    """Import a client certificate from a file, typed or chosen."""

    def __init__(self, page: "AdvancedPage", item: Item) -> None:
        """Add the file row with Browse… above the button."""
        super().__init__(page, item)
        self.path = Adw.EntryRow(title=_("Certificate file"))
        browse = Gtk.Button(
            icon_name="document-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Browse…"),
            css_classes=["flat"],
        )
        browse.connect("clicked", lambda _button: self.browse())
        self.path.add_suffix(browse)
        group = Adw.PreferencesGroup()
        group.add(self.path)
        self.content.append(group)

    def browse(self) -> None:
        """Choose the file in a file dialog."""
        compat.choose_file(
            self.page.parent(),
            _("Choose a certificate"),
            ("*.p12", "*.pfx"),
            self.path.set_text,
        )

    def choose(self, value: str) -> None:
        """Check the file field, then ask and import."""
        path = self.path.get_text()
        problem = self.page.model.check_certificate(path)
        if problem is not None:
            self.page.on_problem(problem)
            self.path.grab_focus()
            return
        self.page.act(self.item.id, path)


PANES: dict[Kind, type[Pane]] = {
    Kind.TEXT: TextPane,
    Kind.TREE: TreePane,
    Kind.GATEWAYS: GatewaysPane,
    Kind.SSL_ONLY: SslOnlyPane,
    Kind.ACTION: ActionPane,
    Kind.CERTIFICATE: CertificatePane,
}


class AdvancedPage:
    """The Advanced page: the item list and the chosen item's pane."""

    def __init__(
        self,
        model: AdvancedModel,
        *,
        parent: Callable[[], Gtk.Window | None],
        on_read: Callable[[str], None],
        on_action: Callable[[ActionRequest], None],
        on_problem: Callable[[str], None],
    ) -> None:
        """Build the page for `model`; the callbacks run the app's side."""
        self.model = model
        self.parent = parent
        self.on_read = on_read
        self.on_action = on_action
        self.on_problem = on_problem
        self.panes = {item.id: PANES[item.kind](self, item) for item in model.items}

        self.stack = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        for item_id, pane in self.panes.items():
            self.stack.add_named(pane.box, item_id)

        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.list.set_header_func(self._header)
        for item in (*model.views, *model.actions):
            row = Gtk.ListBoxRow(name=item.id)
            row.set_child(
                Gtk.Label(label=item.title, xalign=0, margin_start=6, margin_top=4, margin_bottom=4)
            )
            self.list.append(row)
        self.list.connect("row-selected", self._selected)
        self.list.connect("row-activated", lambda _list, _row: self._enter())
        sidebar = Gtk.ScrolledWindow(
            child=self.list,
            width_request=SIDEBAR_WIDTH,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
        )

        self.widget = Gtk.Box()
        self.widget.append(sidebar)
        self.widget.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.widget.append(self.stack)

    def _header(self, row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None) -> None:
        """Put "Information" above the first view and "Actions" above the first action."""
        first_action = self.model.actions[0].id
        title = None
        if before is None:
            title = _("Information")
        elif row.get_name() == first_action:
            title = _("Actions")
        if title is None:
            row.set_header(None)
            return
        row.set_header(
            Gtk.Label(
                label=title,
                xalign=0,
                margin_start=12,
                margin_top=12,
                margin_bottom=6,
                css_classes=["heading", "dim-label"],
            )
        )

    def _selected(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        item_id = row.get_name()
        self.stack.set_visible_child_name(item_id)
        if self.model.show(item_id):
            self.on_read(item_id)

    def _enter(self) -> None:
        """Enter on an item moves the focus into it (its first button or field)."""
        shown = self.stack.get_visible_child()
        if shown is not None:
            shown.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def open(self) -> None:
        """Show the item last chosen (the first view at first) and focus the list."""
        for row_index in range(len(self.model.items)):
            row = self.list.get_row_at_index(row_index)
            if row is not None and row.get_name() == self.model.current:
                self.list.select_row(row)
                row.grab_focus()
                break
        if self.model.show(self.model.current):
            self.on_read(self.model.current)

    def loading(self, item_id: str) -> None:
        """Say `item_id` is being read."""
        self.panes[item_id].loading()

    def show(self, item_id: str, read: ViewRead) -> None:
        """Show what was read for `item_id`."""
        self.panes[item_id].show(read)

    def act(self, item_id: str, value: str) -> None:
        """Ask, then run action `item_id` with `value` (the app does both)."""
        self.on_action(self.model.request(item_id, value))
