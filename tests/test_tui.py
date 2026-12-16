# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the terminal app (pardus_gp.tui, #37), headless with Textual's Pilot and fakes."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.widgets import Button, Checkbox, Input, OptionList, Static

from fakes import CLI_BUILD, FakeRunner, ScriptedInteractiveRunner, fixture
from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPCommandFailed
from pardus_gp.frontend import about_lines
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import CommandResult, ConnectionState, Status
from pardus_gp.settings import Settings
from pardus_gp.tui import bridge, run_tui
from pardus_gp.tui.app import PardusGPApp, StatusChanged, StatusFailed
from pardus_gp.tui.screens import AboutScreen, BusyScreen, ConfirmScreen, QuestionScreen
from pardus_gp.tui.widgets import PortalField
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
) -> tuple[PardusGPApp, Notes]:
    runner = FakeRunner({"help": HELP, "show --version": "6.2.8-1057\n", "show --status": status})
    interactive = ScriptedInteractiveRunner(
        LOGIN if steps is None else steps,
        final,
        by_command={"disconnect": GONE, **(by_command or {})},
    )
    app = PardusGPApp(
        client=GlobalProtect(runner, interactive_runner=interactive),
        keyring=PasswordKeyring(MemoryStore()) if keyring is None else keyring,
        settings=Settings() if settings is None else settings,
        event_log=None,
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
    """Wait for the first status."""
    await until(pilot, lambda: pilot.app.status is not None)  # type: ignore[attr-defined]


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

    def test_quit_button(self) -> None:
        app, _notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            await pilot.click("#quit")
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
            await pilot.click("#connect")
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
            await pilot.click("#connect")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            await pilot.click("#cancel")
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"

    def test_status_while_dialog_open(self) -> None:
        app, _notes = make_app(steps=["Password: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#connect")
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
            await pilot.click("#connect")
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
            await pilot.click("#connect")
            await pilot.pause()

        run(app, script)
        assert notes == [("Type a portal to connect to.", "warning")]
        assert interactive(app).calls == []

    def test_bad_portal(self) -> None:
        app, notes = make_app()

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "-x"
            await pilot.click("#connect")
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"

    def test_busy_ignores_more_clicks(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#connect")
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
            await pilot.click("#connect")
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
            await pilot.click("#connect")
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
            await pilot.click("#connect")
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
            await pilot.click("#connect")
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
            await pilot.click("#disconnect")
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
            assert buttons(app) == (False, True)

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
            await pilot.click("#disconnect")
            await choose(pilot, yes=True)
            await idle(pilot)

        run(app, script)
        assert notes[-1][1] == "error"


def buttons(app: PardusGPApp) -> tuple[bool, bool]:
    """Return whether Connect and Disconnect can be used."""
    main = app.screen_stack[0]
    return (
        not main.query_one("#connect", Button).disabled,
        not main.query_one("#disconnect", Button).disabled,
    )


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
        ("status", "expected"),
        [
            (DISCONNECTED, (True, False)),
            (STATUS_CONNECTED, (False, True)),
            ("GlobalProtect status: OnDemand mode.\n", (True, False)),
            ("GlobalProtect status: Something new\n", (True, True)),
        ],
    )
    def test_buttons_follow_state(self, status: str, expected: tuple[bool, bool]) -> None:
        app, _notes = make_app(status=status)

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            await pilot.pause(0.05)
            assert buttons(app) == expected
            assert app.can_connect is expected[0]
            assert app.can_disconnect is expected[1]

        run(app, script)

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
            await pilot.click("#connect")
            await until(pilot, lambda: isinstance(app.screen, QuestionScreen))
            assert len(busy_screens(app)) == 1
            assert app.screen_stack[-2] is busy_screens(app)[0]
            assert buttons(app) == (False, False)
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
            assert buttons(app) == (False, True)

        run(app, script)
        assert interactive(app).calls == []

    def test_busy_screen_waits_for_open_question(self) -> None:
        app, _notes = make_app(steps=["OTP: "], settings=Settings(notifications="off"))

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#connect")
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

    def test_own_connect_holds_the_client(self) -> None:
        app, _notes = make_app(steps=["OTP: "])

        async def script(pilot: Pilot[None]) -> None:
            await ready(pilot)
            app.query_one("#portal", Input).value = "vpn.example.com"
            await pilot.click("#connect")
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


class TestBridge:
    class Host:
        def __init__(self, running: bool) -> None:
            self.is_running = running
            self.screens: list[Any] = []

        def call_from_thread(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            return callback(*args, **kwargs)

        def push_screen(self, screen: Any, callback: Callable[[Any], None] | None = None) -> Any:
            self.screens.append(screen)
            return None

    def test_app_gone_gives_none(self) -> None:
        host = self.Host(running=False)
        assert bridge.wait_for_dialog(host, lambda: "dialog") is None
        assert host.screens == ["dialog"]

    def test_terminal(self) -> None:
        host = self.Host(running=False)
        terminal = bridge.ScreenTerminal(host, lambda message, prompt, secret: (message, prompt))
        assert terminal.available() is False
        terminal.say("Hello")
        assert terminal.ask("Password: ", secret=True) is None
        assert host.screens == [("Hello", "Password:")]

    @pytest.mark.parametrize(
        ("question", "shown"),
        [
            ("Save it? [y/N] ", "Save it?"),
            ("Do you want to continue(y/n)?", "Do you want to continue"),
            ("Plain question?", "Plain question?"),
        ],
    )
    def test_strip_yes_no(self, question: str, shown: str) -> None:
        assert bridge.strip_yes_no(question) == shown


class TestRunTui:
    def test_runs_the_app(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ran: list[PardusGPApp] = []
        monkeypatch.setattr(PardusGPApp, "run", lambda self: ran.append(self))
        keyring = PasswordKeyring(MemoryStore())
        run_tui(keyring=keyring, settings=Settings(theme="dark"))
        assert ran[0].keyring is keyring
        assert ran[0].settings.theme == "dark"

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(PardusGPApp, "run", lambda self: None)
        run_tui()
