# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the ``pardus-gp`` command (pardus_gp.cli)."""

import io
import json
import os
import runpy
import select
import sys
import time
from pathlib import Path

import pytest

from fakes import CLI_BUILD, FakeRunner, ScriptedInteractiveRunner, conversation, fixture
from pardus_gp import get_language
from pardus_gp.challenge import Prompt, PromptKind
from pardus_gp.cli import TerminalAuth, TtyTerminal, main
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPChallengeCancelled, GPChallengeRequired
from pardus_gp.models import CommandResult
from pardus_gp.parser import clean_output
from pardus_gp.settings import Settings, load_settings, save_settings, settings_path

CLI_HELP = (
    "  connect --portal <gp-portal>\n  disconnect\n  import-certificate\n  remove-user\n"
    "  set-config\n  show\n"
)
CONNECTED = "\nConnecting...\nConnected\n"


class FakeTerminal:
    """Answers questions from a list (None = cancel) and records what was asked and shown."""

    def __init__(self, *answers: str | None, available: bool = True) -> None:
        self.answers = list(answers)
        self.is_available = available
        self.asked: list[tuple[str, bool]] = []
        self.said: list[str] = []

    def available(self) -> bool:
        return self.is_available

    def ask(self, prompt: str, *, secret: bool) -> str | None:
        self.asked.append((prompt, secret))
        return self.answers.pop(0)

    def say(self, text: str) -> None:
        self.said.append(text)


def make_client(
    outputs: dict[str, str | CommandResult | BaseException] | None = None,
    steps: list[str] | None = None,
    final: str = CONNECTED,
) -> GlobalProtect:
    runner = FakeRunner(
        {
            "help": CLI_HELP,
            "show --version": fixture("show--version", CLI_BUILD),
            **(outputs or {}),
        }
    )
    return GlobalProtect(runner, interactive_runner=ScriptedInteractiveRunner(steps or [], final))


def scripted(client: GlobalProtect) -> ScriptedInteractiveRunner:
    runner = client.interactive_runner
    assert isinstance(runner, ScriptedInteractiveRunner)
    return runner


def remember(portal: str) -> None:
    """Write a pangpa.xml whose last-used portal is `portal` into the (test) home folder."""
    settings = Path.home() / ".GlobalProtect" / "pangpa.xml"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        f"<GlobalProtect><Settings><LastUrl>{portal}</LastUrl></Settings>"
        f"<Settings\\{portal}><username>ali</username></Settings\\{portal}></GlobalProtect>"
    )


def run(
    capsys: pytest.CaptureFixture[str],
    *argv: str,
    client: GlobalProtect | None = None,
    terminal: FakeTerminal | None = None,
) -> tuple[int, str, str]:
    code = main(
        list(argv),
        client=make_client() if client is None else client,
        terminal=FakeTerminal() if terminal is None else terminal,
    )
    out, err = capsys.readouterr()
    return code, out, err


