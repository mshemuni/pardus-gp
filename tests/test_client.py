# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.client (GlobalProtect), with recorded output."""

import threading
import time
from collections.abc import Sequence

import pytest

from fakes import CLI_BUILD, FakeRunner, cli_build_runner, fixture, ui_build_runner
from pardus_gp.client import GlobalProtect, ends_at
from pardus_gp.errors import (
    GPBusy,
    GPCommandFailed,
    GPCommandUnavailable,
    GPNotAllowed,
    GPNotConnected,
    GPNotInstalled,
    GPOtherUser,
    GPParseError,
    GPUnsupportedVersion,
    GPUsageError,
)
from pardus_gp.models import CommandResult, ConnectionState, SslOnlySetting, Version
from pardus_gp.parser import clean_output
from pardus_gp.runner import SubprocessRunner

CLI_HELP = (
    "Commands:\n  connect --portal <gp-portal>\n  disconnect\n  show --status\n  show --version\n"
)


class TestInit:
    def test_default_runner(self) -> None:
        client = GlobalProtect()
        assert isinstance(client.runner, SubprocessRunner)
        assert client.timeout == 30.0

    @pytest.mark.parametrize("timeout", [0, -5, "30"])
    def test_bad_timeout(self, timeout: object) -> None:
        with pytest.raises(ValueError, match="Timeout"):
            GlobalProtect(ui_build_runner(), timeout=timeout)  # type: ignore[arg-type]

    def test_bad_session_wait(self) -> None:
        with pytest.raises(ValueError, match="Timeout"):
            GlobalProtect(ui_build_runner(), session_wait=0)


class TestVersion:
    def test_version(self) -> None:
        runner = ui_build_runner()
        client = GlobalProtect(runner, timeout=7)
        assert client.version() == Version(6, 2, 8, 1057)
        assert runner.calls == [(("show", "--version"), 7)]

    def test_cached_until_refresh(self) -> None:
        runner = ui_build_runner()
        client = GlobalProtect(runner)
        client.version()
        client.version()
        assert len(runner.calls) == 1
        client.refresh()
        client.version()
        assert len(runner.calls) == 2

    def test_check_version_ok(self) -> None:
        assert GlobalProtect(ui_build_runner()).check_version() == Version(6, 2, 8, 1057)

    @pytest.mark.parametrize("output", ["GlobalProtect: 6.2.7-999", "GlobalProtect: 5.3.0"])
    def test_check_version_too_old(self, output: str) -> None:
        client = GlobalProtect(FakeRunner({"show --version": output}))
        with pytest.raises(GPUnsupportedVersion) as info:
            client.check_version()
        assert info.value.minimum == Version(6, 2, 8)

    def test_newer_version_is_fine(self) -> None:
        client = GlobalProtect(FakeRunner({"show --version": "GlobalProtect: 6.3.1-1"}))
        assert client.check_version() == Version(6, 3, 1, 1)

    def test_not_installed(self) -> None:
        client = GlobalProtect(FakeRunner({"show --version": GPNotInstalled("globalprotect")}))
        with pytest.raises(GPNotInstalled):
            client.version()

    def test_unreadable(self) -> None:
        client = GlobalProtect(FakeRunner({"show --version": "something else"}))
        with pytest.raises(GPParseError):
            client.version()


class TestRun:
    def test_rejected_command(self) -> None:
        client = GlobalProtect(ui_build_runner())
        with pytest.raises(GPCommandUnavailable) as info:
            client._run("show", "--status")
        assert info.value.command == "show --status"
        assert [spec.name for spec in info.value.supported] == [
            "collect-log",
            "import-certificate",
            "launch-ui",
            "show",
        ]

    def test_rejected_command_cli_build(self) -> None:
        # The CLI-only build prints "Cannot parse command line." and no command list (#2).
        rejection = clean_output(fixture("bogus", CLI_BUILD))
        client = GlobalProtect(FakeRunner({"bogus": rejection}))
        with pytest.raises(GPCommandUnavailable) as info:
            client._run("bogus")
        assert info.value.command == "bogus"
        assert info.value.supported == ()

    def test_failed_command(self) -> None:
        result = CommandResult(("disconnect",), returncode=2, stdout="out\n", stderr="err\n")
        client = GlobalProtect(FakeRunner({"disconnect": result}))
        with pytest.raises(GPCommandFailed) as info:
            client._run("disconnect")
        assert (info.value.returncode, info.value.output) == (2, "out\nerr\n")


