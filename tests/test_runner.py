# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.runner, using small stand-in programs instead of GlobalProtect."""

import logging
import stat
from pathlib import Path

import pytest

from pardus_gp import runner as runner_module
from pardus_gp.errors import GPNotInstalled, GPTimeout
from pardus_gp.runner import SubprocessRunner, find_binary


def make_program(directory: Path, body: str, name: str = "globalprotect") -> Path:
    """Write an executable shell script `name` with `body` and return its path."""
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class TestFindBinary:
    def test_explicit_path(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, "true")
        assert find_binary(program) == program

    def test_explicit_missing_path(self, tmp_path: Path) -> None:
        with pytest.raises(GPNotInstalled) as info:
            find_binary(tmp_path / "nope")
        assert info.value.binary == str(tmp_path / "nope")

    def test_explicit_name_on_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        program = make_program(tmp_path, "true", name="gp-test-binary")
        monkeypatch.setenv("PATH", str(tmp_path))
        assert find_binary("gp-test-binary") == program

    def test_explicit_name_missing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        with pytest.raises(GPNotInstalled):
            find_binary("gp-test-binary")

    def test_default_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        program = make_program(tmp_path, "true")
        monkeypatch.setattr(runner_module, "GP_BINARY_PATH", program)
        assert find_binary() == program

    def test_default_falls_back_to_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        program = make_program(tmp_path, "true")
        monkeypatch.setattr(runner_module, "GP_BINARY_PATH", tmp_path / "missing")
        monkeypatch.setenv("PATH", str(tmp_path))
        assert find_binary() == program

    def test_default_not_installed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(runner_module, "GP_BINARY_PATH", tmp_path / "missing")
        monkeypatch.setenv("PATH", str(tmp_path))
        with pytest.raises(GPNotInstalled):
            find_binary()


class TestSubprocessRunner:
    def test_runs_with_arguments(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, 'echo "args: $*"; echo "err" >&2; exit 3')
        result = SubprocessRunner(program).run(["show", "--version"], timeout=5)
        assert result.args == ("show", "--version")
        assert result.returncode == 3
        assert result.stdout == "args: show --version\n"
        assert result.stderr == "err\n"
        assert result.duration >= 0

    def test_spinner_clear_is_removed(self, tmp_path: Path) -> None:
        # The CLI-only build clears its spinner with "\r" + spaces + "\r" (#4).
        program = make_program(
            tmp_path, r'printf "\r     \rstatus: Disconnected\r\n"; printf "\r  \rbad\n" >&2'
        )
        result = SubprocessRunner(program).run(["show", "--status"], timeout=5)
        assert result.stdout == "status: Disconnected\n"
        assert result.stderr == "bad\n"

    def test_escape_codes_are_removed(self, tmp_path: Path) -> None:
        # The CLI-only build underlines words in "help" even into a pipe (#5).
        program = make_program(
            tmp_path, r'printf "Usage: \033[4mCOMMAND\033[0m\n"; printf "\033[31mbad\033[0m\n" >&2'
        )
        result = SubprocessRunner(program).run(["help"], timeout=5)
        assert result.stdout == "Usage: COMMAND\n"
        assert result.stderr == "bad\n"

    def test_stdin_is_closed(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, 'read line; echo "read=$?"')
        assert SubprocessRunner(program).run(["show"], timeout=5).stdout == "read=1\n"

    def test_arguments_are_not_shell_expanded(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, 'printf "%s|" "$@"')
        result = SubprocessRunner(program).run(["a b", "$HOME", "*"], timeout=5)
        assert result.stdout == "a b|$HOME|*|"

    def test_timeout(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, "exec sleep 5")
        with pytest.raises(GPTimeout) as info:
            SubprocessRunner(program).run(["show", "--status"], timeout=0.2)
        assert info.value.command == "show --status"

    def test_program_removed_after_lookup(self, tmp_path: Path) -> None:
        program = make_program(tmp_path, "true")
        runner = SubprocessRunner(program)
        assert runner.path == program
        program.unlink()
        with pytest.raises(GPNotInstalled):
            runner.run(["show"], timeout=5)

    def test_lookup_is_lazy(self, tmp_path: Path) -> None:
        runner = SubprocessRunner(tmp_path / "missing")
        with pytest.raises(GPNotInstalled):
            runner.run(["show"], timeout=5)

    @pytest.mark.parametrize("args", ["show --version", [1], None])
    def test_bad_arguments(self, tmp_path: Path, args: object) -> None:
        with pytest.raises(TypeError):
            SubprocessRunner(make_program(tmp_path, "true")).run(args, timeout=5)  # type: ignore[arg-type]

    @pytest.mark.parametrize("args", [[], ()])
    def test_empty_arguments(self, tmp_path: Path, args: list[str]) -> None:
        # Without a command the CLI starts its interactive ">>" mode and waits (#8).
        with pytest.raises(ValueError, match="must not be empty"):
            SubprocessRunner(make_program(tmp_path, "sleep 30")).run(args, timeout=5)

    @pytest.mark.parametrize("timeout", [0, -1, "5", float("nan")])
    def test_bad_timeout(self, tmp_path: Path, timeout: object) -> None:
        with pytest.raises(ValueError, match="Timeout"):
            SubprocessRunner(make_program(tmp_path, "true")).run(["show"], timeout=timeout)  # type: ignore[arg-type]

    def test_logs_commands(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        program = make_program(tmp_path, "true")
        with caplog.at_level(logging.DEBUG, logger="pardus_gp"):
            SubprocessRunner(program).run(["show", "--version"], timeout=5)
        assert "run: globalprotect show --version" in caplog.text
        assert "-> exit 0" in caplog.text
