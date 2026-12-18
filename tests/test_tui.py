# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the terminal app (pardus_gp.tui, #37), headless with Textual's Pilot and fakes."""

import asyncio
import itertools
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Checkbox,
    ContentSwitcher,
    Footer,
    Input,
    OptionList,
    Select,
    Static,
    Switch,
    Tree,
)
from textual.widgets._footer import FooterKey

from fakes import CLI_BUILD, FakeRunner, ScriptedInteractiveRunner, fake_network, fixture
from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPBusy, GPCommandFailed
from pardus_gp.frontend import resubmit_hip, when_free
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import CommandResult, ConnectionDetails, ConnectionState, Status
from pardus_gp.output import about_lines
from pardus_gp.parser import clean_output
from pardus_gp.settings import Settings, load_settings, settings_path
from pardus_gp.tui import run_tui
from pardus_gp.tui.advanced import AdvancedScreen, Pane
from pardus_gp.tui.app import DesktopSchemeChanged, PardusGPApp, StatusChanged, StatusFailed
from pardus_gp.tui.screens import AboutScreen, BusyScreen, ConfirmScreen, QuestionScreen
from pardus_gp.tui.settings import SettingsScreen
from pardus_gp.tui.widgets import ConnectionPanel, PageScreen, PortalField
from test_cli import remember
from test_keyring import MemoryStore

HELP = "  connect --portal <gp-portal>\n  disconnect\n  remove-user\n  show\n"
DISCONNECTED = "GlobalProtect status: Disconnected\n"
STATUS_CONNECTED = "GlobalProtect status: Connected\n"
LOGIN = ["username: ", "Password: ", "OTP: "]
CONNECTED = "\nConnected\n"
GONE: tuple[list[str], str] = ([], "GlobalProtect Status: Disconnected\n")

Notes = list[tuple[str, str]]


def make_app(
    steps: list[str] | None = None,
    final: str = CONNECTED,
    *,
    by_command: dict[str, tuple[list[str], str]] | None = None,
    settings: Settings | None = None,
    keyring: PasswordKeyring | None = None,
    status: str | CommandResult | Exception = DISCONNECTED,
    outputs: dict[str, str | CommandResult | BaseException] | None = None,
    theme: str | None = None,
    language: str | None = None,
) -> tuple[PardusGPApp, Notes]:
    runner = FakeRunner(
        {
            "help": HELP,
            "show --version": "6.2.8-1057\n",
            "show --status": status,
            # read when the main screen shows the connection panel (#48)
            "show --details": clean_output(fixture("show--details-connected-terminal", CLI_BUILD)),
            **(outputs or {}),
        }
    )
    interactive = ScriptedInteractiveRunner(
        LOGIN if steps is None else steps,
        final,
        by_command={"disconnect": GONE, **(by_command or {})},
    )
    app = PardusGPApp(
        client=GlobalProtect(
            runner, interactive_runner=interactive, session_wait=0.5, network=fake_network()
        ),
        keyring=PasswordKeyring(MemoryStore()) if keyring is None else keyring,
        settings=Settings() if settings is None else settings,
        event_log=None,
        theme=theme,
        language=language,
    )
    notes: Notes = []

    def notify(message: str, *, severity: str = "information", **_: Any) -> None:
        notes.append((message, severity))

    app.notify = notify  # type: ignore[method-assign]
    return app, notes


def interactive(app: PardusGPApp) -> ScriptedInteractiveRunner:
    runner = app.client.interactive_runner
    assert isinstance(runner, ScriptedInteractiveRunner)
    return runner


def run(app: PardusGPApp, script: Callable[[Pilot[None]], Awaitable[None]]) -> None:
    async def main() -> None:
        async with app.run_test(size=(100, 30)) as pilot:
            await script(pilot)

    asyncio.run(main())


async def until(pilot: Pilot[None], condition: Callable[[], bool], timeout: float = 5) -> None:
    for _step in range(int(timeout / 0.02)):
        if condition():
            return
        await pilot.pause(0.02)
    raise AssertionError("condition not reached")


async def answer(pilot: Pilot[None], text: str | None, *, secret: bool | None = None) -> None:
    """Wait for a question dialog and answer it (None: press Escape)."""
    await until(pilot, lambda: isinstance(pilot.app.screen, QuestionScreen))
    screen = pilot.app.screen
    assert isinstance(screen, QuestionScreen)
    if secret is not None:
        assert screen.query_one("#answer", Input).password is secret
    if text is None:
        await pilot.press("escape")
    else:
        screen.query_one("#answer", Input).value = text
        await pilot.press("enter")
    await until(pilot, lambda: pilot.app.screen is not screen)


async def choose(pilot: Pilot[None], yes: bool | None) -> ConfirmScreen:
    """Wait for a yes/no dialog and answer it (None: Escape)."""
    await until(pilot, lambda: isinstance(pilot.app.screen, ConfirmScreen))
    screen = pilot.app.screen
    assert isinstance(screen, ConfirmScreen)
    await pilot.press({True: "y", False: "n", None: "escape"}[yes])
    await until(pilot, lambda: pilot.app.screen is not screen)
    return screen


async def ready(pilot: Pilot[None]) -> None:
    """Wait for the first status, and for the layout it brings (form or panel, #48)."""
    await until(pilot, lambda: pilot.app.status is not None)  # type: ignore[attr-defined]
    await pilot.pause()


async def idle(pilot: Pilot[None]) -> None:
    await until(pilot, lambda: not pilot.app.busy)  # type: ignore[attr-defined]
    await pilot.pause(0.05)