class SlowRunner(FakeRunner):
    """Records how many commands run at once (#45)."""

    def __init__(self, outputs: dict[str, str]) -> None:
        super().__init__(outputs)
        self.running = 0
        self.most = 0
        self.gate = threading.Lock()

    def run(self, args: Sequence[str], *, timeout: float) -> CommandResult:
        with self.gate:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(0.05)
        try:
            return super().run(args, timeout=timeout)
        finally:
            with self.gate:
                self.running -= 1


class TestSession:
    """Our own commands wait for each other instead of colliding (#45)."""

    def test_threads_take_turns(self) -> None:
        runner = SlowRunner({"show --status": "GlobalProtect status: Disconnected\n"})
        clients = [GlobalProtect(runner), GlobalProtect(runner)]  # one lock per process
        threads = [threading.Thread(target=clients[n % 2].status) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert runner.most == 1
        assert len(runner.calls) == 6

    def test_gives_up_behind_a_long_command(self) -> None:
        runner = FakeRunner({"show --status": "GlobalProtect status: Disconnected\n"})
        client = GlobalProtect(runner, session_wait=0.05)
        started, finish = threading.Event(), threading.Event()

        def long_command() -> None:
            with client._session(("connect",)):
                started.set()
                finish.wait(5)

        holder = threading.Thread(target=long_command)
        holder.start()
        started.wait(5)
        try:
            with pytest.raises(GPBusy) as info:
                client.status()
            assert info.value.command == "show --status"
            assert runner.calls == []  # nothing was run
        finally:
            finish.set()
            holder.join()
        assert client.status().state is ConnectionState.DISCONNECTED

    def test_reentrant(self) -> None:
        client = GlobalProtect(FakeRunner({"show --status": "GlobalProtect status: Connected\n"}))
        with client._session(("outer",)):
            assert client.status().state is ConnectionState.CONNECTED


class TestErrorText:
    """The CLI-only build exits with code 0 on errors; `_check` reads the text (#7)."""

    @pytest.mark.parametrize(
        ("command", "name"),
        [
            ("connect --help", "connect--help"),
            ("set-config", "set-config"),
            ("set-log --help", "set-log--help"),
        ],
    )
    def test_wrong_usage(self, command: str, name: str) -> None:
        output = clean_output(fixture(name, CLI_BUILD))
        client = GlobalProtect(FakeRunner({command: output}))
        with pytest.raises(GPUsageError) as info:
            client._run(*command.split())
        assert info.value.code == "wrong_usage"
        assert info.value.reason == output.strip()
        assert (info.value.command, info.value.returncode) == (command, 0)

    def test_error_line(self) -> None:
        output = "Retrieving configuration...\nError: Cannot connect to GlobalProtect Portal.\n"
        client = GlobalProtect(FakeRunner({"disconnect": output}))
        with pytest.raises(GPCommandFailed) as info:
            client._run("disconnect")
        assert info.value.reason == "Cannot connect to GlobalProtect Portal."
        assert (info.value.returncode, info.value.output) == (0, output)

    def test_error_line_with_exit_code(self) -> None:
        result = CommandResult(("disconnect",), returncode=4, stdout="", stderr="Error: boom\n")
        client = GlobalProtect(FakeRunner({"disconnect": result}))
        with pytest.raises(GPCommandFailed) as info:
            client._run("disconnect")
        assert (info.value.returncode, info.value.reason) == (4, "boom")

    def test_disconnect_without_configuration(self) -> None:
        # Exit code 0 and no "Error:" line, yet nothing was disconnected (#17).
        output = fixture("disconnect", CLI_BUILD)
        client = GlobalProtect(FakeRunner({"disconnect": output}))
        with pytest.raises(GPNotConnected) as info:
            client._run("disconnect")
        assert info.value.code == "not_connected"
        assert info.value.reason == "Configuration was not downloaded, cannot be disconnected."
        assert (info.value.command, info.value.returncode, info.value.output) == (
            "disconnect",
            0,
            output,
        )

    @pytest.mark.parametrize("args", [("show", "--status"), ("show", "--error"), ("help",)])
    def test_busy(self, args: tuple[str, ...]) -> None:
        # Another globalprotect session runs: every command is refused, data commands too (#41).
        output = fixture("show--status-busy", CLI_BUILD)
        result = CommandResult(args, returncode=1, stdout=output)
        client = GlobalProtect(FakeRunner({" ".join(args): result}))
        with pytest.raises(GPBusy) as info:
            client._run(*args)
        assert isinstance(info.value, GPCommandFailed)
        assert info.value.code == "busy"
        assert info.value.returncode == 1
        assert info.value.reason is not None
        assert info.value.reason.startswith("Unable to establish a new GlobalProtect connection")
        assert "busy" in str(info.value)
        assert "Unable to establish" not in str(info.value)

    def test_status_busy(self) -> None:
        result = CommandResult(
            ("show", "--status"), returncode=1, stdout=fixture("show--status-busy", CLI_BUILD)
        )
        client = GlobalProtect(FakeRunner({"show --status": result}))
        with pytest.raises(GPBusy):
            client.status()

    @pytest.mark.parametrize(
        "args", [("show", "--status"), ("show", "--error"), ("show", "--details")]
    )
    def test_other_user(self, args: tuple[str, ...]) -> None:
        # The agent runs for another user: every command that asks it is refused, `show --error`
        # too, with exit code 0 (#62).
        output = fixture("show--status-other-user", CLI_BUILD)
        client = GlobalProtect(FakeRunner({" ".join(args): output}))
        with pytest.raises(GPOtherUser) as info:
            client._run(*args)
        assert isinstance(info.value, GPCommandFailed)
        assert info.value.code == "other_user"
        assert info.value.user == "pardus"
        assert info.value.returncode == 0
        assert info.value.reason == "GlobalProtect is running for user pardus."
        assert "in use by user pardus" in str(info.value)
        assert " ".join(args) in str(info.value)

    def test_status_and_last_error_for_another_user(self) -> None:
        output = fixture("show--status-other-user", CLI_BUILD)
        client = GlobalProtect(FakeRunner({"show --status": output, "show --error": output}))
        with pytest.raises(GPOtherUser):
            client.status()
        with pytest.raises(GPOtherUser):  # not returned as the last error
            client.last_error()

    def test_version_works_for_another_user(self) -> None:
        # `show --version` and `help` do not ask the agent (#62), so About still has the version.
        runner = FakeRunner(
            {"show --version": fixture("show--version", CLI_BUILD)},
            default=fixture("show--status-other-user", CLI_BUILD),
        )
        client = GlobalProtect(runner)
        assert client.version() == Version(6, 2, 8, 1057)
        with pytest.raises(GPOtherUser):
            client.status()

    def test_show_error_reports_an_error(self) -> None:
        # The output of `show --error` is the last error: data, not a failure.
        output = clean_output(fixture("show--error", CLI_BUILD))
        client = GlobalProtect(FakeRunner({"show --error": output}))
        assert client._run("show", "--error").stdout == output

    def test_help_is_data(self) -> None:
        # `help` starts with "Usage: globalprotect …"; that is not a usage error.
        output = clean_output(fixture("help", CLI_BUILD))
        client = GlobalProtect(FakeRunner({"help": output}))
        assert client._run("help").stdout == output

    def test_data_output_still_checks_exit_code(self) -> None:
        result = CommandResult(("show", "--error"), returncode=1, stdout="Error: x\n")
        client = GlobalProtect(FakeRunner({"show --error": result}))
        with pytest.raises(GPCommandFailed) as info:
            client._run("show", "--error")
        assert (info.value.returncode, info.value.reason) == (1, None)

    def test_empty_show_output(self) -> None:
        output = clean_output(fixture("show--bogus", CLI_BUILD))
        client = GlobalProtect(FakeRunner({"show --bogus": output}))
        with pytest.raises(GPCommandFailed) as info:
            client._run("show", "--bogus")
        assert info.value.reason == "no output"

    def test_empty_output_of_other_commands_is_fine(self) -> None:
        client = GlobalProtect(FakeRunner({"resubmit-hip": ""}))
        assert client._run("resubmit-hip").stdout == ""

    @pytest.mark.parametrize("name", ["show--status", "show--details"])
    def test_normal_output(self, name: str) -> None:
        output = clean_output(fixture(name, CLI_BUILD))
        command = name.replace("--", " --")
        client = GlobalProtect(FakeRunner({command: output}))
        assert client._run(*command.split()).stdout == output


class TestLastError:
    def test_recorded(self) -> None:
        client = GlobalProtect(
            FakeRunner({"show --error": clean_output(fixture("show--error", CLI_BUILD))})
        )
        assert client.last_error() == (
            "The network connection is unreachable or the portal is unresponsive. "
            "Check the network connection and reconnect."
        )

    def test_raw_output_with_spinner_clear(self) -> None:
        output = "\r    \rError: Invalid portal address\n"
        client = GlobalProtect(FakeRunner({"show --error": output}))
        assert client.last_error() == "Invalid portal address"

    def test_no_error_recorded(self) -> None:
        # Recorded on the VM after a connect and a disconnect (#28).
        output = fixture("show--error-none", CLI_BUILD)
        assert GlobalProtect(FakeRunner({"show --error": output})).last_error() is None

    @pytest.mark.parametrize("output", ["", "  \n", "No error\n", "NO ERROR.\n"])
    def test_none_remembered(self, output: str) -> None:
        assert GlobalProtect(FakeRunner({"show --error": output})).last_error() is None

    def test_text_without_prefix(self) -> None:
        client = GlobalProtect(FakeRunner({"show --error": "  Something odd  \n"}))
        assert client.last_error() == "Something odd"

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).last_error()

    def test_exit_code(self) -> None:
        result = CommandResult(("show", "--error"), returncode=2, stdout="")
        with pytest.raises(GPCommandFailed):
            GlobalProtect(FakeRunner({"show --error": result})).last_error()


