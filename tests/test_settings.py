# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.settings (our own settings file, #24)."""

import logging
from dataclasses import fields
from pathlib import Path

import pytest

from pardus_gp.settings import (
    SETTINGS_SPECS,
    Settings,
    check_value,
    load_settings,
    resolve_language,
    save_settings,
    setting_names,
    settings_path,
)

DEFAULTS = {"language": "system", "theme": "system", "notifications": "on", "log-level": "info"}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "pardus-gp" / "settings.ini"


def test_specs_match_the_dataclass() -> None:
    assert [field.name for field in fields(Settings)] == [
        spec.name.replace("-", "_") for spec in SETTINGS_SPECS
    ]
    assert setting_names() == tuple(DEFAULTS)
    assert Settings().as_dict() == DEFAULTS
    assert all(spec.default in spec.choices for spec in SETTINGS_SPECS)


class TestPath:
    def test_xdg_config_home(self, tmp_path: Path) -> None:
        env = {"XDG_CONFIG_HOME": str(tmp_path)}
        assert settings_path(env) == tmp_path / "pardus-gp" / "settings.ini"

    @pytest.mark.parametrize("value", [None, "", "relative/dir"])
    def test_default(self, value: str | None) -> None:
        env = {} if value is None else {"XDG_CONFIG_HOME": value}
        assert settings_path(env) == Path.home() / ".config" / "pardus-gp" / "settings.ini"

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert settings_path() == tmp_path / "pardus-gp" / "settings.ini"


class TestLoad:
    def test_missing_file(self, path: Path) -> None:
        assert load_settings(path) == Settings()

    def test_default_path(self) -> None:
        assert load_settings() == Settings()

    def test_values(self, path: Path) -> None:
        path.parent.mkdir(parents=True)
        path.write_text(
            "[ui]\nlanguage = TR\ntheme = dark \nnotifications = off\n[log]\nlevel = debug\n"
        )
        assert load_settings(path) == Settings("tr", "dark", "off", "debug")

    def test_wrong_value_gives_its_default(
        self, path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path.parent.mkdir(parents=True)
        path.write_text("[ui]\nlanguage = de\ntheme = dark\n")
        with caplog.at_level(logging.WARNING, logger="pardus_gp"):
            assert load_settings(path) == Settings(theme="dark")
        assert "language" in caplog.text

    @pytest.mark.parametrize(
        "content",
        [
            "not an ini file",
            "[ui]\nlanguage = en\nlanguage = tr\n",  # duplicate key
            b"\xff\xfe[ui]",
        ],
    )
    def test_broken_file(self, path: Path, content: str | bytes) -> None:
        path.parent.mkdir(parents=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
        assert load_settings(path) == Settings()

    def test_too_large(self, path: Path) -> None:
        path.parent.mkdir(parents=True)
        path.write_text("[ui]\nlanguage = tr\n" + "#" * 70_000)
        assert load_settings(path) == Settings()

    def test_unreadable(self, path: Path) -> None:
        path.mkdir(parents=True)  # a folder where the file should be
        assert load_settings(path) == Settings()

    def test_percent_is_not_interpolated(self, path: Path) -> None:
        path.parent.mkdir(parents=True)
        path.write_text("[other]\nkey = 100%\n[ui]\ntheme = light\n")
        assert load_settings(path).theme == "light"


class TestSave:
    def test_new_file(self, path: Path) -> None:
        assert save_settings(Settings(language="tr"), path) == path
        assert load_settings(path) == Settings(language="tr")
        assert "[log]\nlevel = info" in path.read_text()

    def test_default_path(self) -> None:
        save_settings(Settings(theme="dark"))
        assert load_settings().theme == "dark"
        assert settings_path().is_file()

    def test_keeps_other_keys(self, path: Path) -> None:
        path.parent.mkdir(parents=True)
        path.write_text("[ui]\nlanguage = en\nfuture = 1\n[tray]\nicon = mono\n")
        save_settings(Settings(language="tr"), path)
        text = path.read_text()
        assert "future = 1" in text
        assert "[tray]\nicon = mono" in text
        assert load_settings(path).language == "tr"

    def test_broken_file_is_kept(self, path: Path) -> None:
        path.parent.mkdir(parents=True)
        path.write_text("not an ini file")
        save_settings(Settings(theme="dark"), path)
        assert (path.parent / "settings.ini.broken").read_text() == "not an ini file"
        assert load_settings(path).theme == "dark"

    def test_no_temporary_file_left(self, path: Path) -> None:
        save_settings(Settings(), path)
        assert [p.name for p in path.parent.iterdir()] == ["settings.ini"]

    def test_failed_write_leaves_the_old_file(
        self, path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        save_settings(Settings(theme="dark"), path)

        def fail(self: Path, target: Path) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(Path, "replace", fail)
        with pytest.raises(OSError, match="disk full"):
            save_settings(Settings(theme="light"), path)
        monkeypatch.undo()
        assert load_settings(path).theme == "dark"
        assert [p.name for p in path.parent.iterdir()] == ["settings.ini"]

    def test_folder_not_writable(self, tmp_path: Path) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("")
        with pytest.raises(OSError):
            save_settings(Settings(), blocker / "pardus-gp" / "settings.ini")


class TestValues:
    def test_get(self) -> None:
        assert Settings(log_level="debug").get("log-level") == "debug"

    @pytest.mark.parametrize("name", ["colour", "log_level", ""])
    def test_unknown_name(self, name: str) -> None:
        with pytest.raises(ValueError, match="No setting called"):
            Settings().get(name)
        with pytest.raises(ValueError, match="No setting called"):
            Settings().with_value(name, "x")

    def test_with_value(self) -> None:
        assert Settings().with_value("theme", " Dark ") == Settings(theme="dark")
        assert Settings().with_value("notifications", "off").notifications_enabled is False
        assert Settings().notifications_enabled is True

    @pytest.mark.parametrize(("name", "value"), [("language", "de"), ("theme", "blue")])
    def test_wrong_value(self, name: str, value: str) -> None:
        with pytest.raises(ValueError, match="choose from"):
            Settings().with_value(name, value)

    def test_check_value_not_a_string(self) -> None:
        assert check_value(SETTINGS_SPECS[0], 42) is None


@pytest.mark.parametrize(
    ("override", "language", "expected"),
    [
        ("en", "tr", "en"),  # --lang wins
        (None, "tr", "tr"),  # then the setting
        (None, "system", None),  # then the system locale
    ],
)
def test_resolve_language(override: str | None, language: str, expected: str | None) -> None:
    assert resolve_language(override, Settings(language=language)) == expected
