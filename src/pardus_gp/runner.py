# SPDX-License-Identifier: GPL-3.0-or-later
"""Run ``globalprotect`` commands.

`Runner` is the interface the client depends on, so tests can pass a fake one. `SubprocessRunner`
runs one-shot commands (no input). Interactive commands (``connect`` with prompts, MFA) get a
pseudo-terminal runner in milestone M2.
"""

import logging
import shutil
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from pardus_gp.errors import GPNotInstalled, GPTimeout
from pardus_gp.i18n import _
from pardus_gp.models import CommandResult
from pardus_gp.utils import GP_BINARY_NAME, GP_BINARY_PATH, LOGGER_NAME, Checker

logger = logging.getLogger(LOGGER_NAME)


class Runner(Protocol):
    """Runs one ``globalprotect`` command and returns what it printed."""

    def run(self, args: Sequence[str], *, timeout: float) -> CommandResult:
        """Run ``globalprotect <args>`` and wait at most `timeout` seconds."""
        ...  # pragma: no cover - protocol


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
    """Runs one-shot ``globalprotect`` commands with `subprocess` (no shell, no input)."""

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
            ValueError: `timeout` is not a positive number.
            GPNotInstalled: the program was not found.
            GPTimeout: the command did not finish in time (the process is killed).

        """
        if not Checker.is_string_sequence(args):
            raise TypeError(_("Command arguments must be a list of strings"))
        if not Checker.is_positive_number(timeout):
            raise ValueError(
                _("Timeout must be a positive number, got {timeout!r}").format(timeout=timeout)
            )
        argv = (str(self.path), *args)
        command = " ".join(args)
        logger.debug("run: globalprotect %s (timeout %gs)", command, timeout)
        started = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603 - fixed program, argument list, no shell
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            logger.warning("timeout: globalprotect %s after %gs", command, timeout)
            raise GPTimeout(command, timeout) from error
        except FileNotFoundError as error:
            self._path = None
            raise GPNotInstalled(argv[0]) from error
        duration = time.monotonic() - started
        logger.debug(
            "done: globalprotect %s -> exit %d in %.2fs", command, completed.returncode, duration
        )
        return CommandResult(
            args=tuple(args),
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            duration=duration,
        )
