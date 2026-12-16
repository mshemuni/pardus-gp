# SPDX-License-Identifier: GPL-3.0-or-later
"""What the GUI's Settings dialog shows and does (#54), without GTK; mirrors the TUI's (#39).

Language, theme and notifications, each saved at once to ``settings.ini``. The theme applies
live; a new language is used from the next start, so the app offers a restart, except under
``--lang``, which holds this run: then it is only saved and the dialog says so.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pardus_gp.appearance import resolve_theme
from pardus_gp.gui.model import Confirm, MainModel
from pardus_gp.i18n import _
from pardus_gp.settings import Settings, save_settings, settings_path
from pardus_gp.utils import (
    APP_NAME,
    LANGUAGE_NAMES,
    LOGGER_NAME,
    ON_OFF,
    SETTING_SYSTEM,
    SUPPORTED_LANGUAGES,
    THEME_DARK,
    THEME_LIGHT,
)

logger = logging.getLogger(f"{LOGGER_NAME}.gui")

Saver = Callable[[Settings], Path]
NOTIFICATIONS_ON = next(name for name, on in ON_OFF.items() if on)
NOTIFICATIONS_OFF = next(name for name, on in ON_OFF.items() if not on)


@dataclass(frozen=True)
class Saved:
    """What a change ended with.

    Attributes:
        saved: the file was written (False also when nothing changed).
        problem: why it was not saved, for the person; None if it was or nothing changed.
        restart: offer to start again (a new language without ``--lang``).
        note: a line for the person (a new language under ``--lang``), else None.

    """

    saved: bool = False
    problem: str | None = None
    restart: bool = False
    note: str | None = None


def language_choices() -> list[tuple[str, str]]:
    """Return (label, value) of each language: System default, then each in its own language."""
    return [
        (_("System default"), SETTING_SYSTEM),
        *((LANGUAGE_NAMES[code], code) for code in SUPPORTED_LANGUAGES),
    ]


def theme_choices() -> list[tuple[str, str]]:
    """Return (label, value) of each theme."""
    return [(_("System"), SETTING_SYSTEM), (_("Light"), THEME_LIGHT), (_("Dark"), THEME_DARK)]


def _index(choices: list[tuple[str, str]], value: str) -> int:
    """Return the position of `value` in `choices` (0, the first, if it is not there)."""
    return next((i for i, (_label, choice) in enumerate(choices) if choice == value), 0)


class SettingsModel:
    """The Settings dialog's state: the saved settings live in `main.settings`.

    `theme_choice` starts as ``--theme`` (this run) or the setting; `language_override` is
    ``--lang`` or None. `save` writes the file (`save_settings` by default).
    """

    def __init__(
        self,
        main: MainModel,
        *,
        theme: str | None = None,
        language_override: str | None = None,
        save: Saver | None = None,
    ) -> None:
        """Change `main.settings`; `theme` / `language_override` are ``--theme`` / ``--lang``."""
        self.main = main
        self.theme_choice = theme or main.settings.theme
        self.language_override = language_override
        self._save_settings = save_settings if save is None else save
        self.languages = language_choices()
        self.themes = theme_choices()

    @property
    def settings(self) -> Settings:
        """Return the settings in use."""
        return self.main.settings

    @property
    def language_index(self) -> int:
        """Return the position of the saved language in `languages`."""
        return _index(self.languages, self.settings.language)

    @property
    def theme_index(self) -> int:
        """Return the position of the theme in use in `themes`."""
        return _index(self.themes, self.theme_choice)

    @property
    def notifications(self) -> bool:
        """Return True if notifications are on."""
        return self.settings.notifications_enabled

    @staticmethod
    def language_hint() -> str:
        """Return the line under Language."""
        return _("Used from the next start.")

    def held_note(self) -> str | None:
        """Return the note that ``--lang`` holds this run's language, None without it."""
        if self.language_override is None:
            return None
        return _("This run keeps --lang {lang}; start without it to use the setting.").format(
            lang=self.language_override
        )

    @staticmethod
    def theme_hint() -> str:
        """Return the line under Theme."""
        return _("System follows the desktop's dark or light mode.")

    @staticmethod
    def notifications_hint() -> str:
        """Return the line under Notifications."""
        return _("A pop-up when the connection changes.")

    @staticmethod
    def file_line() -> str:
        """Return where the settings are saved."""
        return _("Saved in {path}").format(path=settings_path())

    def theme_shown(self, desktop: str | None) -> str:
        """Return the theme to show now, dark or light, given the desktop's `desktop` scheme."""
        return resolve_theme(self.theme_choice, desktop)

    def _save(self, name: str, value: str) -> Saved:
        """Save setting `name` as `value`; say why if it cannot be saved."""
        changed = self.settings.with_value(name, value)
        if changed == self.settings:
            return Saved()
        try:
            self._save_settings(changed)
        except OSError as error:
            logger.warning("settings not saved: %s", error)
            return Saved(
                problem=_("Settings not saved: {reason}").format(reason=error.strerror or error)
            )
        self.main.settings = changed
        logger.info("setting changed: %s = %s", name, value)
        return Saved(saved=True)

    def choose_language(self, index: int) -> Saved:
        """Save the language at `index`; offer a restart, or say ``--lang`` holds this run."""
        saved = self._save("language", self.languages[index][1])
        if not saved.saved:
            return saved
        if self.language_override is not None:
            return Saved(saved=True, note=_("Saved."))
        return Saved(saved=True, restart=True)

    def choose_theme(self, index: int) -> Saved:
        """Use the theme at `index` now and save it."""
        self.theme_choice = self.themes[index][1]
        return self._save("theme", self.theme_choice)

    def set_notifications(self, on: bool) -> Saved:
        """Save whether notifications are on."""
        return self._save("notifications", NOTIFICATIONS_ON if on else NOTIFICATIONS_OFF)

    @staticmethod
    def restart_question() -> Confirm:
        """Return the question asked after a new language."""
        return Confirm(
            _(
                "The new language is used from the next start. "
                "Restarting does not change the VPN connection."
            ),
            _("Restart {app} now?").format(app=APP_NAME),
        )
