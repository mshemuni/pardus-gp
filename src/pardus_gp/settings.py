# SPDX-License-Identifier: GPL-3.0-or-later
"""Our own user settings: ``$XDG_CONFIG_HOME/pardus-gp/settings.ini`` (todo.md §12, #24).

Only Pardus GP Client's preferences live here; portals stay in GlobalProtect's files (§11)::

    [ui]
    language = system        ; system | en | tr
    theme = system           ; system | light | dark
    notifications = on       ; on | off

    [log]
    level = info             ; warning | info | debug

Rules:

- **Reading never fails.** A missing, unreadable, oversized or broken file gives the defaults; a
  wrong value gives that setting's default. Problems are logged, never raised.
- **Writing keeps what it does not know:** other keys and sections stay. A file that cannot be
  parsed is not overwritten but kept as ``settings.ini.broken``. The file is replaced in one step,
  so a crash never leaves half a file.
- The library never reads this file by itself (§12): frontends do, and call `set_language`.
"""

import configparser
import logging
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from pardus_gp.i18n import _
from pardus_gp.utils import (
    DEFAULT_LOG_LEVEL,
    DEFAULT_NOTIFICATIONS,
    LOG_LEVELS,
    LOGGER_NAME,
    ON_OFF,
    SETTING_SYSTEM,
    SETTINGS_BROKEN_SUFFIX,
    SETTINGS_DIR_NAME,
    SETTINGS_FILE_NAME,
    SETTINGS_MAX_BYTES,
    SUPPORTED_LANGUAGES,
    THEMES,
    XDG_CONFIG_HOME_DEFAULT,
    XDG_CONFIG_HOME_ENV,
)

logger = logging.getLogger(LOGGER_NAME)


@dataclass(frozen=True)
class SettingSpec:
    """Where a setting lives in the file and which values it takes.

    Attributes:
        name: the name the CLI uses (``pardus-gp config set <name> …``).
        section: the ``[section]`` in the file.
        option: the key in that section.
        choices: the values it accepts, as written in the file.
        default: its value when unset or wrong.

    """

    name: str
    section: str
    option: str
    choices: tuple[str, ...]
    default: str


# The order is the order of `pardus-gp config list`.
SETTINGS_SPECS: tuple[SettingSpec, ...] = (
    SettingSpec(
        "language", "ui", "language", (SETTING_SYSTEM, *SUPPORTED_LANGUAGES), SETTING_SYSTEM
    ),
    SettingSpec("theme", "ui", "theme", THEMES, SETTING_SYSTEM),
    SettingSpec("notifications", "ui", "notifications", tuple(ON_OFF), DEFAULT_NOTIFICATIONS),
    SettingSpec("log-level", "log", "level", LOG_LEVELS, DEFAULT_LOG_LEVEL),
)
_SPECS: Mapping[str, SettingSpec] = {spec.name: spec for spec in SETTINGS_SPECS}
# Setting name -> `Settings` attribute.
_FIELDS: Mapping[str, str] = {spec.name: spec.name.replace("-", "_") for spec in SETTINGS_SPECS}


@dataclass(frozen=True)
class Settings:
    """Pardus GP Client's own preferences, as written in the file (``"system"``, ``"on"``, …).

    Attributes:
        language: ``system`` (follow the system locale) or a language code (``en``, ``tr``).
        theme: ``system``, ``light`` or ``dark`` (TUI and GUI).
        notifications: ``on`` or ``off`` (TUI and GUI).
        log_level: ``warning``, ``info`` or ``debug``.

    """

    language: str = SETTING_SYSTEM
    theme: str = SETTING_SYSTEM
    notifications: str = DEFAULT_NOTIFICATIONS
    log_level: str = DEFAULT_LOG_LEVEL

    def get(self, name: str) -> str:
        """Return the value of the setting called `name` (e.g. ``"log-level"``).

        Raises:
            ValueError: there is no such setting.

        """
        return str(getattr(self, _FIELDS[_spec(name).name]))

    def with_value(self, name: str, value: str) -> "Settings":
        """Return a copy with setting `name` set to `value` (any case).

        Raises:
            ValueError: there is no such setting, or `value` is not one of its choices.

        """
        spec = _spec(name)
        fixed = check_value(spec, value)
        if fixed is None:
            raise ValueError(
                _("Not a valid value for {name}: {value!r} (choose from {choices})").format(
                    name=name, value=value, choices=", ".join(spec.choices)
                )
            )
        return replace(self, **{_FIELDS[spec.name]: fixed})

    def as_dict(self) -> dict[str, str]:
        """Return every setting by its name, in `SETTINGS_SPECS` order."""
        return {spec.name: self.get(spec.name) for spec in SETTINGS_SPECS}

    @property
    def notifications_enabled(self) -> bool:
        """Return True if notifications are on."""
        return ON_OFF[self.notifications]


