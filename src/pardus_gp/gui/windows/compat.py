# SPDX-License-Identifier: GPL-3.0-or-later
"""Widgets that differ between libadwaita versions (todo.md §14).

Pardus 25 (Debian 13) has libadwaita 1.7; Pardus 23 (Debian 12) has 1.2 with GTK 4.8. Each
helper uses the newer widget when this libadwaita has it, else the 1.2 one, so the rest of the
window code is written once.
"""

from collections.abc import Callable, Sequence
from xml.sax.saxutils import quoteattr

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402 - after require_version

Responded = Callable[[str], None]
# File choosers of GTK < 4.10 must be kept alive while they are open.
_open_choosers: set[Gtk.FileChooserNative] = set()


def toolbar(header: Gtk.Widget, content: Gtk.Widget, bottom: Gtk.Widget) -> Gtk.Widget:
    """Return `header` above `content` above `bottom` (`Adw.ToolbarView` from 1.4)."""
    if hasattr(Adw, "ToolbarView"):
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(header)
        view.add_bottom_bar(bottom)
        return view
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    content.set_vexpand(True)
    for child in (header, content, bottom):
        box.append(child)
    return box


class SwitchRow:
    """A row with a title and a switch (`Adw.SwitchRow` from 1.4)."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        """Build the row titled `title`; `widget` goes into the list."""
        if hasattr(Adw, "SwitchRow"):
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            self.widget: Gtk.Widget = row
            self._switch: Adw.SwitchRow | Gtk.Switch = row
            return
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        action_row = Adw.ActionRow(title=title, subtitle=subtitle, activatable_widget=switch)
        action_row.add_suffix(switch)
        self.widget = action_row
        self._switch = switch

    def get_active(self) -> bool:
        """Return True if the switch is on."""
        return self._switch.get_active()

    def set_active(self, on: bool) -> None:
        """Turn the switch on or off."""
        self._switch.set_active(on)

    def on_toggled(self, toggled: Callable[[bool], None]) -> None:
        """Call `toggled` with the new value when the switch changes."""
        self._switch.connect("notify::active", lambda switch, _spec: toggled(switch.get_active()))


def spinner() -> Gtk.Widget:
    """Return a large spinning indicator (`Adw.Spinner` from 1.6)."""
    if hasattr(Adw, "Spinner"):
        return Adw.Spinner(width_request=48, height_request=48)
    return Gtk.Spinner(spinning=True, width_request=48, height_request=48)


def toast(message: str) -> Adw.Toast:
    """Return a toast showing `message` as plain text (error texts may hold < or &)."""
    if hasattr(Adw.Toast, "set_use_markup"):  # 1.4
        shown = Adw.Toast(title=message)
        shown.set_use_markup(False)
        return shown
    return Adw.Toast(title=GLib.markup_escape_text(message))


def alert(
    parent: Gtk.Widget | None,
    heading: str,
    body: str,
    responses: list[tuple[str, str]],
    *,
    default: str,
    close: str,
    suggested: str | None = None,
    extra: Gtk.Widget | None = None,
    on_response: Responded,
) -> None:
    """Ask `heading` / `body` with `responses` (id, label); `on_response` gets the chosen id.

    `default` answers Enter, `close` is given for Escape; `extra` goes under the text and gets
    the focus. `Adw.AlertDialog` from 1.5, else `Adw.MessageDialog`.
    """

    def setup(dialog: Adw.AlertDialog | Adw.MessageDialog) -> None:
        for response, label in responses:
            dialog.add_response(response, label)
        if suggested is not None:
            dialog.set_response_appearance(suggested, Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response(default)
        dialog.set_close_response(close)
        if extra is not None:
            dialog.set_extra_child(extra)
        dialog.connect("response", lambda _dialog, response: on_response(response))

    if hasattr(Adw, "AlertDialog"):
        modern = Adw.AlertDialog(heading=heading, body=body)
        setup(modern)
        modern.present(parent)
        if extra is not None:
            modern.set_focus(extra)
        return
    window = parent.get_root() if parent is not None else None
    old = Adw.MessageDialog(
        heading=heading,
        body=body,
        modal=True,
        transient_for=window if isinstance(window, Gtk.Window) else None,
    )
    setup(old)
    old.present()
    if extra is not None:
        extra.grab_focus()


def shortcuts_window(
    parent: Gtk.Window | None, title: str, rows: Sequence[tuple[str, str]]
) -> Gtk.Window:
    """Return a keyboard-shortcuts window: `rows` of (accelerator, title) under `title`.

    Built from a Builder description: adding shortcuts in code needs GTK 4.14.
    """
    shortcuts = "".join(
        '<child><object class="GtkShortcutsShortcut">'
        f'<property name="accelerator">{quoteattr(keys)[1:-1]}</property>'
        f'<property name="title">{quoteattr(name)[1:-1]}</property></object></child>'
        for keys, name in rows
    )
    builder = Gtk.Builder.new_from_string(
        '<interface><object class="GtkShortcutsWindow" id="window">'
        '<property name="modal">True</property>'
        '<child><object class="GtkShortcutsSection"><property name="section-name">main'
        '</property><child><object class="GtkShortcutsGroup">'
        f'<property name="title">{quoteattr(title)[1:-1]}</property>{shortcuts}'
        "</object></child></object></child></object></interface>",
        -1,
    )
    window = builder.get_object("window")
    if not isinstance(window, Gtk.Window):  # cannot happen: the description makes one
        raise TypeError("no shortcuts window")
    window.set_transient_for(parent)
    return window


def about(
    parent: Gtk.Window | None,
    *,
    name: str,
    icon: str,
    version: str,
    comments: str,
    copyright_line: str,
) -> None:
    """Show the About dialog (`Adw.AboutDialog` from 1.5, else `Adw.AboutWindow`)."""
    if hasattr(Adw, "AboutDialog"):
        Adw.AboutDialog(
            application_name=name,
            application_icon=icon,
            version=version,
            comments=comments,
            copyright=copyright_line,
            license_type=Gtk.License.GPL_3_0,
        ).present(parent)
        return
    Adw.AboutWindow(
        application_name=name,
        application_icon=icon,
        version=version,
        comments=comments,
        copyright=copyright_line,
        license_type=Gtk.License.GPL_3_0,
        modal=True,
        transient_for=parent,
    ).present()


def choose_file(
    parent: Gtk.Window | None,
    title: str,
    patterns: tuple[str, ...],
    on_chosen: Callable[[str], None],
) -> None:
    """Let the person choose a file matching `patterns`; `on_chosen` gets its path.

    `Gtk.FileDialog` from GTK 4.10, else `Gtk.FileChooserNative`. Cancel calls nothing.
    """
    matching = Gtk.FileFilter(name=title)
    for pattern in patterns:
        matching.add_pattern(pattern)
    if hasattr(Gtk, "FileDialog"):
        dialog = Gtk.FileDialog(title=title, modal=True)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(matching)
        dialog.set_filters(filters)

        def opened(_dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                chosen = dialog.open_finish(result)
            except GLib.Error:  # cancelled
                return
            path = None if chosen is None else chosen.get_path()
            if path:
                on_chosen(path)

        dialog.open(parent, None, opened)
        return
    chooser = Gtk.FileChooserNative(
        title=title, transient_for=parent, action=Gtk.FileChooserAction.OPEN, modal=True
    )
    chooser.add_filter(matching)

    def responded(_chooser: Gtk.FileChooserNative, response: int) -> None:
        _open_choosers.discard(chooser)
        chosen = chooser.get_file()
        path = None if chosen is None else chosen.get_path()
        if response == Gtk.ResponseType.ACCEPT and path:
            on_chosen(path)

    chooser.connect("response", responded)
    _open_choosers.add(chooser)
    chooser.show()
