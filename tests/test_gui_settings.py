# SPDX-License-Identifier: GPL-3.0-or-later
"""The GUI's Settings view model (#54): saving, theme resolution and the restart offer."""

import errno
from pathlib import Path

import pytest

from pardus_gp.gui.settings import (
    SettingsModel,
    language_choices,
    theme_choices,
)
from pardus_gp.settings import Settings, load_settings, save_settings
from pardus_gp.utils import APP_NAME
from test_gui_model import make_model


@pytest.fixture
def ini(tmp_path: Path) -> Path:
    return tmp_path / "pardus-gp" / "settings.ini"


def make_settings(
    ini: Path,
    settings: Settings | None = None,
    *,
    theme: str | None = None,
    language: str | None = None,
) -> SettingsModel:
    main, _ = make_model(settings=settings or Settings())
    return SettingsModel(
        main,
        theme=theme,
        language_override=language,
        save=lambda changed: save_settings(changed, ini),
    )


def failing_save(_settings: Settings) -> Path:
    raise PermissionError(errno.EACCES, "Permission denied")


class TestChoices:
    def test_languages_in_their_own_language(self) -> None:
        assert [value for _label, value in language_choices()] == ["system", "en", "tr"]
        assert [label for label, _value in language_choices()][1:] == ["English", "Türkçe"]

    def test_themes(self) -> None:
        assert [value for _label, value in theme_choices()] == ["system", "light", "dark"]

    def test_shows_the_saved_values(self, ini: Path) -> None:
        model = make_settings(ini, Settings(language="tr", theme="dark", notifications="off"))
        assert model.language_index == 2
        assert model.theme_index == 2
        assert model.notifications is False

    def test_theme_option_wins_for_this_run(self, ini: Path) -> None:
        model = make_settings(ini, Settings(theme="dark"), theme="light")
        assert model.theme_index == 1

    def test_hints(self, ini: Path) -> None:
        model = make_settings(ini)
        assert model.language_hint() == "Used from the next start."
        assert model.held_note() is None
        assert "dark or light" in model.theme_hint()
        assert model.notifications_hint()
        assert model.file_line().startswith("Saved in ")


class TestSaving:
    def test_language_saved_and_restart_offered(self, ini: Path) -> None:
        model = make_settings(ini)
        saved = model.choose_language(2)
        assert saved.saved and saved.restart and saved.problem is None
        assert load_settings(ini).language == "tr"
        assert model.settings.language == "tr"

    def test_same_language_does_nothing(self, ini: Path) -> None:
        saved = make_settings(ini).choose_language(0)
        assert not saved.saved and not saved.restart
        assert not ini.exists()

    def test_language_under_lang_option_only_saved(self, ini: Path) -> None:
        model = make_settings(ini, language="en")
        assert "--lang en" in (model.held_note() or "")
        saved = model.choose_language(2)
        assert saved.saved and not saved.restart
        assert saved.note == "Saved."
        assert load_settings(ini).language == "tr"

    def test_theme_applies_and_is_saved(self, ini: Path) -> None:
        model = make_settings(ini)
        saved = model.choose_theme(2)
        assert saved.saved and not saved.restart
        assert model.theme_choice == "dark"
        assert load_settings(ini).theme == "dark"

    def test_theme_option_then_choosing_the_setting_still_applies(self, ini: Path) -> None:
        # --theme light over a saved system: picking System applies it, nothing to save
        model = make_settings(ini, theme="light")
        saved = model.choose_theme(0)
        assert model.theme_choice == "system"
        assert not saved.saved

    def test_notifications(self, ini: Path) -> None:
        model = make_settings(ini)
        assert model.set_notifications(False).saved
        assert model.main.settings.notifications_enabled is False
        assert load_settings(ini).notifications == "off"
        assert model.set_notifications(True).saved
        assert load_settings(ini).notifications == "on"

    def test_notifications_reach_the_main_model(self, ini: Path) -> None:
        model = make_settings(ini)
        model.set_notifications(False)
        assert model.main.settings is model.settings

    def test_not_saved(self) -> None:
        main, _ = make_model(settings=Settings())
        model = SettingsModel(main, save=failing_save)
        saved = model.choose_language(2)
        assert not saved.saved and not saved.restart
        assert saved.problem == "Settings not saved: Permission denied"
        assert model.settings.language == "system"  # unchanged when not written

    def test_default_saver_writes_the_user_file(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        main, _ = make_model(settings=Settings())
        assert SettingsModel(main).set_notifications(False).saved
        assert load_settings(tmp_path / "pardus-gp" / "settings.ini").notifications == "off"


class TestTheme:
    @pytest.mark.parametrize(
        ("choice", "desktop", "shown"),
        [
            ("system", "dark", "dark"),
            ("system", "light", "light"),
            ("system", None, "light"),
            ("light", "dark", "light"),
            ("dark", "light", "dark"),
        ],
    )
    def test_shown(self, ini: Path, choice: str, desktop: str | None, shown: str) -> None:
        model = make_settings(ini, theme=choice)
        assert model.theme_shown(desktop) == shown

    def test_follows_a_choice(self, ini: Path) -> None:
        model = make_settings(ini)
        model.choose_theme(2)
        assert model.theme_shown("light") == "dark"
        model.choose_theme(0)
        assert model.theme_shown("light") == "light"


def test_restart_question() -> None:
    question = SettingsModel.restart_question()
    assert question.question == f"Restart {APP_NAME} now?"
    assert "does not change the VPN connection" in question.message
