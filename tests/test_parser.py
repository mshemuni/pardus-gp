# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.parser, using real recorded output."""

import pytest

from fakes import fixture
from pardus_gp.errors import GPParseError
from pardus_gp.models import CommandSpec, Version
from pardus_gp.parser import (
    is_unavailable,
    parse_command_line,
    parse_commands,
    parse_version,
)


class TestParseVersion:
    def test_real_output(self) -> None:
        version = parse_version(fixture("show--version"))
        assert version == Version(6, 2, 8, 1057)
        assert version.raw == "6.2.8-1057"

    def test_without_build(self) -> None:
        assert parse_version("GlobalProtect: 6.3.0\n") == Version(6, 3, 0, 0)

    @pytest.mark.parametrize("output", ["", "cannot find category.", fixture("help")])
    def test_no_version(self, output: str) -> None:
        with pytest.raises(GPParseError) as info:
            parse_version(output)
        assert info.value.command == "show --version"
        assert info.value.output == output


class TestIsUnavailable:
    def test_rejection(self) -> None:
        assert is_unavailable(fixture("show--status")) is True

    @pytest.mark.parametrize("name", ["show--version", "show"])
    def test_normal_output(self, name: str) -> None:
        assert is_unavailable(fixture(name)) is False


class TestParseCommands:
    def test_ui_build(self) -> None:
        assert parse_commands(fixture("help")) == (
            CommandSpec("collect-log", (), "collect-log"),
            CommandSpec("import-certificate", (), "import-certificate"),
            CommandSpec("launch-ui", (), "launch-ui [--recover]"),
            CommandSpec("show", ("--version",), "show --version"),
        )

    def test_cli_build_style_help(self) -> None:
        # Shape of the CLI-only build's help (Palo Alto docs); verify with the real client (M2).
        output = (
            "The valid CLI commands are:\n"
            "  connect --portal <gp-portal> [--username <user>]\n"
            "  disconnect\n"
            "  show --status\n"
            "  show --details\n"
        )
        assert [(spec.name, spec.options) for spec in parse_commands(output)] == [
            ("connect", ("--portal",)),
            ("disconnect", ()),
            ("show", ("--status",)),
            ("show", ("--details",)),
        ]

    @pytest.mark.parametrize("output", ["", "Cannot parse your input.\n", "GlobalProtect: 6.2.8"])
    def test_nothing_found(self, output: str) -> None:
        with pytest.raises(GPParseError):
            parse_commands(output)


@pytest.mark.parametrize(
    ("line", "spec"),
    [
        (" show --version", CommandSpec("show", ("--version",), "show --version")),
        ("launch-ui   [--recover]", CommandSpec("launch-ui", (), "launch-ui [--recover]")),
        (
            "show --status --details",
            CommandSpec("show", ("--status", "--details"), "show --status --details"),
        ),
    ],
)
def test_parse_command_line(line: str, spec: CommandSpec) -> None:
    assert parse_command_line(line) == spec