class TestStatus:
    @pytest.mark.parametrize(
        ("name", "state"),
        [
            ("show--status", ConnectionState.DISCONNECTED),
            ("show--status-ondemand", ConnectionState.DISCONNECTED),
        ],
    )
    def test_recorded(self, name: str, state: ConnectionState) -> None:
        client = GlobalProtect(FakeRunner({"show --status": fixture(name, CLI_BUILD)}))
        assert client.status().state is state

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).status()

    def test_unreadable(self) -> None:
        with pytest.raises(GPParseError):
            GlobalProtect(FakeRunner({"show --status": "Something else\n"})).status()


def settings_runner(ssl_only: str, set_config: str = "") -> FakeRunner:
    """Return a CLI-build runner whose ``show --ssl-only`` prints `ssl_only`."""
    runner = cli_build_runner()
    runner.outputs["show --ssl-only"] = ssl_only
    for value in ("yes", "no"):
        runner.outputs[f"set-config --ssl-only {value}"] = set_config
    return runner


class TestSslOnly:
    def test_recorded(self) -> None:
        runner = settings_runner(clean_output(fixture("show--ssl-only", CLI_BUILD)))
        assert GlobalProtect(runner).ssl_only() == SslOnlySetting(enabled=False, changeable=False)

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).ssl_only()

    def test_unreadable(self) -> None:
        with pytest.raises(GPParseError):
            GlobalProtect(settings_runner("maybe\n")).ssl_only()