class TestMainScreen:
    def test_status_and_last_portal(self) -> None:
        remember("vpn.example.com")
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            status = app.query_one("#status", Static)
            await until(pilot, lambda: "Disconnected" in str(status.render()))
            assert status.has_class("state-disconnected")
            assert app.query_one("#portal", Input).value == "vpn.example.com"
            assert app.query_one("#username", Input).value == "ali"
            assert app.title == "Pardus GP Client"
            assert app.theme == "textual-light"

        run(app, script)
        assert not app.watcher.running

    def test_dark_theme(self) -> None:
        app, _notes = make_app(settings=Settings(theme="dark"))

        async def script(pilot: Pilot[None]) -> None:
            assert app.theme == "textual-dark"

        run(app, script)

    def test_known_portal_fills_username(self) -> None:
        remember("vpn.example.com")
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            portal, username = app.query_one("#portal", Input), app.query_one("#username", Input)
            username.value = ""
            portal.value = "other.example.com"
            await pilot.pause()
            assert username.value == ""
            portal.value = "VPN.example.com"
            await pilot.pause()
            assert username.value == "ali"

        run(app, script)

    def test_status_change_toast(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            new = Status(ConnectionState.CONNECTING, "Discovering network...")
            app.post_message(StatusChanged(None, new))
            app.post_message(StatusChanged(new, Status(ConnectionState.CONNECTED, "Connected")))
            await pilot.pause(0.1)
            assert app.query_one("#status", Static).has_class("state-connected")
            assert not app.query_one("#status", Static).has_class("state-connecting")

        run(app, script)
        assert ("Status: Connected", "information") in notes
        assert not any("Discovering" in message for message, _severity in notes)

    def test_toasts_off(self) -> None:
        app, notes = make_app(settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            old = Status(ConnectionState.DISCONNECTED)
            app.post_message(StatusChanged(old, Status(ConnectionState.CONNECTED)))
            await pilot.pause(0.1)

        run(app, script)
        assert notes == []

    def test_status_error(self) -> None:
        app, _notes = make_app(status=GPCommandFailed("show --status", 1, ""))

        async def script(pilot: Pilot[None]) -> None:
            status = app.query_one("#status", Static)
            await until(pilot, lambda: "Status unknown" in str(status.render()))
            app.post_message(StatusFailed(OSError("gone")))
            await until(pilot, lambda: "gone" in str(status.render()))

        run(app, script)

    def test_quit_key(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            assert not app.query("#quit")  # no Quit button (#49): Ctrl+Q and the footer
            await pilot.press("ctrl+q")
            screen = await choose(pilot, yes=True)
            assert screen.question == "Quit Pardus GP Client?"
            assert "does not change the VPN connection" in screen.message

        run(app, script)
        assert app.return_code == 0

    @pytest.mark.parametrize("yes", [False, None])
    def test_quit_refused(self, yes: bool | None) -> None:
        app, _notes = make_app()
        still_running: list[bool] = []

        async def script(pilot: Pilot[None]) -> None:
            await pilot.press("ctrl+q")
            await choose(pilot, yes=yes)
            await pilot.pause(0.05)
            still_running.append(app.is_running)
            assert app.screen is app.screen_stack[0]

        run(app, script)
        assert still_running == [True]

    def test_quit_key_twice_opens_one_dialog(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.press("ctrl+q")
            await until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await app.action_quit()
            app.action_disconnect()
            await pilot.pause(0.05)
            assert sum(isinstance(screen, ConfirmScreen) for screen in app.screen_stack) == 1
            await choose(pilot, yes=True)

        run(app, script)
        assert app.return_code == 0

    def test_quit_while_busy(self) -> None:
        app, _notes = make_app(status=BUSY)

        async def script(pilot: Pilot[None]) -> None:
            await until(pilot, lambda: isinstance(app.screen, BusyScreen))
            await pilot.press("ctrl+q")
            await choose(pilot, yes=False)
            assert isinstance(app.screen, BusyScreen)
            await pilot.press("ctrl+q")
            await choose(pilot, yes=True)

        run(app, script)
        assert app.return_code == 0


class TestConnect:
    def test_login_with_dialogs(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            app.query_one("#remember", Checkbox).value = True
            await pilot.click("#action")
            await answer(pilot, "ali", secret=False)
            await answer(pilot, "s3cret", secret=True)
            await answer(pilot, "123456", secret=True)
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers == ["ali", "s3cret", "123456"]
        assert (
            "Connected to vpn.example.com\nPassword saved in the system keyring.",
            "information",
        ) in notes
        assert app.keyring.lookup("vpn.example.com", "ali") == "s3cret"

    def test_enter_connects_with_username(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            app.query_one("#username", Input).value = "ali"
            app.query_one("#username", Input).focus()
            await pilot.press("enter")
            await answer(pilot, "s3cret")
            await answer(pilot, "123456")
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers == ["ali", "s3cret", "123456"]

    def test_cancel(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.press("f2")
            await answer(pilot, "ali")
            await answer(pilot, None)
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"
        assert [call[0][0] for call in interactive(app).calls] == ["connect", "disconnect"]

    def test_cancel_button(self) -> None:
        app, notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            await pilot.click("#cancel")
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"

    def test_status_while_dialog_open(self) -> None:
        app, _notes = make_app(steps=["Password: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            app.post_message(StatusFailed(OSError("busy")))
            app.post_message(StatusChanged(None, Status(ConnectionState.CONNECTING)))
            await pilot.pause(0.05)
            status = app.screen_stack[0].query_one("#status", Static)
            assert status.has_class("state-connecting")
            assert isinstance(app.screen, QuestionScreen)
            await answer(pilot, "secret", secret=True)
            await idle(pilot)

        run(app, script)

    def test_ok_button(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            app.screen.query_one("#answer", Input).value = "123456"
            await pilot.click("#ok")
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers == ["123456"]

    def test_no_portal(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "  "
            await pilot.click("#action")
            await pilot.pause()

        run(app, script)
        assert notes == [("Type a portal to connect to.", "warning")]
        assert interactive(app).calls == []

    def test_bad_portal(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "-x"
            await pilot.click("#action")
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"

    def test_busy_ignores_more_clicks(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            app.action_connect()
            app.action_disconnect()
            await answer(pilot, "123456")
            await idle(pilot)

        run(app, script)
        assert [call[0][0] for call in interactive(app).calls] == ["connect"]

    def test_untrusted_certificate_question(self) -> None:
        question = "The server certificate is not trusted. Do you want to continue(y/n)?"
        app, _notes = make_app(steps=[question])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            screen = await choose(pilot, yes=True)
            assert "(y/n)" not in screen.question
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers == ["y"]

    @pytest.mark.parametrize(("yes", "answers"), [(False, ["n"]), (None, [])])
    def test_certificate_refused(self, yes: bool | None, answers: list[str]) -> None:
        app, notes = make_app(steps=["Do you want to continue(y/n)?"], final="")

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await choose(pilot, yes=yes)
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers[: len(answers)] == answers
        assert notes[-1][1] == "error"

    @pytest.mark.parametrize("yes", [True, False])
    def test_portal_changed(self, yes: bool) -> None:
        remember("old.example.com")
        removed = (
            ["Do you want to continue(y/n)?"],
            "\nSaved user credentials removed successfully\n",
        )
        app, notes = make_app(by_command={"remove-user": removed})

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "new.example.com"
            app.query_one("#username", Input).value = "ali"
            await pilot.click("#action")
            await choose(pilot, yes=yes)
            if yes:
                await answer(pilot, "pw")
                await answer(pilot, "123456")
            await idle(pilot)

        run(app, script)
        commands = [call[0][0] for call in interactive(app).calls]
        if yes:
            assert commands == ["remove-user", "connect"]
            assert notes[-1] == ("Connected to new.example.com", "information")
        else:
            assert commands == []
            assert notes[-1][1] == "error"

    def test_rejected_saved_password_offers_saving(self) -> None:
        keyring = PasswordKeyring(MemoryStore())
        keyring.save("vpn.example.com", "ali", "old")
        rejected = (["username: ", "Password: ", "Password: "], "")
        app, _notes = make_app(keyring=keyring)
        runner = interactive(app)
        scripts = [rejected, (LOGIN, CONNECTED)]
        original = runner.run_interactive

        def run_interactive(args, **kwargs):  # type: ignore[no-untyped-def]
            if args[0] == "connect":
                runner.by_command["connect"] = scripts.pop(0)
            return original(args, **kwargs)

        runner.run_interactive = run_interactive  # type: ignore[method-assign]

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            app.query_one("#username", Input).value = "ali"
            await pilot.click("#action")
            await answer(pilot, "new")  # the saved one was rejected
            await answer(pilot, "123456")
            screen = await choose(pilot, yes=True)
            assert screen.question == "Save the new password in the keyring?"
            await idle(pilot)

        run(app, script)
        assert keyring.lookup("vpn.example.com", "ali") == "new"


class TestDisconnect:
    def test_disconnect(self) -> None:
        app, notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.click("#action")
            screen = await choose(pilot, yes=True)
            assert screen.question == "Disconnect from the VPN?"
            await idle(pilot)

        run(app, script)
        assert notes[-1] == ("Disconnected", "information")

    @pytest.mark.parametrize("yes", [False, None])
    def test_disconnect_refused(self, yes: bool | None) -> None:
        app, notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.press("f3")
            await choose(pilot, yes=yes)
            await pilot.pause(0.05)
            assert not app.busy
            assert action_button(app) == ("Disconnect", True)

        run(app, script)
        assert interactive(app).calls == []
        assert notes == []

    def test_disconnected_meanwhile(self) -> None:
        # The tunnel went down while the question was open: Yes does nothing then.
        app, _notes = make_app(status=STATUS_CONNECTED, settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.press("f3")
            await until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            app.post_message(StatusChanged(app.status, Status(ConnectionState.DISCONNECTED)))
            await pilot.pause(0.05)
            await choose(pilot, yes=True)
            await pilot.pause(0.05)

        run(app, script)
        assert interactive(app).calls == []

    def test_not_connected(self) -> None:
        nothing: tuple[list[str], str] = (
            [],
            "Configuration was not downloaded, cannot be disconnected.\n",
        )
        app, notes = make_app(by_command={"disconnect": nothing}, status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.press("f3")
            await choose(pilot, yes=True)
            await idle(pilot)

        run(app, script)
        assert notes[-1] == ("Not connected.", "warning")

    def test_failure(self) -> None:
        app, notes = make_app(
            by_command={"disconnect": ([], "Error: boom\n")}, status=STATUS_CONNECTED
        )

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.click("#action")
            await choose(pilot, yes=True)
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"


def action_button(app: PardusGPApp) -> tuple[str, bool]:
    """Return the label of the main screen's one action button and whether it can be used."""
    button = app.screen_stack[0].query_one("#action", Button)
    return str(button.label), not button.disabled


def busy_screens(app: PardusGPApp) -> list[BusyScreen]:
    return [screen for screen in app.screen_stack if isinstance(screen, BusyScreen)]


def remember_many(last: str, portals: dict[str, str | None]) -> None:
    """Write a pangpa.xml that knows `portals` (address → username) and last used `last`."""
    sections = "".join(
        f"<Settings\\{address}>"
        + (f"<username>{user}</username>" if user else "")
        + f"</Settings\\{address}>"
        for address, user in portals.items()
    )
    settings = Path.home() / ".GlobalProtect" / "pangpa.xml"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        f"<GlobalProtect><Settings><LastUrl>{last}</LastUrl></Settings>{sections}</GlobalProtect>"
    )


PORTALS = {"a.example.com": "ali", "b.example.com": "veli", "c.example.com": None}


def field(app: PardusGPApp) -> PortalField:
    return app.screen_stack[0].query_one("#portal-field", PortalField)


def prompts(app: PardusGPApp) -> list[str]:
    options = field(app).options
    return [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]


class TestAbout:
    def test_copyright_line(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            assert str(app.query_one("#copyright", Static).render()) == "© TÜBİTAK BİLGEM"

        run(app, script)

    def test_f1_opens_about_once(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.press("f1")
            await until(pilot, lambda: isinstance(app.screen, AboutScreen))
            screen = app.screen
            assert isinstance(screen, AboutScreen)
            assert screen.lines == about_lines("Pardus GP Client", __version__)
            assert "© TÜBİTAK BİLGEM" in screen.lines
            app.action_about()
            await pilot.pause(0.05)
            assert sum(isinstance(s, AboutScreen) for s in app.screen_stack) == 1
            await pilot.press("enter")  # OK has the focus
            await until(pilot, lambda: app.screen is app.screen_stack[0])

        run(app, script)

    def test_click_copyright_and_escape(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.click("#status")  # elsewhere: nothing
            await pilot.pause(0.05)
            assert app.screen is app.screen_stack[0]
            await pilot.click("#copyright")
            await until(pilot, lambda: isinstance(app.screen, AboutScreen))
            await pilot.press("escape")
            await until(pilot, lambda: app.screen is app.screen_stack[0])
            await pilot.click("#copyright")
            await until(pilot, lambda: isinstance(app.screen, AboutScreen))
            await pilot.click("#about-ok")
            await until(pilot, lambda: app.screen is app.screen_stack[0])

        run(app, script)

    @pytest.mark.parametrize("key", ["f4", "f6"])
    def test_click_copyright_on_other_screens(self, key: str) -> None:
        app, _notes = make_app(outputs=ADVANCED_OUTPUTS)

        async def script(pilot: Pilot[None]) -> None:
            await until(pilot, lambda: app.status is not None)
            await pilot.press(key)
            await until(pilot, lambda: isinstance(app.screen, (AdvancedScreen, SettingsScreen)))
            page = app.screen
            await pilot.click("#copyright")
            await until(pilot, lambda: isinstance(app.screen, AboutScreen))
            await pilot.press("escape")
            await until(pilot, lambda: app.screen is page)

        run(app, script)

    def test_f1_while_busy(self) -> None:
        app, _notes = make_app(status=BUSY)

        async def script(pilot: Pilot[None]) -> None:
            await until(pilot, lambda: isinstance(app.screen, BusyScreen))
            await pilot.press("f1")
            await until(pilot, lambda: isinstance(app.screen, AboutScreen))
            await pilot.press("escape")
            await until(pilot, lambda: isinstance(app.screen, BusyScreen))

        run(app, script)


class TestPortalField:
    def test_lists_known_portals_last_used_first(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            assert prompts(app) == [
                "* b.example.com (user veli)",
                "  a.example.com (user ali)",
                "  c.example.com",
            ]
            assert app.query_one("#portal", Input).value == "b.example.com"
            assert app.query_one("#username", Input).value == "veli"
            assert not app.query_one("#portal-toggle", Button).disabled
            assert not field(app).is_open

        run(app, script)

    def test_choose_with_the_mouse(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.click("#portal-toggle")
            assert field(app).is_open
            options = app.query_one("#portal-list", OptionList)
            assert options.highlighted == 0  # the one in the field
            assert options.has_focus
            await pilot.click("#portal-list", offset=(3, 2))  # second row: a.example.com
            await pilot.pause()
            assert not field(app).is_open
            assert app.query_one("#portal", Input).value == "a.example.com"
            assert app.query_one("#username", Input).value == "ali"
            assert app.query_one("#username", Input).has_focus

        run(app, script)

    def test_choose_with_the_keyboard(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).focus()
            await pilot.press("down")
            assert field(app).is_open
            await pilot.press("down", "down", "enter")
            await pilot.pause()
            assert app.query_one("#portal", Input).value == "c.example.com"
            assert app.query_one("#username", Input).value == ""  # none remembered

        run(app, script)

    def test_highlights_the_typed_portal(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "C.example.com"
            await pilot.click("#portal-toggle")
            assert app.query_one("#portal-list", OptionList).highlighted == 2

        run(app, script)

    def test_escape_and_toggle_close_without_change(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.click("#portal-toggle")
            await pilot.press("down", "escape")
            assert not field(app).is_open
            assert app.query_one("#portal", Input).has_focus
            assert app.query_one("#portal", Input).value == "b.example.com"
            await pilot.click("#portal-toggle")
            await pilot.pause(0.3)  # a Button ignores clicks during its 0.2 s press effect
            await pilot.click("#portal-toggle")
            assert not field(app).is_open
            assert app.query_one("#username", Input).value == "veli"

        run(app, script)

    def test_closes_when_focus_leaves(self) -> None:
        remember_many("b.example.com", PORTALS)
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.click("#portal-toggle")
            await pilot.press("tab")
            await pilot.pause()
            assert not field(app).is_open

        run(app, script)

    def test_no_known_portals(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            assert app.query_one("#portal-toggle", Button).disabled
            app.query_one("#portal", Input).focus()
            await pilot.press("down")
            field(app).open()
            assert not field(app).is_open
            field(app).close()
            assert app.query_one("#portal", Input).value == ""

        run(app, script)


class TestControls:
    @pytest.mark.parametrize(
        ("status", "expected", "label"),
        [
            (DISCONNECTED, (True, False), "Connect"),
            (STATUS_CONNECTED, (False, True), "Disconnect"),
            ("GlobalProtect status: OnDemand mode.\n", (True, False), "Connect"),
            # an unknown state allows both: the button connects, F3 still disconnects
            ("GlobalProtect status: Something new\n", (True, True), "Connect"),
        ],
    )
    def test_button_follows_state(
        self, status: str, expected: tuple[bool, bool], label: str
    ) -> None:
        app, _notes = make_app(status=status)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.pause(0.05)
            assert action_button(app) == (label, True)
            assert app.can_connect is expected[0]
            assert app.can_disconnect is expected[1]

        run(app, script)

    def test_one_button_connects_then_disconnects(self) -> None:
        app, notes = make_app(steps=[], settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert action_button(app) == ("Connect", True)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await idle(pilot)
            set_status(app, STATUS_CONNECTED)
            await until(pilot, lambda: action_button(app) == ("Disconnect", True))
            await pilot.pause()  # the panel took the form's place: let the button move
            await pilot.click("#action")
            screen = await choose(pilot, yes=True)
            assert screen.question == "Disconnect from the VPN?"
            await idle(pilot)

        run(app, script)
        assert [call[0][0] for call in interactive(app).calls] == ["connect", "disconnect"]
        assert ("Disconnected", "information") in notes

    def test_other_buttons_are_not_the_action(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            app.on_button_pressed(Button.Pressed(Button(id="other")))
            await pilot.pause(0.05)
            assert not app.busy

        run(app, script)
        assert interactive(app).calls == []

    def test_keys_off_when_not_usable(self) -> None:
        app, _notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.press("f2")
            await pilot.pause(0.05)
            assert app.check_action("connect", ()) is None
            assert app.check_action("disconnect", ()) is True

        run(app, script)
        assert interactive(app).calls == []

    def test_busy_screen_while_connecting(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            assert len(busy_screens(app)) == 1
            assert app.screen_stack[-2] is busy_screens(app)[0]
            assert action_button(app) == ("Connect", False)
            await answer(pilot, "123456")
            await idle(pilot)
            await until(pilot, lambda: not busy_screens(app))
            assert app.screen is app.screen_stack[0]

        run(app, script)

    def test_busy_screen_when_globalprotect_busy(self) -> None:
        app, _notes = make_app(settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            old = app.status
            connecting = Status(ConnectionState.CONNECTING, "Discovering network...")
            app.post_message(StatusChanged(old, connecting))
            await until(pilot, lambda: isinstance(app.screen, BusyScreen))
            assert "Discovering network" in str(
                app.screen.query_one("#busy-message", Static).render()
            )
            assert not app.can_connect and not app.can_disconnect
            await pilot.click("#busy-message")  # clicks do not reach the main screen
            app.action_connect()
            app.post_message(StatusChanged(connecting, Status(ConnectionState.CONNECTED)))
            await until(pilot, lambda: not busy_screens(app))
            assert action_button(app) == ("Disconnect", True)

        run(app, script)
        assert interactive(app).calls == []

    def test_busy_screen_waits_for_open_question(self) -> None:
        app, _notes = make_app(steps=["OTP: "], settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            app.post_message(StatusChanged(app.status, Status(ConnectionState.CONNECTING)))
            await pilot.pause(0.05)
            assert isinstance(app.screen, QuestionScreen)
            assert len(busy_screens(app)) == 1
            await answer(pilot, "123456")
            await idle(pilot)
            app.post_message(StatusChanged(None, Status(ConnectionState.CONNECTED)))
            await until(pilot, lambda: not busy_screens(app))

        run(app, script)


def fake_runner(app: PardusGPApp) -> FakeRunner:
    runner = app.client.runner
    assert isinstance(runner, FakeRunner)
    return runner


def set_status(app: PardusGPApp, output: str | CommandResult | Exception) -> None:
    """Make the next `show --status` answer `output` and poll at once."""
    fake_runner(app).outputs["show --status"] = output
    app.watcher.poll_now()


def status_text(app: PardusGPApp) -> str:
    return str(app.screen_stack[0].query_one("#status", Static).render())


BUSY = CommandResult(
    ("show", "--status"), returncode=1, stdout=fixture("show--status-busy", CLI_BUILD)
)


class TestBusyClient:
    def test_another_program_holds_the_client(self) -> None:
        app, notes = make_app(status=BUSY)

        async def script(pilot: Pilot[None]) -> None:
            await until(pilot, lambda: isinstance(app.screen, BusyScreen))
            assert "busy with another command" in status_text(app)
            status = app.screen_stack[0].query_one("#status", Static)
            assert status.has_class("state-busy")
            assert "busy with another command" in str(
                app.screen.query_one("#busy-message", Static).render()
            )
            assert not app.can_connect and not app.can_disconnect
            set_status(app, DISCONNECTED)
            await until(pilot, lambda: not busy_screens(app))
            assert "Disconnected" in status_text(app)
            assert status.has_class("state-disconnected")
            assert not status.has_class("state-busy")

        run(app, script)
        assert notes == []

    def test_another_user_has_globalprotect(self) -> None:
        # The agent runs for another user (#62): say who, no Connect, no busy cover.
        app, notes = make_app(status=fixture("show--status-other-user", CLI_BUILD))

        async def script(pilot: Pilot[None]) -> None:
            await until(pilot, lambda: app.other_user == "pardus")
            assert "in use by user pardus" in status_text(app)
            assert "Status unknown" not in status_text(app)
            status = app.screen_stack[0].query_one("#status", Static)
            assert status.has_class("state-unknown")
            assert not busy_screens(app)
            assert not app.can_connect and not app.can_disconnect
            assert app.screen_stack[0].query_one("#action", Button).disabled
            await pilot.press("f2")  # does nothing
            assert len(app.screen_stack) == 1
            set_status(app, DISCONNECTED)
            await until(pilot, lambda: "Disconnected" in status_text(app))
            assert app.other_user is None and app.can_connect

        run(app, script)
        assert notes == []

    def test_own_connect_holds_the_client(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#action")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            set_status(app, BUSY)
            await until(pilot, lambda: app.gp_busy)
            assert status_text(app) == "Connecting…"
            assert "Status unknown" not in status_text(app)
            fake_runner(app).outputs["show --status"] = STATUS_CONNECTED
            await answer(pilot, "123456")
            await idle(pilot)
            await until(pilot, lambda: "Connected" in status_text(app))
            await until(pilot, lambda: not busy_screens(app))
            assert not app.gp_busy

        run(app, script)

    def test_status_line_comes_back_after_a_failed_poll(self) -> None:
        # #40: Disconnected → failed poll → Disconnected puts the line back, without a toast.
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            set_status(app, GPCommandFailed("show --status", 1, ""))
            await until(pilot, lambda: "Status unknown" in status_text(app))
            assert app.screen_stack[0].query_one("#status", Static).has_class("state-unknown")
            set_status(app, DISCONNECTED)
            await until(pilot, lambda: "Disconnected" in status_text(app))

        run(app, script)
        assert notes == []


def recorded(name: str) -> str:
    return clean_output(fixture(name, CLI_BUILD))


ADVANCED_OUTPUTS: dict[str, str | CommandResult | BaseException] = {
    "help": recorded("help"),
    "show --version": recorded("show--version"),
    "show --details": recorded("show--details-connected-terminal"),
    "show --statistics": recorded("show--statistics-connected-terminal"),
    "show --host-state": recorded("show--host-state-report"),
    "show --manual-gateway": recorded("show--manual-gateway-one"),
    "show --notification": recorded("show--notification"),
    "show --welcome-page": recorded("show--welcome-page"),
    "show --error": recorded("show--error-none"),
    "show --gp-dir": recorded("show--gp-dir"),
    "show --ssl-only": recorded("show--ssl-only"),
    "resubmit-hip": recorded("resubmit-hip"),
    "collect-log": recorded("collect-log"),
    "set-log --level dump": recorded("set-log--level-debug"),
    "set-preferred-gateway --name GW_EXAMPLE": "Preferred gateway set.\n",  # not recorded yet
    "set-config --ssl-only yes": "\n",
}


def advanced_app(**kwargs: Any) -> tuple[PardusGPApp, Notes]:
    outputs = {**ADVANCED_OUTPUTS, **kwargs.pop("outputs", {})}
    return make_app(outputs=outputs, **kwargs)


def calls(app: PardusGPApp) -> list[str]:
    return [" ".join(args) for args, _timeout in fake_runner(app).calls]


async def open_item(pilot: Pilot[None], item: str) -> Pane:
    """Open the Advanced screen (if needed) and choose `item` from its menu."""
    app = pilot.app
    if not isinstance(app.screen, AdvancedScreen):
        await pilot.press("f4")
        await until(pilot, lambda: isinstance(app.screen, AdvancedScreen))
    menu = app.screen.query_one("#advanced-menu", OptionList)
    menu.highlighted = menu.get_option_index(item)
    menu.focus()
    await pilot.press("enter")
    pane = app.screen.query_one(f"#{item}", Pane)
    await until(pilot, lambda: app.screen.query_one(ContentSwitcher).current == item)
    return pane


def pane_text(pane: Pane) -> str:
    return str(pane.query_one(".pane-text", Static).render())


async def press_button(pilot: Pilot[None], pane: Pane, button_id: str) -> None:
    button = pane.query_one(f"#{button_id}", Button)
    await until(pilot, lambda: not button.disabled)
    button.press()
    await pilot.pause()


class TestAdvancedScreen:
    def test_open_and_back(self) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.press("f4")
            await until(pilot, lambda: isinstance(app.screen, AdvancedScreen))
            assert app.check_action("connect", ()) is False
            assert app.check_action("advanced", ()) is False
            pane = app.screen.query_one("#details", Pane)
            await until(pilot, lambda: "Gateway:" in pane_text(pane))
            await pilot.press("escape")
            await until(pilot, lambda: app.screen is app.screen_stack[0])
            assert app.check_action("advanced", ()) is True
            app.action_advanced()
            await until(pilot, lambda: isinstance(app.screen, AdvancedScreen))
            app.action_advanced()  # not twice
            await pilot.pause()
            assert sum(isinstance(screen, AdvancedScreen) for screen in app.screen_stack) == 1

        run(app, script)

    @pytest.mark.parametrize(
        ("item", "expected"),
        [
            ("details", "Assigned address: 10.0.0.5"),
            ("statistics", "Bytes"),
            ("notifications", "No notifications."),
            ("welcome-page", "No welcome page."),
            ("last-error", "No error remembered."),
            ("directories", "User directory:"),
            ("about", "GlobalProtect 6.2.8-1057"),
        ],
    )
    def test_text_views(self, item: str, expected: str) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, item)
            await until(pilot, lambda: expected in pane_text(pane))

        run(app, script)

    def test_refresh_reads_again(self) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "details")
            await until(pilot, lambda: "Gateway:" in pane_text(pane))
            before = calls(app).count("show --details")
            await pilot.press("f5")
            await until(pilot, lambda: calls(app).count("show --details") == before + 1)
            pane.query_one(".refresh", Button).press()
            await until(pilot, lambda: calls(app).count("show --details") == before + 2)
            await open_item(pilot, "statistics")
            await open_item(pilot, "details")  # already read: not again
            await pilot.pause(0.1)
            assert calls(app).count("show --details") == before + 2

        run(app, script)

    def test_errors_are_shown(self) -> None:
        failure = GPCommandFailed("show --details", 1, "", "boom")
        app, _notes = advanced_app(outputs={"show --details": failure})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "details")
            await until(pilot, lambda: "boom" in pane_text(pane))

        run(app, script)

    def test_host_state_tree(self) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "host-state")
            tree = pane.query_one(Tree)
            await until(pilot, lambda: len(tree.root.children) > 0)
            labels = [str(node.label) for node in tree.root.children]
            assert any(label.startswith("generate-time: ") for label in labels)
            assert any(node.children for node in tree.root.children)  # a branch
            pane.query_one(".refresh", Button).press()
            await until(pilot, lambda: len(tree.root.children) > 0)

        run(app, script)

    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            (recorded("show--host-state"), "No host information has been collected."),
            (GPCommandFailed("show --host-state", 1, "", "boom"), "boom"),
        ],
    )
    def test_host_state_without_report(self, output: str | BaseException, expected: str) -> None:
        app, _notes = advanced_app(outputs={"show --host-state": output})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "host-state")
            tree = pane.query_one(Tree)
            await until(pilot, lambda: expected in str(tree.root.label))
            assert not tree.root.children

        run(app, script)

    def test_prefer_gateway(self) -> None:
        app, notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "gateways")
            options = pane.query_one("#gateway-list", OptionList)
            await until(
                pilot,
                lambda: options.option_count == 1 and not options.get_option_at_index(0).disabled,
            )
            assert "GW_EXAMPLE" in str(options.get_option_at_index(0).prompt)
            await press_button(pilot, pane, "prefer")
            screen = await choose(pilot, yes=False)
            assert screen.question == "Make GW_EXAMPLE the preferred gateway?"
            assert "set-preferred-gateway --name GW_EXAMPLE" not in calls(app)
            options.focus()
            await pilot.press("enter")  # Enter on a gateway is Make preferred too
            await choose(pilot, yes=True)
            await idle(pilot)
            await until(pilot, lambda: ("Preferred gateway: GW_EXAMPLE", "information") in notes)
            assert "set-preferred-gateway --name GW_EXAMPLE" in calls(app)

        run(app, script)

    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            ("Name  Address  Preferred\n---\n", "No manual gateways."),
            (GPCommandFailed("show --manual-gateway", 1, "", "boom"), "boom"),
        ],
    )
    def test_no_gateways(self, output: str | BaseException, expected: str) -> None:
        app, _notes = advanced_app(outputs={"show --manual-gateway": output})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "gateways")
            options = pane.query_one("#gateway-list", OptionList)
            await until(pilot, lambda: expected in str(options.get_option_at_index(0).prompt))
            assert pane.query_one("#prefer", Button).disabled
            pane.query_one(".refresh", Button).press()
            await pilot.pause(0.1)

        run(app, script)

    def test_ssl_only_locked(self) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "ssl-only")
            value = pane.query_one("#ssl-only-value", Static)
            await until(pilot, lambda: "does not allow" in str(value.render()))
            assert pane.query_one("#ssl-on", Button).disabled
            assert pane.query_one("#ssl-off", Button).disabled

        run(app, script)

    def test_ssl_only_turn_on(self) -> None:
        app, notes = advanced_app(outputs={"show --ssl-only": "no\n"})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "ssl-only")
            assert pane.query_one("#ssl-off", Button).disabled
            await press_button(pilot, pane, "ssl-on")
            await choose(pilot, yes=True)
            await idle(pilot)
            await until(pilot, lambda: ("SSL only turned on", "information") in notes)
            pane.query_one(".refresh", Button).press()
            await pilot.pause(0.1)

        run(app, script)
        assert "set-config --ssl-only yes" in calls(app)

    def test_ssl_only_error(self) -> None:
        failure = GPCommandFailed("show --ssl-only", 1, "", "boom")
        app, _notes = advanced_app(outputs={"show --ssl-only": failure})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "ssl-only")
            value = pane.query_one("#ssl-only-value", Static)
            await until(pilot, lambda: "boom" in str(value.render()))

        run(app, script)

    @pytest.mark.parametrize(
        ("item", "button", "question", "command", "message"),
        [
            (
                "resubmit-hip",
                "resubmit-hip-choice-0",
                "Send the HIP report again?",
                "resubmit-hip",
                "HIP report sent.",
            ),
            (
                "client-log",
                "client-log-choice-1",
                "Set GlobalProtect's log level to dump?",
                "set-log --level dump",
                "GlobalProtect's log level is now dump.",
            ),
            (
                "collect-log",
                "collect-log-choice-0",
                "Save a support archive?",
                "collect-log",
                "Support archive saved: /home/pardus/.GlobalProtect/GlobalProtectLogs.tgz",
            ),
        ],
    )
    def test_actions_ask_first(
        self, item: str, button: str, question: str, command: str, message: str
    ) -> None:
        app, notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, item)
            await press_button(pilot, pane, button)
            screen = await choose(pilot, yes=None)
            assert screen.question == question
            await pilot.pause(0.05)
            assert command not in calls(app)
            await press_button(pilot, pane, button)
            await choose(pilot, yes=True)
            await until(pilot, lambda: any(message in note for note, _sev in notes))
            await idle(pilot)
            assert not busy_screens(app)

        run(app, script)
        assert calls(app).count(command) == 1

    def test_action_under_busy_notice(self) -> None:
        app, _notes = advanced_app()
        seen: list[str] = []

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "resubmit-hip")
            original = app.client.resubmit_hip

            def slow() -> CommandResult:
                seen.extend(type(screen).__name__ for screen in app.screen_stack)
                return original()

            app.client.resubmit_hip = slow  # type: ignore[method-assign]
            await press_button(pilot, pane, "resubmit-hip-choice-0")
            await choose(pilot, yes=True)
            await idle(pilot)
            await until(pilot, lambda: not busy_screens(app))
            assert isinstance(app.screen, AdvancedScreen)

        run(app, script)
        assert "BusyScreen" in seen

    def test_action_error(self) -> None:
        app, notes = advanced_app(status=DISCONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "rediscover")
            await press_button(pilot, pane, "rediscover-choice-0")
            await choose(pilot, yes=True)
            await until(pilot, lambda: bool(notes) and notes[-1][1] == "error")
            assert "not connected" in notes[-1][0]
            await idle(pilot)

        run(app, script)
        assert not any(call.startswith("rediscover") for call in calls(app))

    def test_rediscover_asks_for_the_otp(self) -> None:
        app, notes = advanced_app(
            status=STATUS_CONNECTED,
            steps=["OTP: "],
            by_command={"rediscover-network": (["OTP: "], CONNECTED)},
        )

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "rediscover")
            await press_button(pilot, pane, "rediscover-choice-0")
            await choose(pilot, yes=True)
            await answer(pilot, "123456", secret=True)
            await until(
                pilot,
                lambda: (
                    (
                        "Connected again after rediscovering the network.",
                        "information",
                    )
                    in notes
                ),
            )
            await idle(pilot)

        run(app, script)
        assert interactive(app).answers == ["123456"]

    def test_remove_saved_credentials(self) -> None:
        remember("vpn.example.com")
        keyring = PasswordKeyring(MemoryStore())
        keyring.save("vpn.example.com", "ali", "secret")
        removed: tuple[list[str], str] = ([], "Saved user credentials removed successfully\n")
        app, notes = advanced_app(keyring=keyring, by_command={"remove-user": removed})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "remove-user")
            await press_button(pilot, pane, "remove-user-choice-0")
            screen = await choose(pilot, yes=True)
            assert screen.question == "Clear the saved credentials and disconnect?"
            await until(pilot, lambda: ("Saved credentials cleared.", "information") in notes)
            await idle(pilot)

        run(app, script)
        assert keyring.lookup("vpn.example.com", "ali") is None

    def test_import_certificate(self, tmp_path: Path) -> None:
        certificate = tmp_path / "me.p12"
        certificate.write_bytes(b"not really")
        imported = (["Passphrase: "], "Import certificate is successful\n")
        app, notes = advanced_app(by_command={"import-certificate": imported})

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "import-certificate")
            await press_button(pilot, pane, "import-certificate-choice-0")
            await pilot.pause()
            assert notes[-1] == ("Type the certificate file to import.", "warning")
            pane.query_one("#certificate-path", Input).value = str(tmp_path / "missing.p12")
            await press_button(pilot, pane, "import-certificate-choice-0")
            await choose(pilot, yes=True)
            await until(pilot, lambda: notes[-1][1] == "error")
            await idle(pilot)
            pane.query_one("#certificate-path", Input).value = str(certificate)
            await press_button(pilot, pane, "import-certificate-choice-0")
            screen = await choose(pilot, yes=True)
            assert screen.question == f"Import the certificate {certificate}?"
            await answer(pilot, "pass", secret=True)
            await until(pilot, lambda: ("Certificate imported.", "information") in notes)
            await idle(pilot)

        run(app, script)

    def test_no_second_action_while_busy(self) -> None:
        app, _notes = advanced_app()

        async def script(pilot: Pilot[None]) -> None:
            pane = await open_item(pilot, "resubmit-hip")
            app.set_busy(True, "x")
            pane.confirm_and_run("q", "m", lambda: resubmit_hip(app.client))
            await pilot.pause(0.05)
            assert not any(isinstance(s, ConfirmScreen) for s in app.screen_stack)
            app.set_busy(False)
            await press_button(pilot, pane, "resubmit-hip-choice-0")
            await until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            app.busy = True  # something else started meanwhile
            await choose(pilot, yes=True)
            await pilot.pause(0.05)
            app.busy = False

        run(app, script)
        assert "resubmit-hip" not in calls(app)


class TestWhenFree:
    def test_retries_while_busy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("pardus_gp.frontend.time.sleep", lambda _s: None)
        answers: list[object] = [GPBusy("x", 1, "", "busy"), GPBusy("x", 1, "", "busy"), "ok"]

        def call() -> str:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return str(answer)

        assert when_free(call) == "ok"

    def test_gives_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("pardus_gp.frontend.time.sleep", lambda _s: None)
        tries: list[int] = []

        def call() -> str:
            tries.append(1)
            raise GPBusy("x", 1, "", "busy")

        with pytest.raises(GPBusy):
            when_free(call)
        assert len(tries) == 4


async def open_settings(pilot: Pilot[None]) -> SettingsScreen:
    await ready(pilot)
    await pilot.press("f6")
    await until(pilot, lambda: isinstance(pilot.app.screen, SettingsScreen))
    screen = pilot.app.screen
    assert isinstance(screen, SettingsScreen)
    return screen


async def pick(pilot: Pilot[None], screen: SettingsScreen, select_id: str, value: str) -> None:
    screen.query_one(f"#{select_id}", Select).value = value
    await pilot.pause(0.1)


class TestSettingsScreen:
    def test_open_and_back(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            screen = await open_settings(pilot)
            assert app.check_action("settings", ()) is False
            assert screen.query_one("#language", Select).value == "system"
            assert screen.query_one("#theme", Select).value == "system"
            assert screen.query_one("#notifications", Switch).value is True
            assert str(settings_path()) in str(screen.query_one("#settings-file", Static).render())
            await pilot.press("escape")
            await until(pilot, lambda: app.screen is app.screen_stack[0])
            assert app.check_action("settings", ()) is True
            app.action_settings()
            await until(pilot, lambda: isinstance(app.screen, SettingsScreen))
            app.action_settings()  # not twice
            await pilot.pause()
            assert sum(isinstance(s, SettingsScreen) for s in app.screen_stack) == 1
            await pilot.press("f6")
            await until(pilot, lambda: app.screen is app.screen_stack[0])

        run(app, script)
        assert not settings_path().exists()  # nothing changed, nothing written

    def test_theme_applies_now_and_is_saved(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            assert app.theme == "textual-light"
            screen = await open_settings(pilot)
            await pick(pilot, screen, "theme", "dark")
            assert app.theme == "textual-dark"
            assert app.theme_choice == "dark"
            await pick(pilot, screen, "theme", "dark")  # the same again: no change

        run(app, script)
        assert load_settings().theme == "dark"

    def test_notifications(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            screen = await open_settings(pilot)
            screen.query_one("#notifications", Switch).value = False
            await pilot.pause(0.1)
            assert not app.settings.notifications_enabled
            await pilot.press("escape")
            notes.clear()
            set_status(app, STATUS_CONNECTED)
            await until(pilot, lambda: "Connected" in status_text(app))
            await pilot.pause(0.1)
            assert notes == []  # no pop-up

        run(app, script)
        assert load_settings().notifications == "off"

    @pytest.mark.parametrize("yes", [True, False])
    def test_language_offers_a_restart(self, yes: bool) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            screen = await open_settings(pilot)
            await pick(pilot, screen, "language", "tr")
            dialog = await choose(pilot, yes=yes)
            assert dialog.question == "Restart Pardus GP Client now?"

        run(app, script)
        assert app.restart is yes
        assert load_settings().language == "tr"

    def test_language_under_lang_option(self) -> None:
        app, notes = make_app(language="en")

        async def script(pilot: Pilot[None]) -> None:
            screen = await open_settings(pilot)
            await pick(pilot, screen, "language", "tr")
            await until(pilot, lambda: bool(notes))
            assert "--lang en" in notes[-1][0]
            assert not any(isinstance(s, ConfirmScreen) for s in app.screen_stack)

        run(app, script)
        assert load_settings().language == "tr"
        assert not app.restart

    def test_not_saved(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(blocker))  # its folder cannot be made
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            screen = await open_settings(pilot)
            screen.query_one("#notifications", Switch).value = False
            await until(pilot, lambda: bool(notes) and notes[-1][1] == "error")
            assert notes[-1][0].startswith("Settings not saved: ")
            assert app.settings.notifications_enabled

        run(app, script)


class TestTheme:
    def test_follows_the_desktop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("pardus_gp.tui.app.desktop_color_scheme", lambda: "dark")
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert app.theme == "textual-dark"
            app._post_scheme("light")  # as the monitor's thread does
            await until(pilot, lambda: app.theme == "textual-light")
            app.set_theme_choice("dark")
            app.post_message(DesktopSchemeChanged(None))
            await pilot.pause(0.1)
            assert app.theme == "textual-dark"  # a fixed theme ignores the desktop

        run(app, script)

    @pytest.mark.parametrize(
        ("saved", "option", "expected"),
        [
            ("dark", None, "textual-dark"),
            ("dark", "light", "textual-light"),
            ("system", None, "textual-light"),
        ],
    )
    def test_option_over_setting(self, saved: str, option: str | None, expected: str) -> None:
        app, _notes = make_app(settings=Settings(theme=saved), theme=option)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert app.theme == expected

        run(app, script)


class TestRunTui:
    def test_runs_the_app(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ran: list[PardusGPApp] = []
        monkeypatch.setattr(PardusGPApp, "run", lambda self: ran.append(self))
        keyring = PasswordKeyring(MemoryStore())
        assert run_tui(keyring=keyring, settings=Settings(), theme="dark", language="tr") is False
        assert ran[0].keyring is keyring
        assert ran[0].theme_choice == "dark"
        assert ran[0].language_override == "tr"

    def test_restart(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def run(self: PardusGPApp) -> None:
            self.restart = True

        monkeypatch.setattr(PardusGPApp, "run", run)
        assert run_tui() is True

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(PardusGPApp, "run", lambda self: None)
        run_tui()


LOADED = datetime(2026, 12, 16, 9, 42, 30)  # the panel's clock when the details are read


def panel(app: PardusGPApp) -> ConnectionPanel:
    return app.screen_stack[0].query_one("#panel", ConnectionPanel)


def panel_values(app: PardusGPApp) -> dict[str, str]:
    rows = ("portal", "gateway", "ip", "dns", "suffixes", "since")
    return {row: str(panel(app).query_one(f"#panel-{row}", Static).render()) for row in rows}


def error_shown(app: PardusGPApp) -> bool:
    return bool(panel(app).query_one("#panel-error", Static).display)


def form_shown(app: PardusGPApp) -> bool:
    return bool(app.screen_stack[0].query_one("#form").display)


async def read_details(pilot: Pilot[None], now: datetime = LOADED) -> None:
    """Read the details again (F5) with the panel's clock at `now`, and wait for them."""
    app = pilot.app
    assert isinstance(app, PardusGPApp)
    panel(app).clock = lambda: now
    await pilot.press("f5")
    await until(pilot, lambda: not panel(app).loading)


class TestConnectionPanel:
    """While connected the login form gives way to the connection panel (#48)."""

    def test_shows_the_recorded_details(self) -> None:
        remember_many("vpn.example.com", {"vpn.example.com": "ali"})
        app, _notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert panel(app).display
            assert not form_shown(app)
            assert app.screen_stack[0].query_one("#action").has_focus
            await read_details(pilot)
            assert panel_values(app) == {
                "portal": "vpn.example.com",
                "gateway": "vpn.example.com (192.0.2.10)",
                "ip": "10.0.0.5",
                "dns": "10.0.0.53, 10.0.0.54",
                "suffixes": "corp.example, lab.example",
                "since": "09:42 (0:00:12)",
            }
            panel(app).clock = lambda: LOADED + timedelta(minutes=1)
            panel(app).tick()
            assert panel_values(app)["since"] == "09:42 (0:01:12)"
            panel(app).clock = lambda: LOADED + timedelta(days=1)
            panel(app).tick()
            assert panel_values(app)["since"] == "2026-12-16 09:42 (24:00:12)"

        run(app, script)

    def test_read_once_then_on_f5(self) -> None:
        app, _notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await until(pilot, lambda: not panel(app).loading)
            assert calls(app).count("show --details") == 1
            set_status(app, STATUS_CONNECTED)  # the same state again: no new read
            await pilot.pause(0.1)
            assert calls(app).count("show --details") == 1
            await read_details(pilot)
            assert calls(app).count("show --details") == 2

        run(app, script)

    def test_form_back_after_disconnect(self) -> None:
        app, _notes = make_app(status=STATUS_CONNECTED, settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert not form_shown(app)
            set_status(app, DISCONNECTED)
            await until(pilot, lambda: form_shown(app))
            assert not panel(app).display
            assert app.screen_stack[0].query_one("#portal").has_focus
            await pilot.press("f5")  # no panel, no refresh
            await pilot.pause(0.05)
            assert calls(app).count("show --details") == 1

        run(app, script)

    def test_disconnected_has_no_refresh_key(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            assert form_shown(app)
            assert not panel(app).display
            keys = [key.description for key in app.screen.query(FooterKey)]
            assert "Refresh" not in keys
            assert app.check_action("refresh", ()) is False
            await pilot.press("f5")
            await pilot.pause(0.05)
            assert "show --details" not in calls(app)

        run(app, script)

    def test_portal_from_the_form_when_unknown(self) -> None:
        app, _notes = make_app(status=STATUS_CONNECTED)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await until(pilot, lambda: not panel(app).loading)
            assert panel_values(app)["portal"] == "-"  # GlobalProtect knows none, the form is empty
            app.screen_stack[0].query_one("#portal", Input).value = "typed.example.com"
            await read_details(pilot)
            assert panel_values(app)["portal"] == "typed.example.com"

        run(app, script)

    def test_empty_values(self) -> None:
        empty = "Gateway Name: \nAssigned IP Address: \nUptime(sec): \n"
        app, _notes = make_app(status=STATUS_CONNECTED, outputs={"show --details": empty})

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await until(pilot, lambda: not panel(app).loading)
            values = panel_values(app)
            assert (values["gateway"], values["ip"], values["since"]) == ("-", "-", "-")
            # No assigned address: NetworkManager is not asked (#60).
            assert values["dns"] == values["suffixes"] == "-"
            panel(app).tick()
            assert panel_values(app)["since"] == "-"

        run(app, script)

    def test_read_fails(self) -> None:
        failure = GPCommandFailed("show --details", 1, "", "boom")
        app, _notes = make_app(status=STATUS_CONNECTED, outputs={"show --details": failure})

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await until(pilot, lambda: not panel(app).loading)
            error = panel(app).query_one("#panel-error", Static)
            assert error_shown(app)
            assert str(error.render()).startswith("Details not read: ")
            assert "boom" in str(error.render())
            values = panel_values(app)
            shown = ("gateway", "ip", "dns", "suffixes", "since")
            assert {values[row] for row in shown} == {"-"}
            fake_runner(app).outputs["show --details"] = recorded(
                "show--details-connected-terminal"
            )
            await read_details(pilot)
            assert not error_shown(app)
            assert panel_values(app)["ip"] == "10.0.0.5"

        run(app, script)

    def test_read_ends_after_the_app(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)

        run(app, script)
        details = ConnectionDetails(assigned_ip="10.0.0.5")
        app._show_details((), details)  # nothing to show it in: no error
        app._show_details_error(GPCommandFailed("show --details", 1, ""))


SMALL = (80, 24)


async def layout_problems(pilot: Pilot[None]) -> list[str]:
    """Return what does not fit at 80x24 (#50) on the main, Advanced and Settings screens.

    On each: the copyright line sits on the footer and every other widget lies above it, inside
    the screen; the screen does not scroll; each shown key has a footer entry inside the screen,
    none over another. The main screen shows its form, then (connected) its panel (#48); no header
    icon; the Advanced menu does not scroll. Empty means it all fits.
    """
    app = pilot.app
    assert isinstance(app, PardusGPApp)
    await until(pilot, lambda: app.status is not None)
    problems: list[str] = []
    width, height = SMALL

    async def page(name: str, required: tuple[str, ...]) -> None:
        await pilot.pause()  # the footer lays its keys out again after the bindings change
        screen = app.screen
        copyright_line = screen.query("#copyright")
        if not copyright_line or copyright_line.first().region != (0, height - 2, width, 1):
            problems.append(f"{name}: no copyright line on the footer")
            return
        above = height - 2
        for widget in screen.query("*"):
            in_footer = isinstance(widget, Footer) or any(
                isinstance(ancestor, Footer) for ancestor in widget.ancestors
            )
            region = widget.region
            shown = widget.display and widget.visible and region.area
            if in_footer or widget.id == "copyright" or not shown:
                continue
            if region.right > width or region.bottom > above:
                problems.append(f"{name}: {widget!r} at {region}")
        problems.extend(
            f"{name}: {selector} not shown"
            for selector in required
            if not screen.query_one(selector).region.area
        )
        if screen.max_scroll_x or screen.max_scroll_y:
            problems.append(f"{name}: the screen scrolls")
        if any(icon.display for icon in screen.query("HeaderIcon")):
            problems.append(f"{name}: header icon shown")
        keys = list(screen.query(FooterKey))
        shown_keys = [b for b in screen.active_bindings.values() if b.binding.show]
        if len(keys) != len(shown_keys):
            problems.append(f"{name}: {len(keys)} footer keys for {len(shown_keys)} bindings")
        problems.extend(
            f"{name}: key {key.description!r} at {key.region}"
            for key in keys
            if not key.region.area or key.region.right > width or key.region.bottom > height
        )
        regions = sorted(key.region for key in keys)
        problems.extend(
            f"{name}: footer keys overlap at {right}"
            for left, right in itertools.pairwise(regions)
            if right.x < left.right
        )

    await page(
        "main", ("#status", "#portal", "#portal-toggle", "#username", "#remember", "#action")
    )
    await pilot.press("f4")
    await page("advanced", ("#advanced-menu",))
    menu = app.screen.query_one("#advanced-menu", OptionList)
    if menu.max_scroll_y:
        problems.append("advanced: the menu scrolls")
    await pilot.press("escape", "f6")
    await page("settings", ("#language", "#theme", "#notifications"))
    await pilot.press("escape")
    set_status(app, STATUS_CONNECTED)
    await until(pilot, lambda: bool(panel(app).display) and not panel(app).loading)
    rows = (
        "#panel-portal",
        "#panel-gateway",
        "#panel-ip",
        "#panel-dns",
        "#panel-suffixes",
        "#panel-since",
    )
    await page("connected", ("#status", *rows, "#action"))
    return problems


def small_terminal_problems() -> list[str]:
    """Return `layout_problems` of a new app at 80x24 in the active language."""
    app, _notes = make_app(outputs=ADVANCED_OUTPUTS)
    problems: list[str] = []

    async def main() -> None:
        async with app.run_test(size=SMALL) as pilot:
            problems.extend(await layout_problems(pilot))

    asyncio.run(main())
    return problems


# Turkish labels are translated when the app's modules load, so a new interpreter checks them.
TURKISH_SCRIPT = """
import sys
sys.modules["gi"] = None  # no keyring, no desktop theme
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from pardus_gp import set_language
set_language("tr", localedir=Path(sys.argv[2]))
import test_tui
print("\\n".join(test_tui.small_terminal_problems()))
"""


class TestSmallTerminal:
    """Everything fits a standard 80x24 terminal (#50)."""

    def test_english(self) -> None:
        assert small_terminal_problems() == []

    def test_turkish(self, locale_dir: Path, tmp_path: Path) -> None:
        env = {**os.environ, "HOME": str(tmp_path), "LANGUAGE": "tr"}
        result = subprocess.run(  # noqa: S603 - our own interpreter and script
            [sys.executable, "-c", TURKISH_SCRIPT, str(Path(__file__).parent), str(locale_dir)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == ""

    def test_no_command_palette(self) -> None:
        async def script(pilot: Pilot[None]) -> None:
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert pilot.app.screen is pilot.app.screen_stack[0]

        app, _notes = make_app()
        run(app, script)

    def test_every_full_screen_has_the_frame(self) -> None:
        """Every screen of the app is a dialog or a `PageScreen`, with the copyright line."""
        import pardus_gp.tui.advanced
        import pardus_gp.tui.screens
        import pardus_gp.tui.settings  # noqa: F401 - load every screen class

        def subclasses(cls: type[Screen[Any]]) -> Iterator[type[Screen[Any]]]:
            for sub in cls.__subclasses__():
                yield sub
                yield from subclasses(sub)

        ours = [cls for cls in subclasses(Screen) if cls.__module__.startswith("pardus_gp.")]
        assert {AdvancedScreen, SettingsScreen, AboutScreen} <= set(ours)
        assert [cls for cls in ours if not issubclass(cls, (ModalScreen, PageScreen))] == []
