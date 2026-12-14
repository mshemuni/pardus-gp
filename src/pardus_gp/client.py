# SPDX-License-Identifier: GPL-3.0-or-later
"""`GlobalProtect`: the public API of the library.

Milestone M1 covers the client itself: which version is installed and which commands it accepts.
Connecting, status and the other commands follow in M2.

Example::

    from pardus_gp import GlobalProtect

    gp = GlobalProtect()
    print(gp.version())                  # 6.2.8-1057
    print(gp.supports("show", "--status"))
"""

from collections.abc import Sequence

from pardus_gp.errors import GPCommandFailed, GPCommandUnavailable, GPUnsupportedVersion
from pardus_gp.i18n import _
from pardus_gp.models import CommandResult, CommandSpec, Version
from pardus_gp.parser import is_unavailable, parse_commands, parse_version
from pardus_gp.runner import Runner, SubprocessRunner
from pardus_gp.utils import DEFAULT_TIMEOUT, MIN_GP_VERSION, Checker


class GlobalProtect:
    """Wrapper for the installed ``globalprotect`` CLI. Calls block until they finish."""

    def __init__(self, runner: Runner | None = None, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        """Create a client.

        Args:
            runner: runs the commands; by default a `SubprocessRunner` for the system client.
            timeout: seconds a one-shot command may run.

        Raises:
            ValueError: `timeout` is not a positive number.

        """
        if not Checker.is_positive_number(timeout):
            raise ValueError(
                _("Timeout must be a positive number, got {timeout!r}").format(timeout=timeout)
            )
        self.runner: Runner = SubprocessRunner() if runner is None else runner
        self.timeout = timeout
        self._version: Version | None = None
        self._commands: tuple[CommandSpec, ...] | None = None

    # ------------------------------------------------------------ running

    def _run(self, *args: str) -> CommandResult:
        """Run a command the client must accept.

        Raises:
            GPCommandUnavailable: the client rejected the command.
            GPCommandFailed: the command exited with a non-zero code.

        """
        result = self.runner.run(args, timeout=self.timeout)
        if is_unavailable(result.stdout):
            raise GPCommandUnavailable(result.command, parse_commands(result.stdout))
        if result.returncode != 0:
            raise GPCommandFailed(result.command, result.returncode, result.stdout + result.stderr)
        return result

    def refresh(self) -> None:
        """Forget the cached version and command list (e.g. after the client was reinstalled)."""
        self._version = None
        self._commands = None

    # ------------------------------------------------------------ version

    def version(self) -> Version:
        """Return the installed client's version (``show --version``); cached after the first call.

        Raises:
            GPNotInstalled: ``globalprotect`` was not found.
            GPParseError: the version could not be read.

        """
        if self._version is None:
            self._version = parse_version(self._run("show", "--version").stdout)
        return self._version

    def check_version(self) -> Version:
        """Return the installed version if it is supported.

        Raises:
            GPUnsupportedVersion: the client is older than 6.2.8.

        """
        found = self.version()
        if found.release < MIN_GP_VERSION:
            raise GPUnsupportedVersion(found, Version(*MIN_GP_VERSION))
        return found

    # ------------------------------------------------------------ commands

    def commands(self) -> tuple[CommandSpec, ...]:
        """Return the commands the installed client accepts (from ``help``); cached.

        The UI build accepts only ``collect-log``, ``import-certificate``, ``launch-ui`` and
        ``show --version``; the CLI-only build accepts all commands.

        Raises:
            GPParseError: the command list could not be read.

        """
        if self._commands is None:
            result = self.runner.run(("help",), timeout=self.timeout)
            self._commands = parse_commands(result.stdout)
        return self._commands

    def supports(self, command: str, options: Sequence[str] = ()) -> bool:
        """Return True if the client accepts `command` with `options`.

        A listed command without options of its own (``collect-log``) accepts any options. A
        listed command with options (``show --version``) accepts only those.

        Example: on the UI build ``supports("show", ["--version"])`` is True and
        ``supports("show", ["--status"])`` is False.
        """
        wanted = set(options)
        return any(
            spec.name == command and (not spec.options or wanted <= set(spec.options))
            for spec in self.commands()
        )

    def is_cli_build(self) -> bool:
        """Return True if this is the CLI-only build (it accepts ``connect``)."""
        return self.supports("connect")
