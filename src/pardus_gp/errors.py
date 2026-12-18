# SPDX-License-Identifier: GPL-3.0-or-later
"""Exceptions of Pardus GP Client.

Rule (todo.md §7): raise Python's built-in exceptions when one fits (``ValueError``,
``TypeError``, ``FileNotFoundError``, ...). The classes here exist only for GlobalProtect-specific
cases. Where a case is *also* a built-in one, the class inherits from both, so callers that do not
know our classes still catch it (``except FileNotFoundError``, ``except TimeoutError``).

Every `GPError` has a stable `code` for programs and a translated message for people. Messages
never contain secrets.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar

from pardus_gp.i18n import _
from pardus_gp.models import CommandSpec, Version


class GPError(Exception):
    """Base class of every Pardus GP Client error: ``except GPError`` catches all of them."""

    code: ClassVar[str] = "error"

    def __init__(self, message: str) -> None:
        """Store the (already translated) message."""
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        """Return the translated message."""
        return self.message


class GPNotInstalled(GPError, FileNotFoundError):
    """The ``globalprotect`` program was not found."""

    code: ClassVar[str] = "not_installed"

    def __init__(self, binary: str | Path) -> None:
        """Build the message for the missing `binary`."""
        super().__init__(
            _("GlobalProtect is not installed: {binary} not found").format(binary=binary)
        )
        self.binary = str(binary)


class GPTimeout(GPError, TimeoutError):
    """A ``globalprotect`` command did not finish in time."""

    code: ClassVar[str] = "timeout"

    def __init__(self, command: str, timeout: float) -> None:
        """Build the message for `command` that ran longer than `timeout` seconds."""
        super().__init__(
            _("GlobalProtect command '{command}' timed out after {timeout:g} s").format(
                command=command, timeout=timeout
            )
        )
        self.command = command
        self.timeout = timeout


class GPCommandUnavailable(GPError):
    """The installed GlobalProtect client does not accept this command (e.g. the UI build)."""

    code: ClassVar[str] = "command_unavailable"

    def __init__(self, command: str, supported: Iterable[CommandSpec] = ()) -> None:
        """Build the message for the rejected `command`; keep the commands that are accepted."""
        super().__init__(
            _(
                "This GlobalProtect client does not support '{command}'. "
                "Install the CLI-only GlobalProtect package."
            ).format(command=command)
        )
        self.command = command
        self.supported = tuple(supported)


class GPCommandFailed(GPError):
    """``globalprotect`` reported an error; keeps its exit code, output and the client's reason.

    The CLI-only build exits with code 0 on errors too (#7), so `returncode` may be 0; `reason`
    is then the client's own (untranslated) error text, e.g. ``Cannot connect to GlobalProtect
    Portal.``.
    """

    code: ClassVar[str] = "command_failed"

    def __init__(
        self, command: str, returncode: int, output: str, reason: str | None = None
    ) -> None:
        """Build the message for `command` that failed with `returncode`, `output` and `reason`."""
        super().__init__(self._describe(command, returncode, reason))
        self.command = command
        self.returncode = returncode
        self.output = output
        self.reason = reason

    def _describe(self, command: str, returncode: int, reason: str | None) -> str:
        """Return the translated message; subclasses word it differently."""
        if reason:
            return _("GlobalProtect command '{command}' failed: {reason}").format(
                command=command, reason=reason
            )
        return _("GlobalProtect command '{command}' failed (exit code {returncode})").format(
            command=command, returncode=returncode
        )


class GPUsageError(GPCommandFailed):
    """``globalprotect`` rejected the options of a command or their values (#7).

    The command itself is accepted (unlike `GPCommandUnavailable`), but the client printed e.g.
    ``Wrong usage, …`` or ``Usage: …``.
    """

    code: ClassVar[str] = "wrong_usage"

    def __init__(self, command: str, returncode: int, output: str, reason: str) -> None:
        """Build the message for `command` whose options were rejected with `reason`."""
        super().__init__(command, returncode, output, reason)

    def _describe(self, command: str, returncode: int, reason: str | None) -> str:
        """Return the translated message."""
        return _("GlobalProtect rejected the options of '{command}': {reason}").format(
            command=command, reason=reason
        )


class GPNotConnected(GPCommandFailed):
    """``globalprotect`` found no connection to act on (#17).

    ``disconnect`` with nothing connected prints ``Configuration was not downloaded, cannot be
    disconnected.`` and exits with code 0. Callers that only want the tunnel down can catch this
    one and carry on.
    """

    code: ClassVar[str] = "not_connected"

    def __init__(self, command: str, returncode: int, output: str, reason: str) -> None:
        """Build the message for `command` that found no connection, with the client's `reason`."""
        super().__init__(command, returncode, output, reason)

    def _describe(self, command: str, returncode: int, reason: str | None) -> str:
        """Return the translated message."""
        return _("GlobalProtect is not connected; '{command}' did nothing: {reason}").format(
            command=command, reason=reason
        )


class GPBusy(GPCommandFailed):
    """Another ``globalprotect`` command runs; the client allows one at a time (#41).

    While e.g. a ``connect`` waits for a password or OTP, every other command prints ``Unable to
    establish a new GlobalProtect connection as a GlobalProtect connection is already established
    …`` and exits with code 1. Nothing was done; the same command can be tried again later.
    """

    code: ClassVar[str] = "busy"

    def __init__(self, command: str, returncode: int, output: str, reason: str) -> None:
        """Build the message for `command` that was refused, with the client's `reason`."""
        super().__init__(command, returncode, output, reason)

    def _describe(self, command: str, returncode: int, reason: str | None) -> str:
        """Return the translated message (the client's long text stays in `reason`)."""
        return _(
            "GlobalProtect is busy with another command; '{command}' was not run. "
            "Try again when it ends."
        ).format(command=command)


class GPOtherUser(GPCommandFailed):
    """GlobalProtect runs for another user and refused this one's command (#62).

    Its agent (``PanGPA``) runs for one user at a time, on a port shared by the whole machine, and
    answers every other user's command with ``GlobalProtect is running for user <name>. Please
    logout and and login back …`` (exit code 0). Nothing was run. It works again for this user only
    after `user` logs out and this user logs in again; a user reached with ``su`` or ``sudo`` has
    no agent of their own at all.
    """

    code: ClassVar[str] = "other_user"

    def __init__(self, command: str, returncode: int, output: str, reason: str, user: str) -> None:
        """Build the message for `command` refused because the agent runs for `user`."""
        self.user = user
        super().__init__(command, returncode, output, reason)

    def _describe(self, command: str, returncode: int, reason: str | None) -> str:
        """Return the translated message (the client's text stays in `reason`)."""
        return _(
            "GlobalProtect is in use by user {user}, so '{command}' was not run. One user at a "
            "time can use it: once {user} logs out, log out and back in to use it."
        ).format(user=self.user, command=command)


class GPKeyringUnavailable(GPError):
    """No unlocked system keyring to keep a password in (#26).

    No Secret Service (an SSH session, no keyring daemon), no PyGObject/libsecret, no default
    keyring, or a locked one. Passwords are then asked every time; they are never written to a
    file instead.
    """

    code: ClassVar[str] = "keyring_unavailable"

    def __init__(self, reason: str) -> None:
        """Build the message with the (translated) `reason`."""
        super().__init__(_("The system keyring cannot be used: {reason}").format(reason=reason))
        self.reason = reason


class GPNotAllowed(GPError, PermissionError):
    """The portal does not allow changing this setting (e.g. ``show --ssl-only`` says so)."""

    code: ClassVar[str] = "not_allowed"

    def __init__(self, setting: str) -> None:
        """Build the message for the locked `setting`."""
        super().__init__(
            _("The GlobalProtect portal does not allow changing '{setting}'").format(
                setting=setting
            )
        )
        self.setting = setting


class GPPortalChanged(GPError):
    """``connect`` named a portal other than the one GlobalProtect remembers (#21).

    After a login, GlobalProtect sends the remembered portal's saved username and password to any
    portal named next, without asking, even with ``--username``. Pass ``forget_saved=True`` to
    `~pardus_gp.client.GlobalProtect.connect` to clear the saved credentials first.
    """

    code: ClassVar[str] = "portal_changed"

    def __init__(self, portal: str, remembered: str) -> None:
        """Build the message for connecting to `portal` while `remembered` is the saved one."""
        super().__init__(
            _(
                "GlobalProtect would send the saved credentials of {remembered} to {portal}; "
                "clear them first (forget_saved=True)"
            ).format(remembered=remembered, portal=portal)
        )
        self.portal = portal
        self.remembered = remembered


class GPParseError(GPError):
    """The output of ``globalprotect`` was not understood (a new client version?)."""

    code: ClassVar[str] = "parse_error"

    def __init__(self, command: str, output: str) -> None:
        """Build the message for `command` whose `output` could not be read."""
        super().__init__(
            _("Cannot understand the output of GlobalProtect command '{command}'").format(
                command=command
            )
        )
        self.command = command
        self.output = output


class GPUnsupportedVersion(GPError):
    """The installed GlobalProtect client is older than the minimum we support."""

    code: ClassVar[str] = "unsupported_version"

    def __init__(self, found: Version, minimum: Version) -> None:
        """Build the message for client version `found`, older than `minimum`."""
        super().__init__(
            _("GlobalProtect {found} is too old: version {minimum} or newer is required").format(
                found=found, minimum=minimum
            )
        )
        self.found = found
        self.minimum = minimum


class GPAuthError(GPError):
    """Login failed: credentials rejected, or a question could not be answered."""

    code: ClassVar[str] = "auth_failed"

    def __init__(self, message: str | None = None) -> None:
        """Use `message`, or a general "login failed" message."""
        super().__init__(message or _("GlobalProtect login failed"))

    @classmethod
    def rejected(cls) -> "GPAuthError":
        """Return the error for a login GlobalProtect refused (wrong password or code, #47)."""
        return cls(
            _("GlobalProtect rejected the login: wrong username, password or code. Try again.")
        )


class GPChallengeRequired(GPAuthError):
    """GlobalProtect asked a question (e.g. an MFA code) but no ``on_challenge`` handler exists."""

    code: ClassVar[str] = "challenge_required"

    def __init__(self, prompt: str) -> None:
        """Build the message for the unanswered `prompt`."""
        super().__init__(
            _("GlobalProtect asks '{prompt}' but there is no handler to answer it").format(
                prompt=prompt
            )
        )
        self.prompt = prompt


class GPChallengeCancelled(GPAuthError):
    """The person cancelled a question (the ``on_challenge`` handler returned None)."""

    code: ClassVar[str] = "challenge_cancelled"

    def __init__(self, prompt: str) -> None:
        """Build the message for the cancelled `prompt`."""
        super().__init__(_("Cancelled at '{prompt}'").format(prompt=prompt))
        self.prompt = prompt
