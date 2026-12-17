# SPDX-License-Identifier: GPL-3.0-or-later
"""Test doubles: a runner that replays recorded ``globalprotect`` output, and a fake nmcli."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from pardus_gp.challenge import Prompt, PromptPatterns, Responder
from pardus_gp.models import CommandResult
from pardus_gp.network import NetworkManager
from pardus_gp.parser import clean_output

FIXTURES = Path(__file__).resolve().parent / "fixtures"
UI_BUILD = FIXTURES / "ui-6.2.8-1057"
CLI_BUILD = FIXTURES / "cli-6.2.8-1057"


def fixture(name: str, build: Path = UI_BUILD) -> str:
    """Return the recorded output `name` (e.g. ``"show--version"``)."""
    return (build / f"{name}.txt").read_bytes().decode("utf-8")  # keep "\r" as recorded


def conversation(transcript: str, *prompts: str) -> tuple[list[str], str]:
    """Split a terminal copy into `ScriptedInteractiveRunner` steps and its final output.

    Each step ends with the next of `prompts`; what was typed after a prompt on its line is
    dropped, since `PtyRunner` turns echo off.
    """
    steps: list[str] = []
    rest = transcript
    for prompt in prompts:
        before, found, rest = rest.partition(prompt)
        if not found:
            raise AssertionError(f"prompt not in transcript: {prompt!r}")
        steps.append(before + prompt)
        rest = rest[rest.find("\n") :] if "\n" in rest else ""
    return steps, rest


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


def cli_build_runner() -> FakeRunner:
    """Return a runner that behaves like the CLI-only build 6.2.8-1057 (recorded on the VM).

    Outputs are cleaned as the real runners clean them (`clean_output`).
    """
    return FakeRunner(
        {
            "help": clean_output(fixture("help", CLI_BUILD)),
            "show --version": clean_output(fixture("show--version", CLI_BUILD)),
        },
        default=clean_output(fixture("bogus", CLI_BUILD)),
    )


class ScriptedInteractiveRunner:
    """Plays a conversation: prints each step, answers prompts through `respond`, then `final`."""

    def __init__(
        self,
        steps: Sequence[str],
        final: str = "",
        returncode: int = 0,
        by_command: Mapping[str, tuple[Sequence[str], str]] | None = None,
    ) -> None:
        self.steps = list(steps)
        self.final = final
        self.returncode = returncode
        # Optional per-command scripts, keyed by the first argument (e.g. "import-certificate").
        self.by_command = dict(by_command or {})
        self.calls: list[tuple[tuple[str, ...], float]] = []
        self.prompts: list[Prompt] = []
        self.answers: list[str] = []

    def run_interactive(
        self,
        args: Sequence[str],
        *,
        respond: Responder,
        patterns: PromptPatterns,
        timeout: float,
    ) -> CommandResult:
        args = tuple(args)
        self.calls.append((args, timeout))
        steps, final = self.by_command.get(args[0], (self.steps, self.final))
        transcript = ""
        for step in steps:
            transcript += step
            prompt = patterns.detect(step)
            if prompt is not None:
                self.prompts.append(prompt)
                self.answers.append(respond(prompt))
        transcript += final
        return CommandResult(args=args, returncode=self.returncode, stdout=transcript)


# The tunnel's DNS settings in tests (#60): addresses of the recorded fixtures' private range.
TUNNEL_DNS = ("10.0.0.53", "10.0.0.54")
TUNNEL_SUFFIXES = ("corp.example", "lab.example")
NMCLI_SHOW_DNS = "-g IP4.DNS,IP4.SEARCHES device show gpd0"


def nmcli_runner(
    outputs: Mapping[str, str | CommandResult | BaseException] | None = None,
    *,
    dns: Sequence[str] = TUNNEL_DNS,
    suffixes: Sequence[str] = TUNNEL_SUFFIXES,
) -> FakeRunner:
    """Return a runner that plays nmcli: the tunnel device has the DNS `dns` and `suffixes`.

    `outputs` add more commands; any other command fails the test (`FakeRunner`).
    """
    shown = " | ".join(dns) + "\n" + " | ".join(suffixes) + "\n"
    return FakeRunner({NMCLI_SHOW_DNS: shown, **(outputs or {})})


def fake_network(
    dns: Sequence[str] = TUNNEL_DNS, suffixes: Sequence[str] = TUNNEL_SUFFIXES
) -> NetworkManager:
    """Return a `NetworkManager` whose tunnel device has the DNS `dns` and `suffixes`."""
    return NetworkManager(nmcli_runner(dns=dns, suffixes=suffixes))
