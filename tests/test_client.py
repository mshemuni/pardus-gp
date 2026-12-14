# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.client (GlobalProtect), with recorded output."""

import pytest

from fakes import CLI_BUILD, FakeRunner, fixture, ui_build_runner
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPCommandFailed,
    GPCommandUnavailable,
    GPNotInstalled,
    GPParseError,
    GPUnsupportedVersion,
)
from pardus_gp.models import CommandResult, Version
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

    def test_recorded_cli_build(self) -> None:
        # Real help lists "show  -- show information" and no options (#1, #6).
        help_text = clean_output(fixture("help", CLI_BUILD))
        client = GlobalProtect(FakeRunner({"help": help_text}))
        assert client.is_cli_build() is True
        assert client.supports("show", ["--status"]) is True
        assert client.supports("connect", ["--portal"]) is True
        assert client.supports("bogus") is False

    def test_cached(self) -> None:
        runner = FakeRunner({"help": fixture("help")})
        client = GlobalProtect(runner)
        client.commands()
        client.supports("show")
        assert len(runner.calls) == 1