class TestSetConfig:
    @pytest.mark.parametrize(("ssl_only", "value"), [(True, "yes"), (False, "no")])
    def test_sets(self, ssl_only: bool, value: str) -> None:
        runner = settings_runner("no\n", "")  # success output not recorded yet (#12)
        result = GlobalProtect(runner, timeout=9).set_config(ssl_only=ssl_only)
        assert result.args == ("set-config", "--ssl-only", value)
        assert runner.calls[-1] == (("set-config", "--ssl-only", value), 9)

    @pytest.mark.parametrize("name", ["set-config--ssl-only-yes", "set-config--ssl-only-no"])
    def test_not_allowed_recorded(self, name: str) -> None:
        runner = settings_runner("", clean_output(fixture(name, CLI_BUILD)))
        with pytest.raises(GPNotAllowed) as caught:
            GlobalProtect(runner).set_config(ssl_only=name.endswith("yes"))
        assert isinstance(caught.value, PermissionError)
        assert caught.value.code == "not_allowed"
        assert caught.value.setting == "ssl-only"

    def test_other_failure(self) -> None:
        runner = settings_runner("", "Set ssl-only is failed, error is  Service not running.\n")
        with pytest.raises(GPCommandFailed, match="Service not running") as caught:
            GlobalProtect(runner).set_config(ssl_only=True)
        assert not isinstance(caught.value, GPNotAllowed)
        assert caught.value.reason == "Service not running."

    def test_usage_rejected(self) -> None:
        # The man page's bare toggle gets this answer on the VM; so would any wrong value.
        runner = settings_runner("", clean_output(fixture("set-config--ssl-only", CLI_BUILD)))
        with pytest.raises(GPUsageError, match=r"Usage: set-config --ssl-only \[yes\|no\]"):
            GlobalProtect(runner).set_config(ssl_only=False)

    def test_error_line(self) -> None:
        runner = settings_runner("", "Error: Something failed\n")
        with pytest.raises(GPCommandFailed, match="Something failed"):
            GlobalProtect(runner).set_config(ssl_only=False)

    @pytest.mark.parametrize("value", [1, "yes", None])
    def test_not_a_bool(self, value: object) -> None:
        runner = settings_runner("no\n")
        with pytest.raises(TypeError, match="ssl_only"):
            GlobalProtect(runner).set_config(ssl_only=value)  # type: ignore[arg-type]
        assert runner.calls == []

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).set_config(ssl_only=True)


