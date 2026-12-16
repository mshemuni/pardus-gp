# SPDX-License-Identifier: GPL-3.0-or-later
"""Translations (gettext) for every part of Pardus GP Client.

Mark user-facing text with `_` (and `ngettext` for plurals). Use named placeholders, never string
concatenation, so translations can reorder words::

    _("Connected to {portal}").format(portal=portal)

The language defaults to the system locale, falling back to English. Frontends resolve the full
order (``--lang`` > settings > system > English, todo.md §12) and call `set_language`.

Constants come from `pardus_gp.utils`, which itself imports `_` from here. To avoid a circular
import, this module imports `pardus_gp.utils` only inside functions.
"""

import gettext
import os
import threading
from collections.abc import Mapping
from pathlib import Path

_lock = threading.Lock()
# (language code, translation) in use; None until the first call loads the system language.
_state: tuple[str, gettext.NullTranslations] | None = None


def resolve_system_language(environ: Mapping[str, str] | None = None) -> str:
    """Return the supported language the system locale asks for, or the default (English).

    Reads ``LANGUAGE``, ``LC_ALL``, ``LC_MESSAGES`` and ``LANG`` in that order, like gettext.
    ``LANGUAGE`` may hold a colon-separated list; the first supported entry wins. Unsupported
    entries (``de_DE.UTF-8``, ``C.UTF-8``) are skipped without building an error message: that
    message would be translated, and translating asks for the system language again (#57).
    """
    from pardus_gp.utils import DEFAULT_LANGUAGE, LANGUAGE_ENV_VARS, NEUTRAL_LOCALES, Fixer

    env = os.environ if environ is None else environ
    for variable in LANGUAGE_ENV_VARS:
        for candidate in env.get(variable, "").split(":"):
            if not candidate or candidate in NEUTRAL_LOCALES:
                continue
            code = Fixer.language_code(candidate)
            if code is not None:
                return code
    return DEFAULT_LANGUAGE


def _load(language: str, localedir: Path | None) -> gettext.NullTranslations:
    """Return the translation for `language`, or a pass-through one for English / missing files."""
    from pardus_gp.utils import (
        DEFAULT_LANGUAGE,
        GETTEXT_DOMAIN,
        PACKAGE_LOCALE_DIR,
        SYSTEM_LOCALE_DIR,
    )

    if language == DEFAULT_LANGUAGE:
        return gettext.NullTranslations()
    directories = [localedir] if localedir is not None else [PACKAGE_LOCALE_DIR, SYSTEM_LOCALE_DIR]
    for directory in directories:
        try:
            return gettext.translation(GETTEXT_DOMAIN, directory, languages=[language])
        except FileNotFoundError:
            continue
    return gettext.NullTranslations()


def set_language(language: str | None = None, *, localedir: Path | None = None) -> str:
    """Switch the language of all user-facing text and return the language code now in use.

    Args:
        language: a supported language or locale name (``"tr"``, ``"tr_TR.UTF-8"``), or ``None``
            to follow the system locale.
        localedir: directory holding ``<lang>/LC_MESSAGES/pardus-gp.mo``; by default the package's
            own ``locale`` directory, then ``/usr/share/locale``.

    Raises:
        TypeError: `language` is not a string or ``None``.
        ValueError: `language` is not supported.

    If no compiled translation is found, text stays in English.

    """
    from pardus_gp.utils import Fixer

    code = resolve_system_language() if language is None else Fixer.language(language)
    return _activate(code, localedir)[0]


def _activate(code: str, localedir: Path | None) -> tuple[str, gettext.NullTranslations]:
    """Load and switch to `code`; return the new state."""
    global _state
    state = (code, _load(code, localedir))
    with _lock:
        _state = state
    return state


def _current() -> tuple[str, gettext.NullTranslations]:
    """Return the state in use, loading the system language on first use."""
    state = _state
    if state is None:
        state = _activate(resolve_system_language(), None)
    return state


def get_language() -> str:
    """Return the code of the language in use (``"en"`` or ``"tr"``)."""
    return _current()[0]


def _(message: str) -> str:
    """Translate `message` into the current language."""
    return _current()[1].gettext(message)


def ngettext(singular: str, plural: str, count: int) -> str:
    """Translate a message that has a plural form, choosing the form for `count`."""
    return _current()[1].ngettext(singular, plural, count)
