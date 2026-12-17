# SPDX-License-Identifier: GPL-3.0-or-later
"""Run ``globalprotect`` commands.

`Runner` and `InteractiveRunner` are the interfaces the client depends on, so tests can pass fakes.

- `SubprocessRunner` runs one-shot commands with no input (``show --version``).
- `PtyRunner` runs commands that ask questions (``connect``, ``import-certificate``) in a
  pseudo-terminal, because CLIs often read secrets from the terminal rather than stdin. It detects
  prompts and answers them through a `~pardus_gp.challenge.Responder` (todo.md §9).
"""

import codecs
import contextlib
import errno
import logging
import os
import pty
import selectors
import shutil
import signal
import subprocess
import termios
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from pardus_gp.challenge import PromptPatterns, Responder
from pardus_gp.errors import GPNotInstalled, GPTimeout
from pardus_gp.i18n import _
from pardus_gp.models import CommandResult
from pardus_gp.parser import clean_output
from pardus_gp.utils import (
    GP_BINARY_NAME,
    GP_BINARY_PATH,
    LOGGER_NAME,
    PROMPT_IDLE_SECONDS,
    PTY_READ_SIZE,
    Checker,
)

logger = logging.getLogger(LOGGER_NAME)


class Runner(Protocol):
    """Runs one ``globalprotect`` command and returns what it printed."""

    def run(self, args: Sequence[str], *, timeout: float) -> CommandResult:
        """Run ``globalprotect <args>`` and wait at most `timeout` seconds."""
        ...  # pragma: no cover - protocol


class InteractiveRunner(Protocol):
    """Runs one ``globalprotect`` command that may ask questions, answering them as they come."""

    def run_interactive(
        self,
        args: Sequence[str],
        *,
        respond: Responder,
        patterns: PromptPatterns,
        timeout: float,
    ) -> CommandResult:
        """Run ``globalprotect <args>``, answer prompts with `respond`, wait at most `timeout` s."""
        ...  # pragma: no cover - protocol


def _check_run_arguments(args: object, timeout: object) -> None:
    """Raise if `args` is not a non-empty list/tuple of strings or `timeout` not a positive number.

    An empty `args` would start the CLI's interactive prompt mode (``>>``), which waits for input
    until the timeout; we never use that mode.
    """
    if not Checker.is_string_sequence(args):
        raise TypeError(_("Command arguments must be a list of strings"))
    if not args:
        raise ValueError(_("Command arguments must not be empty"))
    if not Checker.is_positive_number(timeout):
        raise ValueError(
            _("Timeout must be a positive number, got {timeout!r}").format(timeout=timeout)
        )


def find_binary(binary: str | Path | None = None) -> Path:
    """Return the path of the ``globalprotect`` program.

    Args:
        binary: an explicit path or program name; by default ``/usr/bin/globalprotect``, then
            ``globalprotect`` on ``PATH`` (for installs with a custom ``--gp-dir``).

    Raises:
        GPNotInstalled: the program was not found.

    """
    if binary is not None:
        path = Path(binary)
        if path.is_file():
            return path
        found = shutil.which(str(binary)) if path.name == str(binary) else None
        if found is None:
            raise GPNotInstalled(binary)
        return Path(found)
    if GP_BINARY_PATH.is_file():
        return GP_BINARY_PATH
    found = shutil.which(GP_BINARY_NAME)
    if found is None:
        raise GPNotInstalled(GP_BINARY_PATH)
    return Path(found)


class SubprocessRunner:
    """Runs one-shot ``globalprotect`` commands with `subprocess` (no shell, no input).

    Any other program can be given as `binary` too: the library runs ``nmcli`` this way (#60).
    """

    def __init__(self, binary: str | Path | None = None) -> None:
        """Use `binary` (see `find_binary`); it is looked up on the first run."""
        self._binary = binary
        self._path: Path | None = None

    @property
    def path(self) -> Path:
        """Return the path of the program, looking it up on first use.

        Raises:
            GPNotInstalled: the program was not found.

        """
        if self._path is None:
            self._path = find_binary(self._binary)
        return self._path

    def run(self, args: Sequence[str], *, timeout: float) -> CommandResult:
        """Run ``globalprotect <args>`` with stdin closed and wait at most `timeout` seconds.

        Raises:
            TypeError: `args` is not a list/tuple of strings.
            ValueError: `args` is empty or `timeout` is not a positive number.
            GPNotInstalled: the program was not found.
            GPTimeout: the command did not finish in time (the process is killed).

        """
        _check_run_arguments(args, timeout)
        argv = (str(self.path), *args)
        program = self.path.name
        command = " ".join(args)
        logger.debug("run: %s %s (timeout %gs)", program, command, timeout)
        started = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603 - fixed program, argument list, no shell
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            logger.warning("timeout: %s %s after %gs", program, command, timeout)
            raise GPTimeout(command, timeout) from error
        except FileNotFoundError as error:
            self._path = None
            raise GPNotInstalled(argv[0]) from error
        duration = time.monotonic() - started
        logger.debug(
            "done: %s %s -> exit %d in %.2fs", program, command, completed.returncode, duration
        )
        return CommandResult(
            args=tuple(args),
            returncode=completed.returncode,
            stdout=_decode(completed.stdout),
            stderr=_decode(completed.stderr),
            duration=duration,
        )


