# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.utils (constants, Fixer, Checker)."""

import math
from pathlib import Path

import pytest

from pardus_gp import set_language, utils
from pardus_gp.utils import Checker, Fixer


class TestCheckerIsNumber:
    @pytest.mark.parametrize("value", [0, 42, -7, 2.5, -0.0])
    def test_numbers(self, value: object) -> None:
        assert Checker.is_number(value) is True

    @pytest.mark.parametrize(
        "value", ["42", None, True, False, [], math.inf, -math.inf, math.nan, object()]
    )
    def test_not_numbers(self, value: object) -> None:
        assert Checker.is_number(value) is False


class TestCheckerIsLanguage:
    @pytest.mark.parametrize("value", ["en", "tr"])
    def test_supported(self, value: object) -> None:
        assert Checker.is_language(value) is True

    @pytest.mark.parametrize("value", ["TR", "tr_TR", "de", "", None, 1])
    def test_not_supported(self, value: object) -> None:
        assert Checker.is_language(value) is False


class TestCheckerIsOptionValue:
    @pytest.mark.parametrize("value", ["travel", "INC-42", "a - b", "İzin"])
    def test_valid(self, value: str) -> None:
        assert Checker.is_option_value(value)

    @pytest.mark.parametrize("value", ["", " ", "-x", "--reason", "a\nb", "a\rb", "a\0b", 42, None])
    def test_invalid(self, value: object) -> None:
        assert not Checker.is_option_value(value)


class TestFixerNumber:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(42, 42), (2.5, 2.5), ("42", 42), (" -7 ", -7), ("2.5", 2.5), ("1e3", 1000.0)],
    )
    def test_fixes(self, value: object, expected: float) -> None:
        result = Fixer.number(value)
        assert result == expected
        assert type(result) is type(expected)

    @pytest.mark.parametrize("value", ["", "abc", "4 2", "nan", "inf", math.inf, math.nan])
    def test_value_error(self, value: object) -> None:
        with pytest.raises(ValueError, match="number"):
            Fixer.number(value)

    @pytest.mark.parametrize("value", [None, True, [1], b"1"])
    def test_type_error(self, value: object) -> None:
        with pytest.raises(TypeError, match="Expected a number or a string"):
            Fixer.number(value)


class TestFixerLanguage:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("en", "en"),
            ("TR", "tr"),
            ("tr_TR.UTF-8", "tr"),
            ("en_US@euro", "en"),
            (" en-GB ", "en"),
        ],
    )
    def test_fixes(self, value: str, expected: str) -> None:
        assert Fixer.language(value) == expected

    @pytest.mark.parametrize("value", ["de", "", "de_DE.UTF-8", "İngilizce"])
    def test_value_error(self, value: str) -> None:
        with pytest.raises(ValueError, match="Unsupported language"):
            Fixer.language(value)

    def test_type_error(self) -> None:
        with pytest.raises(TypeError, match="Expected a string"):
            Fixer.language(None)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("tr_TR.UTF-8", "tr"), ("EN", "en"), ("de_DE.UTF-8", None), ("C.UTF-8", None), ("", None)],
    )
    def test_code_never_raises(self, value: str, expected: str | None) -> None:
        assert Fixer.language_code(value) == expected


def test_error_messages_are_translated(locale_dir: Path) -> None:
    set_language("tr", localedir=locale_dir)
    with pytest.raises(ValueError, match="Sayı değil"):
        Fixer.number("abc")


def test_constants() -> None:
    assert utils.DEFAULT_LANGUAGE in utils.SUPPORTED_LANGUAGES
    assert utils.GETTEXT_DOMAIN == "pardus-gp"
    assert utils.PACKAGE_LOCALE_DIR.name == "locale"


def test_subpackage_inheritance_pattern() -> None:
    """Sub-package helpers extend the parent's (todo.md §5)."""

    class SubChecker(Checker):
        @staticmethod
        def is_even(value: object) -> bool:
            return Checker.is_number(value) and isinstance(value, int) and value % 2 == 0

    assert SubChecker.is_number(3) is True
    assert SubChecker.is_even(4) is True
    assert SubChecker.is_even("4") is False