class TestCommands:
    def test_ui_build(self) -> None:
        client = GlobalProtect(ui_build_runner())
        assert [spec.usage for spec in client.commands()] == [
            "collect-log",
            "import-certificate",
            "launch-ui [--recover]",
            "show --version",
        ]
        assert client.is_cli_build() is False

    @pytest.mark.parametrize(
        ("command", "options", "expected"),
        [
            ("show", ["--version"], True),
            ("show", ["--status"], False),
            ("show", [], True),
            ("launch-ui", ["--recover"], True),
            ("collect-log", [], True),
            ("collect-log", ["--bogus"], False),
            ("connect", ["--portal"], False),
            ("disconnect", [], False),
        ],
    )
    def test_supports_ui_build(self, command: str, options: list[str], expected: bool) -> None:
        assert GlobalProtect(ui_build_runner()).supports(command, options) is expected

    def test_cli_build(self) -> None:
        client = GlobalProtect(FakeRunner({"help": CLI_HELP}))
        assert client.is_cli_build() is True
        assert client.supports("show", ["--status"]) is True
        assert client.supports("show", ["--details"]) is False

    @pytest.mark.parametrize(
        ("command", "options", "expected"),
        [
            ("show", ["--status"], True),
            ("show", ["--status", "--details"], True),
            ("show", ["--bogus"], False),
            ("connect", ["--portal", "--username"], True),
            ("connect", ["-p", "-u"], True),
            ("connect", ["--ssl-only"], False),
            ("disconnect", ["--reason", "--passcode", "--ticket"], True),
            ("set-config", ["--ssl-only"], True),
            ("set-log", ["--level"], True),
            ("set-preferred-gateway", ["--name"], True),
            ("report-issue", ["--diag"], True),
            ("collect-log", [], True),
            ("collect-log", ["--diag"], False),
            ("bogus", [], False),
        ],
    )
    def test_recorded_cli_build(self, command: str, options: list[str], expected: bool) -> None:
        # Real help lists "show  -- show information" and no options (#1); options come from the
        # man page table instead (#6).
        client = GlobalProtect(cli_build_runner())
        assert client.is_cli_build() is True
        assert client.supports(command, options) is expected

    def test_known_options(self) -> None:
        client = GlobalProtect(cli_build_runner())
        assert client.known_options("import-certificate") == ("--location",)
        assert client.known_options("resubmit-hip") == ()
        assert client.known_options("bogus") is None

    def test_known_options_newer_release(self) -> None:
        # A newer client uses the newest table that is not newer than itself.
        runner = cli_build_runner()
        runner.outputs["show --version"] = "GlobalProtect: 6.3.1-200\n"
        assert GlobalProtect(runner).known_options("launch-ui") == ("--recover",)

    @pytest.mark.parametrize(
        "version",
        [
            "GlobalProtect: 6.2.7-900\n",  # older than every table
            "no version here\n",  # unreadable
        ],
    )
    def test_known_options_unknown(self, version: str) -> None:
        runner = cli_build_runner()
        runner.outputs["show --version"] = version
        client = GlobalProtect(runner)
        assert client.known_options("show") is None
        assert client.supports("show", ["--anything"]) is True

    def test_no_options_needs_no_version(self) -> None:
        runner = FakeRunner({"help": clean_output(fixture("help", CLI_BUILD))})
        assert GlobalProtect(runner).supports("connect") is True

    def test_cached(self) -> None:
        runner = FakeRunner({"help": fixture("help")})
        client = GlobalProtect(runner)
        client.commands()
        client.supports("show")
        assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("output", "answer", "expected"),
    [
        ("Retrieving configuration...\nContinue(y/n)?", "n", True),
        ("Continue(y/n)?n\n", "n", True),  # echoed answer
        ("Continue(y/n)? n\n\n", "n", True),
        ("Continue(y/n)?  \n\n", "", True),
        ("Continue(y/n)?y\nRetrieving configuration...\n", "y", False),
        ("Continue(y/n)? Connected\n", "n", False),  # same line, but not the answer
        ("Continue(y/n)?\nConnected\n", "n", False),
        ("no question here\n", "n", False),
        ("Continue(y/n)?\nContinue(y/n)?", "n", True),  # the last one counts
    ],
)
def test_ends_at(output: str, answer: str, expected: bool) -> None:
    assert ends_at(output, "Continue(y/n)?", answer) is expected