class TestStatus:
    def test_text(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --status": fixture("show--status-ondemand", CLI_BUILD)})
        assert run(capsys, "status", client=client) == (
            0,
            "Status: Disconnected (OnDemand mode.)\n",
            "",
        )

    @pytest.mark.parametrize("flag", ["-m", "--machine-readable"])
    def test_json(self, capsys: pytest.CaptureFixture[str], flag: str) -> None:
        client = make_client({"show --status": fixture("show--status", CLI_BUILD)})
        code, out, _err = run(capsys, flag, "status", client=client)
        assert code == 0
        assert json.loads(out) == {
            "schema": 1,
            "type": "status",
            "state": "disconnected",
            "text": "Disconnected",
        }

    def test_json_from_python(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --status": fixture("show--status", CLI_BUILD)})
        assert main(["status"], machine_readable=True, client=client) == 0
        assert json.loads(capsys.readouterr().out)["type"] == "status"

    def test_ui_build(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = GlobalProtect(FakeRunner({}, default=fixture("show--status")))
        code, out, err = run(capsys, "status", client=client)
        assert (code, out) == (1, "")
        assert err.startswith("pardus-gp: error: This GlobalProtect client does not support")

    def test_ui_build_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = GlobalProtect(FakeRunner({}, default=fixture("show--status")))
        code, out, err = run(capsys, "-m", "status", client=client)
        assert (code, err) == (1, "")
        assert json.loads(out)["error"]["code"] == "command_unavailable"


class TestColor:
    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    def run_on_tty(self, monkeypatch: pytest.MonkeyPatch) -> str:
        stdout = self.Tty()
        monkeypatch.setattr(sys, "stdout", stdout)
        client = make_client({"show --status": "GlobalProtect status: Connected\n"})
        assert main(["status"], client=client, terminal=FakeTerminal()) == 0
        return stdout.getvalue()

    def test_tty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("NO_COLOR", raising=False)
        assert "\x1b[32m" in self.run_on_tty(monkeypatch)

    def test_no_color(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NO_COLOR", "1")
        assert "\x1b" not in self.run_on_tty(monkeypatch)

    def test_not_in_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("NO_COLOR", raising=False)
        stdout = self.Tty()
        monkeypatch.setattr(sys, "stdout", stdout)
        client = make_client({"show --status": "GlobalProtect status: Connected\n"})
        main(["-m", "status"], client=client, terminal=FakeTerminal())
        assert "\x1b" not in stdout.getvalue()


class TestConnect:
    def test_password_and_code_asked_hidden(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(steps=["Password: ", "Code sent by SMS\nOTP: "])
        terminal = FakeTerminal("s3cret", "123456")
        code, out, _err = run(
            capsys, "connect", "vpn.example.com", "-u", "ali", client=client, terminal=terminal
        )
        assert (code, out) == (0, "Connected to vpn.example.com\n")
        assert terminal.asked == [("Password: ", True), ("OTP: ", True)]
        assert "Code sent by SMS" in terminal.said
        assert scripted(client).answers == ["s3cret", "123456"]
        assert scripted(client).calls[0][0] == (
            "connect",
            "--portal",
            "vpn.example.com",
            "--username",
            "ali",
        )

    def test_real_login_asks_once(self, capsys: pytest.CaptureFixture[str]) -> None:
        # Recorded (#11): the gateway asks again after the portal (#19); the answers are reused.
        steps, final = conversation(
            fixture("connect-login-terminal", CLI_BUILD),
            "Username(pardus):",
            "Password:",
            "Username(ali):",
            "Password:",
            "OTP Kodunu Giriniz:",
        )
        client = make_client(steps=steps, final=final)
        terminal = FakeTerminal("ali", "s3cret", "123456")
        code, _out, _err = run(
            capsys, "connect", "vpn.example.com", client=client, terminal=terminal
        )
        assert code == 0
        assert terminal.asked == [
            ("Username(pardus): ", False),
            ("Password: ", True),
            ("OTP Kodunu Giriniz: ", True),
        ]
        assert scripted(client).answers == ["ali", "s3cret", "ali", "s3cret", "123456"]
        assert "vpn.example.com - Enter login credentials" in terminal.said[0]

    def test_password_stdin(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "stdin", io.StringIO("s3cret\nignored\n"))
        client = make_client(steps=["Password: "])
        terminal = FakeTerminal()
        code, _out, _err = run(
            capsys,
            "connect",
            "vpn.example.com",
            "-u",
            "ali",
            "--password-stdin",
            client=client,
            terminal=terminal,
        )
        assert code == 0
        assert terminal.asked == []
        assert scripted(client).answers == ["s3cret"]

    def test_password_stdin_needs_username(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client()
        code, _out, err = run(
            capsys, "connect", "vpn.example.com", "--password-stdin", client=client
        )
        assert code == 2
        assert "--username" in err
        assert scripted(client).calls == []

    def test_password_stdin_empty(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        code, _out, err = run(capsys, "connect", "vpn.example.com", "-u", "ali", "--password-stdin")
        assert code == 2
        assert "no password" in err

    def test_last_used_portal(self, capsys: pytest.CaptureFixture[str]) -> None:
        remember("vpn.example.com")
        client = make_client()
        code, out, _err = run(capsys, "connect", client=client)
        assert (code, out) == (0, "Connected to vpn.example.com\n")
        assert scripted(client).calls[0][0] == ("connect", "--portal", "vpn.example.com")

    def test_no_portal_known(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, _out, err = run(capsys, "connect")
        assert code == 2
        assert "no portal given" in err

    def test_gateway_only(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client()
        code, out, _err = run(capsys, "-m", "connect", "-g", "gw.example.com", client=client)
        assert code == 0
        assert json.loads(out) == {
            "schema": 1,
            "type": "done",
            "action": "connect",
            "target": "gw.example.com",
        }
        assert scripted(client).calls[0][0] == ("connect", "--gateway", "gw.example.com")

    def test_no_terminal(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(steps=["OTP: "])
        code, _out, err = run(
            capsys,
            "connect",
            "vpn.example.com",
            client=client,
            terminal=FakeTerminal(available=False),
        )
        assert code == 1
        assert "'OTP:'" in err
        assert "in a terminal" in err

    def test_no_terminal_for_password(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(steps=["Password: "])
        code, out, _err = run(
            capsys,
            "-m",
            "connect",
            "vpn.example.com",
            client=client,
            terminal=FakeTerminal(available=False),
        )
        assert code == 1
        assert json.loads(out)["error"]["code"] == "challenge_required"

    def test_cancelled(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(steps=["Password: "])
        code, out, _err = run(
            capsys,
            "-m",
            "connect",
            "vpn.example.com",
            client=client,
            terminal=FakeTerminal(None),
        )
        assert code == 1
        assert json.loads(out)["error"]["code"] == "challenge_cancelled"

    def test_portal_changed(self, capsys: pytest.CaptureFixture[str]) -> None:
        remember("old.example.com")
        client = make_client()
        code, _out, err = run(capsys, "connect", "vpn.example.com", client=client)
        assert code == 1
        assert "--forget-saved" in err
        assert scripted(client).calls == []

    def test_forget_saved(self, capsys: pytest.CaptureFixture[str]) -> None:
        remember("old.example.com")
        steps, final = conversation(fixture("remove-user-yes", CLI_BUILD), "(y/n)?")
        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(
                [], CONNECTED, by_command={"remove-user": (steps, final)}
            ),
        )
        code, _out, _err = run(
            capsys, "connect", "vpn.example.com", "--forget-saved", client=client
        )
        assert code == 0
        assert [call[0][0] for call in scripted(client).calls] == ["remove-user", "connect"]

    def test_bad_host(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, _out, err = run(capsys, "connect", "not a host")
        assert code == 2
        assert "Not a valid host name" in err

    def test_not_connected_at_the_end(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(final="\nError: Cannot connect to GlobalProtect Portal.\n")
        code, _out, err = run(capsys, "connect", "vpn.example.com", client=client)
        assert code == 1
        assert "Cannot connect to GlobalProtect Portal." in err


class TestDisconnect:
    def test_plain(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(final="GlobalProtect Status: Disconnected\n")
        assert run(capsys, "disconnect", client=client) == (0, "Disconnected\n", "")

    def test_options_and_passcode(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(steps=["Passcode: "], final="\nGlobalProtect Status: Disconnected\n")
        terminal = FakeTerminal("1234")
        code, _out, _err = run(
            capsys,
            "disconnect",
            "--reason",
            "travel",
            "--ticket",
            "INC-1",
            client=client,
            terminal=terminal,
        )
        assert code == 0
        assert terminal.asked == [("Passcode: ", True)]
        assert scripted(client).calls[0][0] == (
            "disconnect",
            "--reason",
            "travel",
            "--ticket",
            "INC-1",
        )

    def test_nothing_connected(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client(final=clean_output(fixture("disconnect", CLI_BUILD)))
        code, out, _err = run(capsys, "-m", "disconnect", client=client)
        assert code == 1
        assert json.loads(out)["error"]["code"] == "not_connected"


class TestReadCommands:
    def test_portals(self, capsys: pytest.CaptureFixture[str]) -> None:
        remember("vpn.example.com")
        assert run(capsys, "portals") == (0, "* vpn.example.com (user ali)\n", "")

    def test_no_portals(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert run(capsys, "portals") == (0, "No known portals.\n", "")

    def test_last_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --error": "Error: Invalid portal address\n"})
        assert run(capsys, "last-error", client=client) == (0, "Invalid portal address\n", "")

    def test_no_last_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --error": ""})
        code, out, _err = run(capsys, "-m", "last-error", client=client)
        assert code == 0
        assert json.loads(out)["message"] is None

    def test_version(self, capsys: pytest.CaptureFixture[str]) -> None:
        from pardus_gp import __version__

        client = make_client({"show --version": fixture("show--version", CLI_BUILD)})
        code, out, _err = run(capsys, "version", client=client)
        assert code == 0
        assert out == f"GlobalProtect 6.2.8-1057\nPardus GP Client {__version__}\n"


class TestSslOnly:
    def test_show(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --ssl-only": fixture("show--ssl-only", CLI_BUILD)})
        code, out, _err = run(capsys, "ssl-only", client=client)
        assert (code, out) == (0, "SSL only: off (the portal does not allow changing it)\n")

    @pytest.mark.parametrize(("value", "word"), [("on", "yes"), ("off", "no")])
    def test_set(self, capsys: pytest.CaptureFixture[str], value: str, word: str) -> None:
        client = make_client({f"set-config --ssl-only {word}": ""})
        code, out, _err = run(capsys, "ssl-only", value, client=client)
        assert (code, out) == (0, f"SSL only turned {value}\n")

    def test_not_allowed(self, capsys: pytest.CaptureFixture[str]) -> None:
        output = fixture("set-config--ssl-only-yes", CLI_BUILD)
        client = make_client({"set-config --ssl-only yes": clean_output(output)})
        code, out, _err = run(capsys, "-m", "ssl-only", "on", client=client)
        assert code == 1
        assert json.loads(out)["error"]["code"] == "not_allowed"

    def test_bad_value(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, _out, err = run(capsys, "ssl-only", "maybe")
        assert code == 2
        assert "invalid choice" in err


class TestRemoveUser:
    def make(self) -> GlobalProtect:
        steps, final = conversation(fixture("remove-user-yes", CLI_BUILD), "(y/n)?")
        return make_client(steps=steps, final=final)

    def test_yes_flag(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = self.make()
        terminal = FakeTerminal()
        code, out, _err = run(capsys, "remove-user", "-y", client=client, terminal=terminal)
        assert (code, out) == (0, "Saved credentials cleared.\n")
        assert terminal.asked == []

    @pytest.mark.parametrize("answer", ["y", " Y "])
    def test_confirmed(self, capsys: pytest.CaptureFixture[str], answer: str) -> None:
        client = self.make()
        terminal = FakeTerminal(answer)
        code, _out, _err = run(capsys, "remove-user", client=client, terminal=terminal)
        assert code == 0
        assert terminal.asked[0][1] is False
        assert scripted(client).calls[0][0] == ("remove-user",)

    @pytest.mark.parametrize("answer", ["n", "", None])
    def test_declined(self, capsys: pytest.CaptureFixture[str], answer: str | None) -> None:
        client = self.make()
        code, out, _err = run(capsys, "remove-user", client=client, terminal=FakeTerminal(answer))
        assert (code, out) == (0, "Nothing changed.\n")
        assert scripted(client).calls == []

    def test_no_terminal(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = self.make()
        code, _out, err = run(
            capsys, "remove-user", client=client, terminal=FakeTerminal(available=False)
        )
        assert code == 2
        assert "--yes" in err
        assert scripted(client).calls == []


class TestImportCertificate:
    def test_passphrase_asked_hidden(
        self, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ) -> None:
        certificate = tmp_path / "me.p12"
        certificate.write_bytes(b"cert")
        client = make_client(
            steps=["Please input passcode: "], final="\nImport certificate is successful.\n"
        )
        terminal = FakeTerminal("secret")
        code, out, _err = run(
            capsys, "import-certificate", str(certificate), client=client, terminal=terminal
        )
        assert (code, out) == (0, "Certificate imported.\n")
        assert terminal.asked == [("Please input passcode: ", True)]

    def test_missing_file(self, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
        code, out, _err = run(capsys, "-m", "import-certificate", str(tmp_path / "none.p12"))
        assert code == 1
        assert json.loads(out)["error"]["code"] == "os_error"


class TestCommandLine:
    @pytest.mark.parametrize("argv", [["--help"], ["connect", "--help"]])
    def test_help(self, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
        code, out, _err = run(capsys, *argv)
        assert code == 0
        assert out.startswith("usage: pardus-gp")

    def test_version_flag(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, out, _err = run(capsys, "--version")
        assert code == 0
        assert out.startswith("pardus-gp ")

    @pytest.mark.parametrize("argv", [[], ["bogus"], ["--lang", "de", "status"]])
    def test_usage_error(self, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
        code, out, err = run(capsys, *argv)
        assert (code, out) == (2, "")
        assert err.startswith("pardus-gp: error: ")

    def test_usage_error_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, out, _err = run(capsys, "-m", "bogus")
        assert code == 2
        assert json.loads(out)["error"]["code"] == "usage"

    def test_lang(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --status": fixture("show--status", CLI_BUILD)})
        assert run(capsys, "--lang", "tr", "status", client=client)[0] == 0
        assert get_language() == "tr"

    def test_interrupted(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --status": KeyboardInterrupt()})
        code, _out, err = run(capsys, "status", client=client)
        assert code == 130
        assert "Interrupted" in err

    def test_os_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = make_client({"show --status": PermissionError("denied")})
        code, _out, err = run(capsys, "status", client=client)
        assert code == 1
        assert "denied" in err

    def test_default_client_and_argv(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["pardus-gp", "--version"])
        assert main() == 0
        assert capsys.readouterr().out.startswith("pardus-gp ")

    def test_default_client_and_terminal(self, capsys: pytest.CaptureFixture[str]) -> None:
        # Built, but the usage error comes before anything runs.
        assert main(["connect", "vpn.example.com", "--password-stdin"]) == 2
        assert "--username" in capsys.readouterr().err

    def test_python_m(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "argv", ["pardus_gp", "--version"])
        with pytest.raises(SystemExit) as info:
            runpy.run_module("pardus_gp", run_name="__main__")
        assert info.value.code == 0


class TestConfig:
    def test_list_defaults(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, out, _err = run(capsys, "config", "list")
        assert code == 0
        assert out.splitlines()[:4] == [
            "language = system",
            "theme = system",
            "notifications = on",
            "log-level = info",
        ]
        assert str(settings_path()) in out

    def test_set_then_get(self, capsys: pytest.CaptureFixture[str]) -> None:
        code, out, _err = run(capsys, "config", "set", "theme", "Dark")
        assert (code, out) == (0, "theme set to dark; it applies from the next run.\n")
        assert run(capsys, "config", "get", "theme") == (0, "dark\n", "")
        assert load_settings().theme == "dark"

    def test_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        run(capsys, "config", "set", "log-level", "debug")
        code, out, _err = run(capsys, "-m", "config", "list")
        assert code == 0
        data = json.loads(out)
        assert data["type"] == "settings"
        assert data["settings"]["log-level"] == "debug"
        assert data["path"] == str(settings_path())
        code, out, _err = run(capsys, "-m", "config", "get", "log-level")
        assert json.loads(out) == {
            "schema": 1,
            "type": "setting",
            "name": "log-level",
            "value": "debug",
        }

    @pytest.mark.parametrize(
        "argv",
        [
            ["config", "set", "theme", "blue"],
            ["config", "set", "colour", "red"],
            ["config", "get", "colour"],
            ["config"],
        ],
    )
    def test_wrong(self, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
        code, _out, err = run(capsys, *argv)
        assert code == 2
        assert err.startswith("pardus-gp: error: ")
        assert not settings_path().exists()

    def test_cannot_write(self, capsys: pytest.CaptureFixture[str]) -> None:
        settings_path().parent.parent.mkdir(parents=True)
        settings_path().parent.write_text("")  # a file where the folder should be
        code, _out, _err = run(capsys, "config", "set", "theme", "dark")
        assert code == 1

    def test_language_from_settings(self, capsys: pytest.CaptureFixture[str]) -> None:
        save_settings(Settings(language="tr"))
        client = make_client({"show --status": fixture("show--status", CLI_BUILD)})
        run(capsys, "status", client=client)
        assert get_language() == "tr"

    def test_lang_beats_settings(self, capsys: pytest.CaptureFixture[str]) -> None:
        save_settings(Settings(language="tr"))
        client = make_client({"show --status": fixture("show--status", CLI_BUILD)})
        run(capsys, "--lang", "en", "status", client=client)
        assert get_language() == "en"


class TestTerminalAuth:
    def test_given_values_are_not_asked(self) -> None:
        terminal = FakeTerminal()
        auth = TerminalAuth(terminal, "ali", "pw")
        assert auth.respond(Prompt(PromptKind.USERNAME, "Username:")) == "ali"
        assert auth.respond(Prompt(PromptKind.PASSWORD, "Password:")) == "pw"
        assert auth.respond(Prompt(PromptKind.CHALLENGE, "OTP:")) is None
        assert terminal.asked == []
        assert auth.connect_args() == ["--username", "ali"]

    def test_no_terminal(self) -> None:
        auth = TerminalAuth(FakeTerminal(available=False))
        with pytest.raises(GPChallengeRequired):
            auth.respond(Prompt(PromptKind.PASSWORD, "Password:"))

    def test_cancel(self) -> None:
        auth = TerminalAuth(FakeTerminal(None))
        with pytest.raises(GPChallengeCancelled):
            auth.respond(Prompt(PromptKind.USERNAME, "Username:"))

    def test_repr_hides_password(self) -> None:
        text = repr(TerminalAuth(FakeTerminal(), "ali", "s3cret"))
        assert "s3cret" not in text
        assert "ali" in text


def read_until(fd: int, wanted: bytes, timeout: float = 2.0) -> bytes:
    """Read from `fd` until `wanted` arrives or `timeout` passes; a pty may split output (#31)."""
    shown = b""
    deadline = time.monotonic() + timeout
    while wanted not in shown and time.monotonic() < deadline:
        ready, _w, _x = select.select([fd], [], [], max(deadline - time.monotonic(), 0))
        if ready:
            shown += os.read(fd, 1024)
    return shown


class TestTtyTerminal:
    def test_missing(self, tmp_path: Path) -> None:
        assert TtyTerminal(tmp_path / "none").available() is False

    def test_visible_answer(self) -> None:
        main_fd, other_fd = os.openpty()
        try:
            os.write(main_fd, b"ali\n")
            terminal = TtyTerminal(Path(os.ttyname(other_fd)))
            assert terminal.available() is True
            assert terminal.ask("Username: ", secret=False) == "ali"
            terminal.say("hello")
            shown = read_until(main_fd, b"hello")
            assert b"Username: " in shown
            assert b"hello" in shown
        finally:
            os.close(main_fd)
            os.close(other_fd)

    def test_end_of_input(self, tmp_path: Path) -> None:
        tty = tmp_path / "tty"
        tty.write_text("")
        assert TtyTerminal(tty).ask("Username: ", secret=False) is None

    def test_secret_uses_getpass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("getpass.getpass", lambda prompt: f"typed at {prompt}")
        assert TtyTerminal().ask("Password: ", secret=True) == "typed at Password: "

    @pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
    def test_secret_cancelled(
        self, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
    ) -> None:
        def cancel(prompt: str) -> str:
            raise error

        monkeypatch.setattr("getpass.getpass", cancel)
        assert TtyTerminal().ask("Password: ", secret=True) is None
