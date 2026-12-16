# SPDX-License-Identifier: GPL-3.0-or-later
"""The Settings page (#54): language, theme and notifications, each saved at once.

A page inside the window, like Advanced (← or Escape goes back). What it shows and does is
decided in `pardus_gp.gui.settings`; this module only builds the rows and hands each change over.
"""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402 - after require_version

from pardus_gp.gui.settings import Saved, SettingsModel  # noqa: E402
from pardus_gp.gui.windows import compat  # noqa: E402
from pardus_gp.i18n import _  # noqa: E402


def _combo(title: str, subtitle: str, labels: list[str], selected: int) -> Adw.ComboRow:
    """Return a row choosing one of `labels`, with `selected` chosen."""
    row = Adw.ComboRow(title=title, subtitle=subtitle, model=Gtk.StringList.new(labels))
    row.set_selected(selected)
    return row


class SettingsPage:
    """Pardus GP Client's own settings, as a page of the main window.

    `on_theme` is called after the theme changed (apply it), `on_saved` with each change's
    `Saved` (offer a restart, say why it was not saved).
    """

    def __init__(
        self,
        model: SettingsModel,
        *,
        on_theme: Callable[[], None],
        on_saved: Callable[[Saved], None],
    ) -> None:
        """Build the rows from `model`."""
        self.model = model
        self.on_theme = on_theme
        self.on_saved = on_saved
        self.language = _combo(
            _("Language"),
            model.language_hint(),
            [label for label, _value in model.languages],
            model.language_index,
        )
        self.theme = _combo(
            _("Theme"),
            model.theme_hint(),
            [label for label, _value in model.themes],
            model.theme_index,
        )
        self.notifications = compat.SwitchRow(_("Notifications"), model.notifications_hint())
        self.notifications.set_active(model.notifications)

        # Under --lang the note goes with the rows, where it can wrap.
        group = Adw.PreferencesGroup(description=GLib.markup_escape_text(model.held_note() or ""))
        for row in (self.language, self.theme, self.notifications.widget):
            group.add(row)
        group.add(
            Gtk.Label(
                label=model.file_line(),
                xalign=0,
                wrap=True,
                selectable=True,
                margin_top=12,
                css_classes=["dim-label", "caption"],
            )
        )
        self.page = Adw.PreferencesPage()
        self.page.add(group)

        # Connected last: setting the starting values above must not save anything.
        self.language.connect("notify::selected", self._language)
        self.theme.connect("notify::selected", self._theme)
        self.notifications.on_toggled(lambda on: self.on_saved(self.model.set_notifications(on)))

    @property
    def widget(self) -> Gtk.Widget:
        """Return the page, for the window's stack."""
        return self.page

    def open(self) -> None:
        """Put the focus on the first row (the page has just come in)."""
        self.language.grab_focus()

    def _language(self, row: Adw.ComboRow, _spec: object) -> None:
        self.on_saved(self.model.choose_language(row.get_selected()))

    def _theme(self, row: Adw.ComboRow, _spec: object) -> None:
        saved = self.model.choose_theme(row.get_selected())
        self.on_theme()
        self.on_saved(saved)
