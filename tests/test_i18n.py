# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.i18n."""

import gettext
from pathlib import Path

import pytest

import pardus_gp
from pardus_gp import i18n


class TestResolveSystemLanguage:
    @pytest.mark.parametrize(
        ("environ", "expected"),
        [
            ({}, "en"),
            ({"LANG": "tr_TR.UTF-8"}, "tr"),
            ({"LANG": "de_DE.UTF-8"}, "en"),
            ({"LANG": "C"}, "en"),
            ({"LANG": "C.UTF-8"}, "en"),  # GitHub's runners (#57)
            ({"LANG": "C.utf8", "LC_MESSAGES": "de_DE.UTF-8"}, "en"),
            ({"LANGUAGE": "de:fr"}, "en"),
            ({"LANG": "POSIX", "LC_MESSAGES": "tr_TR.UTF-8"}, "tr"),
            ({"LC_ALL": "en_US.UTF-8", "LANG": "tr_TR.UTF-8"}, "en"),
            ({"LANGUAGE": "de:tr:en", "LANG": "en_US.UTF-8"}, "tr"),
            ({"LANGUAGE": "", "LC_MESSAGES": "tr"}, "tr"),
        ],
    )
    def test_order(self, environ: dict[str, str], expected: str) -> None:
        assert i18n.resolve_system_language(environ) == expected

    def test_reads_os_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
            monkeypatch.delenv(variable, raising=False)
        monkeypatch.setenv("LANG", "tr_TR.UTF-8")
        assert i18n.resolve_system_language() == "tr"


class TestSetLanguage:
    def test_english_passes_through(self) -> None:
        assert pardus_gp.set_language("en") == "en"
        assert i18n._("Not a number: {value!r}") == "Not a number: {value!r}"
        assert pardus_gp.get_language() == "en"

    def test_turkish(self, locale_dir: Path) -> None:
        assert pardus_gp.set_language("tr_TR.UTF-8", localedir=locale_dir) == "tr"
        assert i18n._("Not a number: {value!r}") == "Sayı değil: {value!r}"
        assert pardus_gp.get_language() == "tr"

    def test_untranslated_message_stays_english(self, locale_dir: Path) -> None:
        pardus_gp.set_language("tr", localedir=locale_dir)
        assert i18n._("No such message") == "No such message"

    def test_missing_translation_files_fall_back_to_english(self, tmp_path: Path) -> None:
        assert pardus_gp.set_language("tr", localedir=tmp_path) == "tr"
        assert i18n._("Not a number: {value!r}") == "Not a number: {value!r}"

    def test_default_directories_are_searched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        searched: list[Path] = []

        def fake_translation(domain: str, localedir: Path, languages: list[str]) -> None:
            searched.append(localedir)
            raise FileNotFoundError

        monkeypatch.setattr(gettext, "translation", fake_translation)
        pardus_gp.set_language("tr")
        assert searched == [pardus_gp.utils.PACKAGE_LOCALE_DIR, pardus_gp.utils.SYSTEM_LOCALE_DIR]

    def test_none_follows_system(self, monkeypatch: pytest.MonkeyPatch, locale_dir: Path) -> None:
        for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
            monkeypatch.delenv(variable, raising=False)
        monkeypatch.setenv("LANG", "tr_TR.UTF-8")
        assert pardus_gp.set_language(None, localedir=locale_dir) == "tr"

    def test_unsupported(self) -> None:
        with pytest.raises(ValueError, match="Unsupported language"):
            pardus_gp.set_language("de")

    def test_wrong_type(self) -> None:
        with pytest.raises(TypeError):
            pardus_gp.set_language(1)  # type: ignore[arg-type]


def test_first_use_loads_system_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_state", None)
    monkeypatch.setenv("LANGUAGE", "en")
    assert i18n.get_language() == "en"


@pytest.mark.parametrize("locale", ["C.UTF-8", "de_DE.UTF-8", "fr_FR.UTF-8"])
def test_first_use_under_an_unsupported_locale(
    monkeypatch: pytest.MonkeyPatch, locale: str
) -> None:
    # Before #57 the first message recursed: the unsupported-language error was itself
    # translated, which asked for the system language again.
    from pardus_gp.errors import GPNotInstalled

    monkeypatch.setattr(i18n, "_state", None)
    for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("LANG", locale)
    assert str(GPNotInstalled("/usr/bin/globalprotect")) == (
        "GlobalProtect is not installed: /usr/bin/globalprotect not found"
    )
    assert i18n.get_language() == "en"


def test_ngettext(locale_dir: Path) -> None:
    assert i18n.ngettext("{n} portal", "{n} portals", 1) == "{n} portal"
    assert i18n.ngettext("{n} portal", "{n} portals", 2) == "{n} portals"


def test_version() -> None:
    assert isinstance(pardus_gp.__version__, str)
