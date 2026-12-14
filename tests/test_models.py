# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.models."""

from pardus_gp.models import CommandResult, CommandSpec, Version


class TestVersion:
    def test_str(self) -> None:
        assert str(Version(6, 2, 8, 1057)) == "6.2.8-1057"
        assert str(Version(6, 2, 8)) == "6.2.8"

    def test_release(self) -> None:
        assert Version(6, 2, 8, 1057).release == (6, 2, 8)

    def test_ordering_ignores_raw(self) -> None:
        assert Version(6, 2, 1) < Version(6, 2, 8) < Version(6, 2, 8, 1) < Version(6, 3, 0)
        assert Version(6, 2, 8, 1057, raw="x") == Version(6, 2, 8, 1057, raw="y")


def test_command_result_command() -> None:
    assert CommandResult(args=("show", "--version"), returncode=0, stdout="").command == (
        "show --version"
    )


def test_command_spec_defaults() -> None:
    assert CommandSpec("collect-log") == CommandSpec("collect-log", (), "")
