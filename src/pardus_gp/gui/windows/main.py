# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop app's main window (#51): header bar with a menu, the main page, copyright line.

The main page mirrors the terminal app's main screen: status line, login rows, one Connect
button. While GlobalProtect or our own action is busy, a spinner page covers it.
"""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402 - after require_version

from pardus_gp.gui.model import MainModel  # noqa: E402
from pardus_gp.gui.utils import (  # noqa: E402
    APP_ICON,
    CONTENT_MAX_WIDTH,
    STATE_STYLES,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
)
from pardus_gp.i18n import _  # noqa: E402
from pardus_gp.utils import APP_COPYRIGHT, APP_NAME  # noqa: E402

MAIN_PAGE = "main"
BUSY_PAGE = "busy"


def _menu() -> Gio.Menu:
    """Return the ☰ menu: shortcuts and About, then Quit."""
    menu = Gio.Menu()
    help_section = Gio.Menu()
    help_section.append(_("Keyboard Shortcuts"), "app.shortcuts")
    help_section.append(_("About {app}").format(app=APP_NAME), "app.about")
    menu.append_section(None, help_section)
    quit_section = Gio.Menu()
    quit_section.append(_("Quit"), "app.quit")
    menu.append_section(None, quit_section)
    return menu


class MainWindow:
    """The one window of the app; `refresh` makes it show what the model says."""

    def __init__(
        self,
        application: Adw.Application,
        model: MainModel,
        *,
        on_connect: Callable[[], None],
        on_about: Callable[[], None],
        on_close: Callable[[], bool],
    ) -> None:
        """Build the window for `model`; the callbacks run the app's actions.

        `on_close()` decides whether a close request goes ahead (it asks first).
        """
        self.model = model
        self.on_connect = on_connect
        self.window = Adw.ApplicationWindow(
            application=application,
            title=APP_NAME,
            icon_name=APP_ICON,
            default_width=WINDOW_WIDTH,
            default_height=WINDOW_HEIGHT,
        )
        self.window.connect("close-request", lambda _window: not on_close())
        self.toasts = Adw.ToastOverlay()
        self.window.set_content(self.toasts)

        view = Adw.ToolbarView()
        self.toasts.set_child(view)
        header = Adw.HeaderBar()
        header.pack_end(
            Gtk.MenuButton(
                icon_name="open-menu-symbolic", menu_model=_menu(), tooltip_text=_("Main Menu")
            )
        )
        view.add_top_bar(header)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._main_page(), MAIN_PAGE)
        self.stack.add_named(self._busy_page(), BUSY_PAGE)
        view.set_content(self.stack)
        view.add_bottom_bar(self._copyright(on_about))

    # ------------------------------------------------------------ building

    def _main_page(self) -> Gtk.Widget:
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=24,
            margin_bottom=24,
            margin_start=12,
            margin_end=12,
        )
        self.status = Gtk.Label(xalign=0, wrap=True, css_classes=["title-3"])
        box.append(self.status)

        self.form = Adw.PreferencesGroup()
        self.portal = Adw.EntryRow(title=_("Portal"))
        self.portal.add_suffix(self._portal_list())
        self.portal.connect("changed", self._portal_changed)
        self.portal.connect("entry-activated", lambda _row: self.on_connect())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._portal_key)
        self.portal.add_controller(keys)
        self.form.add(self.portal)
        self.username = Adw.EntryRow(title=_("Username"))
        self.username.connect("entry-activated", lambda _row: self.on_connect())
        self.form.add(self.username)
        self.remember = Adw.SwitchRow(title=_("Remember password"))
        self.form.add(self.remember)
        box.append(self.form)

        self.action = Gtk.Button(
            label=_("Connect"), halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"]
        )
        self.action.connect("clicked", lambda _button: self.on_connect())
        box.append(self.action)

        clamp = Adw.Clamp(maximum_size=CONTENT_MAX_WIDTH, child=box)
        return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)

    def _portal_list(self) -> Gtk.MenuButton:
        """Return the ▼ button with the list of known portals."""
        self.portals = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.portals.add_css_class("navigation-sidebar")
        self.portals.connect("row-activated", self._portal_chosen)
        popover = Gtk.Popover(child=self.portals)
        self.portal_button = Gtk.MenuButton(
            icon_name="pan-down-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Known portals"),
            popover=popover,
            css_classes=["flat"],
        )
        return self.portal_button

    def _busy_page(self) -> Gtk.Widget:
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        box.append(Adw.Spinner(width_request=48, height_request=48))
        self.busy_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.busy_label.add_css_class("title-4")
        box.append(self.busy_label)
        return box

    @staticmethod
    def _copyright(on_about: Callable[[], None]) -> Gtk.Widget:
        """Return the copyright line; a click on it opens About (#42)."""
        label = Gtk.Label(
            label=APP_COPYRIGHT,
            halign=Gtk.Align.END,
            margin_top=6,
            margin_bottom=6,
            margin_start=12,
            margin_end=12,
            css_classes=["dim-label", "caption"],
            tooltip_text=_("About {app}").format(app=APP_NAME),
        )
        label.set_cursor(Gdk.Cursor.new_from_name("pointer"))
        click = Gtk.GestureClick()
        click.connect("released", lambda *_args: on_about())
        label.add_controller(click)
        return label

    # ------------------------------------------------------------ portals

    def fill_portals(self) -> None:
        """List the model's known portals and fill in the last used one with its username."""
        child = self.portals.get_first_child()
        while child is not None:
            self.portals.remove(child)
            child = self.portals.get_first_child()
        for choice in self.model.portal_choices:
            label = Gtk.Label(label=choice.label, xalign=0)
            if choice.last_used:
                label.add_css_class("heading")
            self.portals.append(label)
        self.portal_button.set_sensitive(bool(self.model.known))
        last = self.model.last_used
        if last is not None:
            self.portal.set_text(last.address)
            self.username.set_text(last.username or "")

    def _portal_chosen(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        portal = self.model.known[row.get_index()]
        self.portal.set_text(portal.address)
        self.username.set_text(portal.username or "")
        popover = self.portal_button.get_popover()
        if popover is not None:
            popover.popdown()
        self.username.grab_focus()

    def _portal_changed(self, _row: Adw.EntryRow) -> None:
        """Fill in the remembered username of a known portal, if the field is empty."""
        username = self.model.username_for(self.portal.get_text())
        if username and not self.username.get_text():
            self.username.set_text(username)

    def _portal_key(
        self, _keys: Gtk.EventControllerKey, keyval: int, _code: int, _state: Gdk.ModifierType
    ) -> bool:
        """Down in the portal field opens the list of known portals (as in the TUI, #44)."""
        if keyval == Gdk.KEY_Down and self.model.known:
            self.portal_button.popup()
            return True
        return False

    # ------------------------------------------------------------ state

    @property
    def portal_text(self) -> str:
        """Return the portal typed or chosen."""
        return self.portal.get_text()

    @property
    def username_text(self) -> str:
        """Return the username typed."""
        return self.username.get_text()

    @property
    def remember_password(self) -> bool:
        """Return whether Remember password is on."""
        return self.remember.get_active()

    def refresh(self) -> None:
        """Show the model's status, button and busy notice."""
        model = self.model
        self.status.set_label(model.status_line)
        for style in set(STATE_STYLES.values()):
            self.status.remove_css_class(style)
        if model.status_style is not None:
            self.status.add_css_class(model.status_style)
        self.action.set_sensitive(model.can_connect)
        busy = model.busy_text
        if busy is None:
            self.stack.set_visible_child_name(MAIN_PAGE)
        else:
            self.busy_label.set_label(busy)
            self.stack.set_visible_child_name(BUSY_PAGE)

    def focus_portal(self) -> None:
        """Put the cursor in the portal field."""
        self.portal.grab_focus()

    def toast(self, message: str) -> None:
        """Show `message` briefly over the window."""
        toast = Adw.Toast(title=message)
        toast.set_use_markup(False)  # error texts may hold < or &
        self.toasts.add_toast(toast)
