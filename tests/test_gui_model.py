# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.gui.model: the desktop app's main page without GTK (#51)."""

from collections.abc import Callable
from typing import Any

import pytest

from fakes import FakeRunner, ScriptedInteractiveRunner
from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPCommandFailed
from pardus_gp.gui.model import (
    Confirm,
    MainModel,
    PortalChoice,
    Question,
    shortcut_rows,
)
from pardus_gp.gui.utils import ACCELS, APP_ICON, STATE_STYLES
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import ConnectionState, KnownPortal, Status
from pardus_gp.output import about_lines
from pardus_gp.settings import Settings
from pardus_gp.utils import APP_NAME
from test_cli import remember
from test_keyring import MemoryStore

LOGIN = ["username: ", "Password: ", "OTP: "]
CONNECTED = "\nConnected\n"


class Host:
    """A `DialogHost` that answers each dialog from a list, on the calling thread."""

    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.asked: list[Any] = []
        self.is_running = True

    def call_from_thread(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return callback(*args, **kwargs)

    def push_screen(self, screen: Any, callback: Callable[[Any], None] | None = None) -> None:
        self.asked.append(screen)
        assert callback is not None
        callback(self.answers.pop(0) if self.answers else None)


def make_model(
    steps: list[str] | None = None,
    final: str = CONNECTED,
    *,
    by_command: dict[str, tuple[list[str], str]] | None = None,
    settings: Settings | None = None,
) -> tuple[MainModel, ScriptedInteractiveRunner]:
    interactive = ScriptedInteractiveRunner(
        LOGIN if steps is None else steps, final, by_command=by_command
    )
    client = GlobalProtect(
        FakeRunner(
            {
                "help": "  connect --portal <gp-portal>\n  disconnect\n  remove-user\n  show\n",
                "show --version": "6.2.8-1057\n",
                "show --status": "GlobalProtect status: Disconnected\n",
            }
        ),
        interactive_runner=interactive,
        session_wait=0.5,
    )
    model = MainModel(
        client, PasswordKeyring(MemoryStore()), Settings() if settings is None else settings
    )
    return model, interactive


def notice(model: MainModel) -> str | None:
    """Read the busy notice afresh (keeps mypy from narrowing the property across actions)."""
    return model.busy_text


def status(state: ConnectionState) -> Status:
    return Status(state)


class TestStatus:
    def test_before_the_first_read(self) -> None:
        model, _ = make_model()
        assert model.state is None
        assert model.status_style is None
        assert model.can_connect
        assert model.busy_text is None

    @pytest.mark.parametrize(
        ("state", "style"),
        [
            (ConnectionState.DISCONNECTED, None),
            (ConnectionState.CONNECTED, "success"),
            (ConnectionState.CONNECTING, "warning"),
            (ConnectionState.ERROR, "error"),
        ],
    )
    def test_style_follows_the_state(self, state: ConnectionState, style: str | None) -> None:
        model, _ = make_model()
        model.on_change(None, status(state))
        assert model.status_style == style
        assert model.state is state

    def test_connect_only_when_free_and_not_connected(self) -> None:
        model, _ = make_model()
        model.on_change(None, status(ConnectionState.CONNECTED))
        assert (model.can_connect, model.busy_text) == (False, None)
        model.on_change(None, status(ConnectionState.CONNECTING))
        assert not model.can_connect
        assert model.busy_text is not None  # the spinner covers the page
        model.on_change(None, status(ConnectionState.DISCONNECTED))
        assert model.can_connect

    def test_notify_only_on_a_change_when_enabled(self) -> None:
        model, _ = make_model()
        first = status(ConnectionState.DISCONNECTED)
        assert model.on_change(None, first) is None  # the first read is no change
        assert model.on_change(first, status(ConnectionState.DISCONNECTED)) is None
        note = model.on_change(first, status(ConnectionState.CONNECTED))
        assert note == model.status_line

        quiet, _ = make_model(settings=Settings(notifications="off"))
        assert quiet.on_change(first, status(ConnectionState.CONNECTED)) is None

    def test_error(self) -> None:
        model, _ = make_model()
        model.on_busy()
        model.on_error(GPCommandFailed("show --status", 1, "", reason="boom"))
        assert "boom" in model.status_line
        assert model.status_style == STATE_STYLES[ConnectionState.UNKNOWN.value]
        assert not model.gp_busy

    def test_busy_from_another_program(self) -> None:
        model, _ = make_model()
        model.on_busy()
        assert model.gp_busy and not model.can_connect
        assert model.busy_text == model.status_line
        assert "another command" in model.status_line
        model.on_change(None, status(ConnectionState.DISCONNECTED))
        assert model.can_connect

    def test_busy_with_our_own_action(self) -> None:
        model, _ = make_model()
        model.start_action("Connecting…")
        assert notice(model) == "Connecting…"
        model.on_busy()  # our own command holds the client: say what it does
        assert model.status_line == "Connecting…"
        model.end_action()
        assert notice(model) is None
        assert model.can_connect

    def test_busy_while_connecting_shows_the_state(self) -> None:
        model, _ = make_model()
        model.on_change(None, status(ConnectionState.DISCONNECTING))
        assert model.busy_text == model.status_line


class TestPortals:
    def test_none_known(self) -> None:
        model, _ = make_model()
        model.load_portals()
        assert model.known == ()
        assert model.last_used is None
        assert model.portal_choices == []

    def test_known_from_globalprotect(self) -> None:
        remember("vpn.example.com")
        model, _ = make_model()
        model.load_portals()
        assert model.last_used == KnownPortal("vpn.example.com", "ali", is_last_used=True)
        [choice] = model.portal_choices
        assert choice == PortalChoice("vpn.example.com", choice.label, True)
        assert "vpn.example.com" in choice.label and "ali" in choice.label

    def test_username_for(self) -> None:
        model, _ = make_model()
        model.known = (KnownPortal("a.example.com", "one"), KnownPortal("b.example.com"))
        assert model.username_for(" A.Example.com ") == "one"
        assert model.username_for("b.example.com") is None
        assert model.username_for("c.example.com") is None
        assert model.last_used is None


class TestConnect:
    def test_check_portal(self) -> None:
        assert MainModel.check_portal("  ")
        assert MainModel.check_portal("vpn.example.com") is None

    def test_connect_through_prompts(self) -> None:
        model, runner = make_model()
        host = Host(["pw", "123456"])
        outcome = model.connect(host, " vpn.example.com ", " ali ", remember=False)
        assert not outcome.error
        assert "vpn.example.com" in outcome.message
        assert runner.answers == ["ali", "pw", "123456"]
        assert [type(asked) for asked in host.asked] == [Question, Question]
        password, otp = host.asked
        assert password.secret
        assert not otp.secret or otp.prompt.startswith("OTP")

    def test_cancelled_prompt_fails(self) -> None:
        model, _ = make_model()
        outcome = model.connect(Host([None]), "vpn.example.com", "ali", remember=False)
        assert outcome.error

    def test_failure_is_an_outcome(self) -> None:
        model, runner = make_model(
            [], "", by_command={"connect": ([], "Error: portal unreachable\n")}
        )
        runner.returncode = 1
        outcome = model.connect(Host([]), "vpn.example.com", None, remember=False)
        assert outcome.error and outcome.message

    @pytest.mark.parametrize("yes", [True, False])
    def test_portal_changed(self, yes: bool) -> None:
        remember("old.example.com")
        removed = (
            ["Do you want to continue(y/n)?"],
            "\nSaved user credentials removed successfully\n",
        )
        model, runner = make_model(by_command={"remove-user": removed})
        host = Host([yes, "pw", "123456"] if yes else [yes])
        outcome = model.connect(host, "new.example.com", "ali", remember=False)
        assert isinstance(host.asked[0], Confirm)
        assert "old.example.com" in host.asked[0].question
        commands = [call[0][0] for call in runner.calls]
        if yes:
            assert commands == ["remove-user", "connect"]
            assert not outcome.error
        else:
            assert commands == []
            assert outcome.error


class TestQuitAboutKeys:
    def test_quit_question(self) -> None:
        question = MainModel.quit_question()
        assert APP_NAME in question.question
        assert "VPN" in question.message

    def test_about(self) -> None:
        assert tuple(MainModel.about()) == about_lines(APP_NAME, __version__)

    def test_every_key_has_a_title(self) -> None:
        rows = shortcut_rows()
        assert len(rows) == len(ACCELS)
        assert ("F2", "Connect") in rows
        assert all(title for _keys, title in rows)

    def test_placeholder_icon(self) -> None:
        assert APP_ICON == "network-vpn-symbolic"


def test_run_gui_builds_and_runs_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from pardus_gp.gui import run_gui

    made: list[dict[str, object]] = []

    class GuiApp:
        def __init__(self, **kwargs: object) -> None:
            made.append(kwargs)

        def run(self) -> int:
            return 3

    module = types.ModuleType("app")
    module.GuiApp = GuiApp  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pardus_gp.gui.windows.app", module)
    assert run_gui(theme="dark") == 3
    assert made == [{"client": None, "keyring": None, "settings": None, "theme": "dark"}]
