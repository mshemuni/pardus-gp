# SPDX-License-Identifier: GPL-3.0-or-later
"""Test doubles: a runner that replays recorded ``globalprotect`` output."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from pardus_gp.models import CommandResult

FIXTURES = Path(__file__).resolve().parent / "fixtures"
UI_BUILD = FIXTURES / "ui-6.2.8-1057"


def fixture(name: str, build: Path = UI_BUILD) -> str:
    """Return the recorded output `name` (e.g. ``"show--version"``)."""
    return (build / f"{name}.txt").read_text(encoding="utf-8")


class FakeRunner:
    """Replays outputs by command; unknown commands get `default` (the client's rejection)."""

    def __init__(
        self,
        outputs: Mapping[str, str | CommandResult | BaseException],
        default: str | None = None,
    ) -> None:
        self.outputs = dict(outputs)
        self.default = default
        self.calls: list[tuple[tuple[str, ...], float]] = []

    def run(self, args: Sequence[str], *, timeout: float) -> CommandResult:
        args = tuple(args)
        self.calls.append((args, timeout))
        command = " ".join(args)
        output = self.outputs.get(command, self.default)
        if output is None:
            raise AssertionError(f"unexpected command: {command}")
        if isinstance(output, BaseException):
            raise output
        if isinstance(output, CommandResult):
            return output
        return CommandResult(args=args, returncode=0, stdout=output)


def ui_build_runner() -> FakeRunner:
    """Return a runner that behaves like the UI build 6.2.8-1057 on this project's dev machine."""
    return FakeRunner(
        {"show --version": fixture("show--version"), "show": fixture("show")},
        default=fixture("help"),
    )
