# SPDX-License-Identifier: GPL-3.0-or-later
"""The Settings screen (F6, #39): language, theme and notifications, saved at once (todo.md §12).

The theme applies live; the language the next time the app starts, so the screen offers a
restart. Notifications are the status-change pop-ups.
"""

import logging
from typing import TYPE_CHECKING, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Label, Select, Static, Switch

from pardus_gp.i18n import _
from pardus_gp.settings import save_settings, settings_path
from pardus_gp.utils import LANGUAGE_NAMES, LOGGER_NAME, SETTING_SYSTEM, SUPPORTED_LANGUAGES

if TYPE_CHECKING:
    from pardus_gp.tui.app import PardusGPApp

logger = logging.getLogger(LOGGER_NAME)


class SettingsScreen(Screen[None]):
    """Pardus GP Client's own settings. Every change is saved at once; Escape goes back."""

    CSS = """
    SettingsScreen #settings { padding: 1 2; height: auto; }
    SettingsScreen .setting { height: auto; margin-bottom: 1; }
    SettingsScreen .setting Label { width: 16; padding-top: 1; }
    SettingsScreen Select { width: 30; }
    SettingsScreen .hint { color: $text-muted; padding: 1 0 0 2; width: 1fr; }
    SettingsScreen #settings-file { color: $text-muted; margin-top: 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", _("Back")),
        Binding("f6", "back", _("Back"), show=False),
    ]

    @property
    def gp_app(self) -> "PardusGPApp":
        """Return the app."""
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        """Build one row per setting."""
        settings = self.gp_app.settings
        languages = [(_("System default"), SETTING_SYSTEM)]
        languages += [(LANGUAGE_NAMES[code], code) for code in SUPPORTED_LANGUAGES]
        themes = [(_("System"), SETTING_SYSTEM), (_("Light"), "light"), (_("Dark"), "dark")]
        yield Header()
        with Vertical(id="settings"):
            with Horizontal(classes="setting"):
                yield Label(_("Language"))
                yield Select(languages, value=settings.language, allow_blank=False, id="language")
                yield Static(_("Used from the next start."), classes="hint")
            with Horizontal(classes="setting"):
                yield Label(_("Theme"))
                yield Select(themes, value=self.gp_app.theme_choice, allow_blank=False, id="theme")
                yield Static(_("System follows the desktop's dark or light mode."), classes="hint")
            with Horizontal(classes="setting"):
                yield Label(_("Notifications"))
                yield Switch(value=settings.notifications_enabled, id="notifications")
                yield Static(_("A pop-up when the connection changes."), classes="hint")
            yield Static(
                _("Saved in {path}").format(path=settings_path()), id="settings-file", markup=False
            )
        yield Footer()

    def on_mount(self) -> None:
        """Start on the first setting."""
        self.query_one("#language", Select).focus()

    def action_back(self) -> None:
        """Go back to the main screen."""
        self.dismiss()

    def _save(self, name: str, value: str) -> bool:
        """Save setting `name`; say why if it cannot be saved. Return True when saved."""
        app = self.gp_app
        changed = app.settings.with_value(name, value)
        if changed == app.settings:
            return False
        try:
            save_settings(changed)
        except OSError as error:
            logger.warning("settings not saved: %s", error)
            app.notify(
                _("Settings not saved: {reason}").format(reason=error.strerror or error),
                severity="error",
            )
            return False
        app.settings = changed
        logger.info("setting changed: %s = %s", name, value)
        return True

    def on_select_changed(self, event: Select.Changed) -> None:
        """Save a language or theme; apply the theme now, offer a restart for the language."""
        event.stop()
        value = str(event.value)
        if event.select.id == "theme":
            if value != self.gp_app.theme_choice:
                self.gp_app.set_theme_choice(value)
                self._save("theme", value)
            return
        if self._save("language", value):
            self.gp_app.offer_restart()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        """Save the notifications setting."""
        event.stop()
        self._save("notifications", "on" if event.value else "off")