def _spec(name: str) -> SettingSpec:
    """Return the spec of setting `name`.

    Raises:
        ValueError: there is no such setting (the message lists the names).

    """
    try:
        return _SPECS[name]
    except KeyError:
        raise ValueError(
            _("No setting called {name!r} (choose from {names})").format(
                name=name, names=", ".join(_SPECS)
            )
        ) from None


def check_value(spec: SettingSpec, value: object) -> str | None:
    """Return `value` as `spec` stores it (lower case, trimmed), or None if it is not a choice."""
    if not isinstance(value, str):
        return None
    fixed = value.strip().lower()
    return fixed if fixed in spec.choices else None


def settings_path(environ: Mapping[str, str] | None = None) -> Path:
    """Return the settings file of the current user.

    ``$XDG_CONFIG_HOME/pardus-gp/settings.ini``; ``~/.config/…`` when the variable is unset, empty
    or relative (the XDG Base Directory spec says to ignore relative paths).
    """
    env = os.environ if environ is None else environ
    base = Path(env.get(XDG_CONFIG_HOME_ENV, ""))
    if not base.is_absolute():
        base = Path.home() / XDG_CONFIG_HOME_DEFAULT
    return base / SETTINGS_DIR_NAME / SETTINGS_FILE_NAME


def _read_parser(path: Path) -> configparser.ConfigParser | None:
    """Return the file parsed, an empty parser if it does not exist, or None if it is unusable."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        if path.stat().st_size > SETTINGS_MAX_BYTES:
            logger.warning("settings file too large, using defaults: %s", path)
            return None
        parser.read_string(path.read_text(encoding="utf-8"), source=str(path))
    except FileNotFoundError:
        return parser
    except (OSError, UnicodeDecodeError, configparser.Error) as error:
        logger.warning("settings file not usable, using defaults: %s (%s)", path, error)
        return None
    return parser


def load_settings(path: Path | None = None) -> Settings:
    """Return the saved settings, or the defaults for anything missing or wrong. Never raises."""
    path = settings_path() if path is None else path
    parser = _read_parser(path)
    if parser is None:
        return Settings()
    values: dict[str, str] = {}
    for spec in SETTINGS_SPECS:
        raw = parser.get(spec.section, spec.option, fallback=None)
        if raw is None:
            continue
        fixed = check_value(spec, raw)
        if fixed is None:
            logger.warning(
                "setting %s has a wrong value %r, using %r", spec.name, raw, spec.default
            )
            continue
        values[_FIELDS[spec.name]] = fixed
    return Settings(**values)


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Write `settings` and return the file's path.

    Other keys and sections in the file are kept. A file that cannot be parsed is renamed to
    ``settings.ini.broken`` first. The new file replaces the old one in one step.

    Raises:
        OSError: the file or its folder cannot be written.

    """
    path = settings_path() if path is None else path
    parser = _read_parser(path)
    if parser is None:
        backup = path.with_name(path.name + SETTINGS_BROKEN_SUFFIX)
        path.replace(backup)
        logger.warning("unusable settings file kept as %s", backup)
        parser = configparser.ConfigParser(interpolation=None)
    for spec in SETTINGS_SPECS:
        if not parser.has_section(spec.section):
            parser.add_section(spec.section)
        parser.set(spec.section, spec.option, settings.get(spec.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            parser.write(file)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def resolve_language(override: str | None, settings: Settings) -> str | None:
    """Return the language to use: `override` (``--lang``), else the setting, else None (system).

    Order (todo.md §12): ``--lang`` > settings > system locale > English. None means "follow the
    system"; pass the result to `set_language`.
    """
    if override is not None:
        return override
    return None if settings.language == SETTING_SYSTEM else settings.language


def setting_names() -> tuple[str, ...]:
    """Return the names of all settings, in `pardus-gp config list` order."""
    return tuple(spec.name for spec in SETTINGS_SPECS)