class PtyRunner(SubprocessRunner):
    """Runs commands that ask questions, in a pseudo-terminal, and answers the questions.

    How a prompt is found: the output stops for `idle` seconds and its last line looks like a
    question (see `PromptPatterns.detect`). Terminal echo is off, so answers (passwords, codes)
    never appear in the output.
    """

    def __init__(
        self, binary: str | Path | None = None, *, idle: float = PROMPT_IDLE_SECONDS
    ) -> None:
        """Use `binary` (see `find_binary`); treat `idle` seconds of silence as "waiting"."""
        super().__init__(binary)
        self.idle = idle

    def run_interactive(
        self,
        args: Sequence[str],
        *,
        respond: Responder,
        patterns: PromptPatterns,
        timeout: float,
    ) -> CommandResult:
        """Run ``globalprotect <args>`` and answer its prompts with `respond`.

        `timeout` does not include the time `respond` takes (a person typing a code).
        Exceptions raised by `respond` stop the command (the process is killed) and propagate.

        Raises:
            TypeError: `args` is not a list/tuple of strings.
            ValueError: `args` is empty or `timeout` is not a positive number.
            GPNotInstalled: the program was not found.
            GPTimeout: the command did not finish in time.

        """
        _check_run_arguments(args, timeout)
        argv = (str(self.path), *args)
        command = " ".join(args)
        logger.debug("run (pty): globalprotect %s (timeout %gs)", command, timeout)
        master, slave = pty.openpty()
        _quiet_terminal(slave)
        started = time.monotonic()
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed program, argument list, no shell
                argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
            )
        except FileNotFoundError as error:
            os.close(master)
            os.close(slave)
            self._path = None
            raise GPNotInstalled(argv[0]) from error
        os.close(slave)
        try:
            output = self._converse(process, master, command, respond, patterns, timeout)
        finally:
            _stop(process)
            os.close(master)
        duration = time.monotonic() - started
        logger.debug(
            "done (pty): globalprotect %s -> exit %d in %.2fs",
            command,
            process.returncode,
            duration,
        )
        return CommandResult(
            args=tuple(args), returncode=process.returncode, stdout=output, duration=duration
        )

    def _converse(
        self,
        process: "subprocess.Popen[bytes]",
        master: int,
        command: str,
        respond: Responder,
        patterns: PromptPatterns,
        timeout: float,
    ) -> str:
        """Read output, answer prompts, and return the whole output once the process ends."""
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        transcript: list[str] = []
        pending = ""  # output since the last answer
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            selector.register(master, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning("timeout (pty): globalprotect %s after %gs", command, timeout)
                    raise GPTimeout(command, timeout)
                if selector.select(timeout=min(remaining, self.idle)):
                    data = _read(master)
                    if not data:
                        break
                    text = decoder.decode(data).replace("\r\n", "\n")
                    transcript.append(text)
                    pending += text
                    continue
                if process.poll() is not None:
                    continue  # finished; drain the rest of the output
                prompt = patterns.detect(pending)
                if prompt is None:
                    continue
                logger.debug("prompt (%s): %s", prompt.kind.value, prompt.text)
                asked = time.monotonic()
                answer = respond(prompt)
                deadline += time.monotonic() - asked
                os.write(master, f"{answer}\n".encode())
                pending = ""
        transcript.append(decoder.decode(b"", final=True))
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            process.wait(timeout=remaining)
        except subprocess.TimeoutExpired as error:
            raise GPTimeout(command, timeout) from error
        return clean_output("".join(transcript))


def _decode(data: bytes) -> str:
    r"""Decode CLI output as UTF-8 and remove carriage-return overwrites (see `clean_output`).

    Decoded here rather than with ``text=True``, which would turn every ``\r`` into a new line.
    """
    return clean_output(data.decode("utf-8", errors="replace"))


def _quiet_terminal(fd: int) -> None:
    """Turn off echo (answers must not appear in the output) and CR/LF translation on `fd`."""
    attributes = termios.tcgetattr(fd)
    attributes[1] &= ~termios.ONLCR  # oflag: keep "\n" as is
    attributes[3] &= ~termios.ECHO  # lflag: do not echo what we type
    termios.tcsetattr(fd, termios.TCSANOW, attributes)


def _read(master: int) -> bytes:
    """Read from the pseudo-terminal; return b"" once the other side is closed."""
    try:
        return os.read(master, PTY_READ_SIZE)
    except OSError as error:
        if error.errno == errno.EIO:  # Linux: all slave ends closed
            return b""
        raise  # pragma: no cover - unexpected terminal error


def _stop(process: "subprocess.Popen[bytes]") -> None:
    """Kill the process and its children if it is still running, then reap it."""
    if process.poll() is None:
        with contextlib.suppress(ProcessLookupError):  # exited in between
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
