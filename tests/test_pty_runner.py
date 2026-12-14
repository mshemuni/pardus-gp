# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for PtyRunner, with shell scripts standing in for the GlobalProtect CLI."""

import os
from pathlib import Path

import pytest

from pardus_gp.challenge import CONNECT_PROMPTS, Prompt, PromptKind
from pardus_gp.errors import GPNotInstalled, GPTimeout
from pardus_gp.runner import PtyRunner
from test_runner import make_program

LOGIN = """
printf "username: "; read -r user
printf "Password: "; read -r pass
echo "Enter the code sent by SMS to +90***12"
printf "Challenge: "; read -r code
echo "user=$user passlen=${#pass} code=$code"
echo "Connected"
"""
ANSWERS = {
    PromptKind.USERNAME: "ali",
    PromptKind.PASSWORD: "s3cret",
    PromptKind.CHALLENGE: "424242",
}


def no_prompt(prompt: Prompt) -> str:
    """Responder for commands that must not ask anything."""
    raise AssertionError(f"unexpected prompt: {prompt}")


def runner_for(tmp_path: Path, body: str) -> PtyRunner:
    return PtyRunner(make_program(tmp_path, body), idle=0.1)


def test_conversation(tmp_path: Path) -> None:
    prompts: list[Prompt] = []

    def respond(prompt: Prompt) -> str:
        prompts.append(prompt)
        return ANSWERS[prompt.kind]

    result = runner_for(tmp_path, LOGIN).run_interactive(
        ["connect", "--portal", "vpn.example.com"],
        respond=respond,
        patterns=CONNECT_PROMPTS,
        timeout=10,
    )
    assert [prompt.kind for prompt in prompts] == [
        PromptKind.USERNAME,
        PromptKind.PASSWORD,
        PromptKind.CHALLENGE,
    ]
    assert prompts[2].message == "Enter the code sent by SMS to +90***12"
    assert result.returncode == 0
    assert result.args == ("connect", "--portal", "vpn.example.com")
    assert "user=ali passlen=6 code=424242\nConnected\n" in result.stdout
    # Echo is off: answers never appear in the output.
    assert "s3cret" not in result.stdout
    assert "\r" not in result.stdout


def test_output_without_prompts(tmp_path: Path) -> None:
    result = runner_for(tmp_path, 'echo "done"; exit 4').run_interactive(
        ["disconnect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert (result.returncode, result.stdout) == (4, "done\n")


def test_non_prompt_pause_is_not_answered(tmp_path: Path) -> None:
    result = runner_for(tmp_path, 'printf "Connecting..."; sleep 0.4; echo " ok"').run_interactive(
        ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert result.stdout == "Connecting... ok\n"


def test_spinner_clear_is_removed(tmp_path: Path) -> None:
    # "\r" + spaces + "\r" before the text, split across reads (#4).
    body = r'printf "\r      "; sleep 0.2; printf "\rRetrieving configuration...\nok\n"'
    result = runner_for(tmp_path, body).run_interactive(
        ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert result.stdout == "Retrieving configuration...\nok\n"


def test_escape_codes_are_removed(tmp_path: Path) -> None:
    # An escape sequence split across reads (#5).
    body = r'printf "\033["; sleep 0.2; printf "4mWarning\033[0m: untrusted\n"'
    result = runner_for(tmp_path, body).run_interactive(
        ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert result.stdout == "Warning: untrusted\n"


def test_utf8_split_across_reads(tmp_path: Path) -> None:
    body = r"printf '\304'; sleep 0.3; printf '\261 Şifre ok\n'"  # "ı" split in two writes
    result = runner_for(tmp_path, body).run_interactive(
        ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert result.stdout == "ı Şifre ok\n"


def test_timeout_kills_process(tmp_path: Path) -> None:
    marker = tmp_path / "pid"
    runner = runner_for(tmp_path, f"echo $$ > {marker}; exec sleep 30")
    with pytest.raises(GPTimeout) as info:
        runner.run_interactive(
            ["show", "--status"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=0.5
        )
    assert info.value.command == "show --status"
    pid = int(marker.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_time_answering_is_not_counted(tmp_path: Path) -> None:
    import time

    def slow(prompt: Prompt) -> str:
        time.sleep(1.0)
        return "x"

    result = runner_for(tmp_path, 'printf "OTP: "; read -r c; echo "ok $c"').run_interactive(
        ["connect"], respond=slow, patterns=CONNECT_PROMPTS, timeout=0.9
    )
    assert result.stdout.endswith("ok x\n")


def test_respond_error_stops_the_command(tmp_path: Path) -> None:
    def refuse(prompt: Prompt) -> str:
        raise RuntimeError("no")

    with pytest.raises(RuntimeError, match="no"):
        runner_for(tmp_path, 'printf "Password: "; read -r p').run_interactive(
            ["connect"], respond=refuse, patterns=CONNECT_PROMPTS, timeout=10
        )


def test_exits_while_prompt_pending(tmp_path: Path) -> None:
    result = runner_for(tmp_path, 'printf "Password: "').run_interactive(
        ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=10
    )
    assert result.stdout == "Password: "


def test_children_keep_terminal_open(tmp_path: Path) -> None:
    # The CLI exits but a child keeps the terminal open: still a timeout, not a hang.
    with pytest.raises(GPTimeout):
        runner_for(tmp_path, "sleep 30 & echo started").run_interactive(
            ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=0.5
        )


def test_not_installed(tmp_path: Path) -> None:
    with pytest.raises(GPNotInstalled):
        PtyRunner(tmp_path / "missing").run_interactive(
            ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=1
        )


def test_program_removed_after_lookup(tmp_path: Path) -> None:
    runner = runner_for(tmp_path, "true")
    program = runner.path
    program.unlink()
    with pytest.raises(GPNotInstalled):
        runner.run_interactive(["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=1)


@pytest.mark.parametrize(("args", "timeout"), [("connect", 1), (["connect"], 0)])
def test_bad_arguments(tmp_path: Path, args: object, timeout: float) -> None:
    with pytest.raises((TypeError, ValueError)):
        runner_for(tmp_path, "true").run_interactive(
            args,  # type: ignore[arg-type]
            respond=no_prompt,
            patterns=CONNECT_PROMPTS,
            timeout=timeout,
        )


def test_empty_arguments(tmp_path: Path) -> None:
    # Without a command the CLI starts its interactive ">>" mode and waits (#8).
    with pytest.raises(ValueError, match="must not be empty"):
        runner_for(tmp_path, "sleep 30").run_interactive(
            [], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=5
        )


def test_output_closed_but_process_running(tmp_path: Path) -> None:
    # The CLI closes its terminal but keeps running: a timeout, not a hang.
    body = "exec 0<&- 1>&- 2>&-; exec sleep 30"
    with pytest.raises(GPTimeout):
        runner_for(tmp_path, body).run_interactive(
            ["connect"], respond=no_prompt, patterns=CONNECT_PROMPTS, timeout=0.5
        )
