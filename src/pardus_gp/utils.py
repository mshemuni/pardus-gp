# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and the `Fixer` / `Checker` helpers of the core package.

Conventions (todo.md §5):

- Every constant of this package lives here, in UPPER_CASE, typed ``Final``.
- `Fixer` has only static methods. Each takes a value and returns a corrected value of the right
  type, or raises if the value cannot be fixed.
- `Checker` has only static methods named ``is_…`` / ``has_…``. Each returns a ``bool`` and never
  raises; the caller decides which error to raise.
- Sub-packages have their own ``utils.py`` whose ``Fixer`` / ``Checker`` inherit from these.
"""

import math
import re
from pathlib import Path
from typing import Final

from pardus_gp.i18n import _

# ---------------------------------------------------------------- application

APP_NAME: Final = "Pardus GP Client"
LOGGER_NAME: Final = "pardus_gp"

# ---------------------------------------------------------------- GlobalProtect client

GP_BINARY_NAME: Final = "globalprotect"
GP_BINARY_PATH: Final = Path("/usr/bin/globalprotect")
# Oldest client we support (todo.md §3): (major, minor, patch).
MIN_GP_VERSION: Final = (6, 2, 8)
# Seconds a one-shot command may run.
DEFAULT_TIMEOUT: Final = 30.0
# `show --version` prints e.g. "GlobalProtect: 6.2.8-1057".
GP_VERSION_PATTERN: Final = re.compile(
    r"GlobalProtect:\s*(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<build>\d+))?"
)
# A rejected command prints this, then the accepted commands, and still exits with code 0.
GP_UNAVAILABLE_MARKER: Final = "Cannot parse your input."
# One command per line in the help list, e.g. " launch-ui [--recover]".
GP_COMMAND_LINE_PATTERN: Final = re.compile(r"^\s*[a-z][a-z-]*(?:\s|$)")

# ---------------------------------------------------------------- languages (i18n)

GETTEXT_DOMAIN: Final = "pardus-gp"
DEFAULT_LANGUAGE: Final = "en"
SUPPORTED_LANGUAGES: Final = ("en", "tr")
# Environment variables gettext reads, in priority order.
LANGUAGE_ENV_VARS: Final = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
# Locales that mean "no language set".
NEUTRAL_LOCALES: Final = ("C", "POSIX")
PACKAGE_LOCALE_DIR: Final = Path(__file__).resolve().parent / "locale"
SYSTEM_LOCALE_DIR: Final = Path("/usr/share/locale")


class Checker:
    """Checks values. Every method returns a ``bool`` and never raises."""

    @staticmethod
    def is_number(value: object) -> bool:
        """Return True if `value` is a finite ``int`` or ``float`` (``bool`` is not a number)."""
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        return math.isfinite(value)

    @staticmethod
    def is_positive_number(value: object) -> bool:
        """Return True if `value` is a finite number greater than zero."""
        return Checker.is_number(value) and isinstance(value, int | float) and value > 0

    @staticmethod
    def is_string_sequence(value: object) -> bool:
        """Return True if `value` is a list or tuple whose items are all strings."""
        return isinstance(value, list | tuple) and all(isinstance(item, str) for item in value)

    @staticmethod
    def is_language(value: object) -> bool:
        """Return True if `value` is the code of a supported language, e.g. ``"tr"``."""
        return isinstance(value, str) and value in SUPPORTED_LANGUAGES


class Fixer:
    """Fixes values. Every method returns a corrected value or raises if it cannot."""

    @staticmethod
    def number(value: object) -> int | float:
        """Return `value` as a finite number.

        Numbers are returned unchanged; strings are converted (``"42"`` -> 42, ``" 2.5 "`` -> 2.5).

        Raises:
            TypeError: `value` is neither a number nor a string (``bool`` is rejected too).
            ValueError: the string is not a number, or the number is not finite.

        """
        if isinstance(value, str):
            text = value.strip()
            try:
                number: int | float = int(text)
            except ValueError:
                try:
                    number = float(text)
                except ValueError:
                    raise ValueError(_("Not a number: {value!r}").format(value=value)) from None
        elif isinstance(value, int | float) and not isinstance(value, bool):
            number = value
        else:
            raise TypeError(
                _("Expected a number or a string, got {type}").format(type=type(value).__name__)
            )
        if not Checker.is_number(number):
            raise ValueError(_("Not a finite number: {value!r}").format(value=value))
        return number

    @staticmethod
    def language(value: object) -> str:
        """Return the supported language code for a language or locale name.

        Accepts codes and locale names in any case: ``"TR"``, ``"tr_TR.UTF-8"``, ``"en_US@euro"``.

        Raises:
            TypeError: `value` is not a string.
            ValueError: the language is not supported.

        """
        if not isinstance(value, str):
            raise TypeError(_("Expected a string, got {type}").format(type=type(value).__name__))
        code = value.strip()
        for separator in (".", "@", "_", "-"):
            code = code.split(separator, 1)[0]
        # Language codes are ASCII, so ASCII lower-casing is safe (no Turkish dotted/dotless i).
        if code.isascii():
            code = code.lower()
        if not Checker.is_language(code):
            raise ValueError(
                _("Unsupported language: {value!r} (supported: {supported})").format(
                    value=value, supported=", ".join(SUPPORTED_LANGUAGES)
                )
            )
        return code
