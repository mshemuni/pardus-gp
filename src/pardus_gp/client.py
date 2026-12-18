# SPDX-License-Identifier: GPL-3.0-or-later
r"""`GlobalProtect`: the public API of the library.

Example::

    from pardus_gp import GlobalProtect, UsernameAuth

    gp = GlobalProtect()
    print(gp.version())                         # 6.2.8-1057
    print(gp.supports("show", ["--status"]))

    def ask(challenge):                         # MFA: called for every code/question
        return input(f"{challenge.message}\n{challenge.prompt} ")

    gp.connect("vpn.example.com", auth=UsernameAuth("ali", "secret"), on_challenge=ask)

``connect`` and ``disconnect`` check the client's success text (#22); read the state with
``status()``. ``import_certificate``'s success text is still unverified (todo.md M2).
"""

import errno
import logging
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from pardus_gp.auth import Authentication, CertificateAuth, PasscodeAnswer
from pardus_gp.challenge import (
    CERTIFICATE_PROMPTS,
    CONNECT_PROMPTS,
    DISCONNECT_PROMPTS,
    REMOVE_USER_PROMPTS,
    Challenge,
    ChallengeHandler,
    Prompt,
    PromptKind,
    PromptPatterns,
)
from pardus_gp.errors import (
    GPAuthError,
    GPBusy,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPCommandFailed,
    GPCommandUnavailable,
    GPError,
    GPNotAllowed,
    GPNotConnected,
    GPOtherUser,
    GPParseError,
    GPPortalChanged,
    GPTimeout,
    GPUnsupportedVersion,
    GPUsageError,
)
from pardus_gp.i18n import _
from pardus_gp.models import (
    CommandResult,
    CommandSpec,
    ConnectionDetails,
    ConnectionState,
    Directories,
    HostState,
    KnownPortal,
    ManualGateway,
    SslOnlySetting,
    Statistics,
    Status,
    Version,
)
from pardus_gp.network import NetworkManager
from pardus_gp.parser import (
    clean_output,
    find_busy,
    find_error,
    find_login_host,
    find_not_connected,
    find_other_user,
    find_set_failure,
    find_status,
    find_support_file,
    find_usage_error,
    is_unavailable,
    parse_commands,
    parse_details,
    parse_directories,
    parse_host_state,
    parse_manual_gateways,
    parse_notifications,
    parse_ssl_only,
    parse_statistics,
    parse_status,
    parse_version,
    parse_welcome_page,
    reports_connected,
)
from pardus_gp.portals import read_known_portals
from pardus_gp.runner import InteractiveRunner, PtyRunner, Runner, SubprocessRunner
from pardus_gp.utils import (
    COLLECT_LOG_TIMEOUT,
    CONFIRM_YES,
    CONNECT_TIMEOUT,
    DEFAULT_TIMEOUT,
    GP_DATA_OUTPUT_ARGS,
    GP_HOST_STATE_CATEGORIES,
    GP_IMPORT_CERTIFICATE_OK,
    GP_KNOWN_OPTIONS,
    GP_LOG_LEVELS,
    GP_LOGIN_REJECTED_PATTERN,
    GP_NO_ERROR_TEXTS,
    GP_PREFERRED_GATEWAY_FAILURES,
    GP_REMOVE_USER_OK,
    GP_RESUBMIT_HIP_OK,
    GP_SET_LOG_OK,
    GP_SET_NOT_ALLOWED,
    GP_SSL_ONLY_VALUES,
    LOGGER_NAME,
    MIN_GP_VERSION,
    SESSION_WAIT,
    Checker,
)

logger = logging.getLogger(LOGGER_NAME)

# One turn at the client for the whole process (#45): GlobalProtect's session is per user, not per
# `GlobalProtect` object. Re-entrant, so a command may run another inside its turn.
_SESSION = threading.RLock()


def ends_at(output: str, question: str, answer: str = "") -> bool:
    """Return True if `output` prints nothing after the last `question` (the command stopped there).

    `answer` right after the question is skipped: a terminal with echo on shows it there (the
    recorded fixtures show ``(y/n)?n``), and it is not output of the command.
    """
    _before, found, after = output.rpartition(question)
    if not found:
        return False
    return not after.lstrip(" ").removeprefix(answer).strip()


class GlobalProtect:
    """Wrapper for the installed ``globalprotect`` CLI. Calls block until they finish."""

    def __init__(
        self,
        runner: Runner | None = None,
        *,
        interactive_runner: InteractiveRunner | None = None,
        auth: Authentication | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: float = CONNECT_TIMEOUT,
        session_wait: float = SESSION_WAIT,
        network: NetworkManager | None = None,
    ) -> None:
        """Create a client.

        Args:
            runner: runs one-shot commands; by default a `SubprocessRunner`.
            interactive_runner: runs commands that ask questions; by default a `PtyRunner`.
            auth: default login method for `connect` (can be overridden per call).
            timeout: seconds a one-shot command may run.
            connect_timeout: seconds ``connect`` may run, not counting time spent answering.
            session_wait: seconds a command waits for another command of this program (#45).
            network: applies the gateway's DNS settings after a connect and reads them back
                (#60); by default a `NetworkManager`.

        Raises:
            ValueError: a timeout is not a positive number.

        """
        for value in (timeout, connect_timeout, session_wait):
            if not Checker.is_positive_number(value):
                raise ValueError(
                    _("Timeout must be a positive number, got {timeout!r}").format(timeout=value)
                )
        self.runner: Runner = SubprocessRunner() if runner is None else runner
        self.interactive_runner: InteractiveRunner = (
            PtyRunner() if interactive_runner is None else interactive_runner
        )
        self.auth = auth
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.session_wait = session_wait
        self.network = NetworkManager() if network is None else network
        self._version: Version | None = None
        self._commands: tuple[CommandSpec, ...] | None = None

    # ------------------------------------------------------------ running

    @contextmanager
    def _session(self, args: Sequence[str]) -> Iterator[None]:
        """Hold this program's turn at the client while `args` runs (#45).

        The client runs one session at a time (#41): two of our own threads running commands at
        once would refuse each other. So every command of this process takes `_SESSION` first and
        waits up to `session_wait` seconds for the one before it. Behind a long command (a connect
        waiting for an OTP) the wait ends with `GPBusy`, and nothing is run.
        """
        if not _SESSION.acquire(timeout=self.session_wait):
            command = " ".join(args)
            logger.debug("no turn at the client for %s", args[0] if args else "?")
            raise GPBusy(command, 0, "", _("another command of this program is still running"))
        try:
            yield
        finally:
            _SESSION.release()

    def _run(self, *args: str) -> CommandResult:
        """Run a command the client must accept.

        Raises:
            GPCommandUnavailable: the client rejected the command.
            GPUsageError: the client rejected the command's options.
            GPNotConnected: there is no connection to act on (e.g. ``disconnect``).
            GPCommandFailed: the command failed (see `_check`).

        """
        with self._session(args):
            result = self.runner.run(args, timeout=self.timeout)
        return self._check(result)

    @staticmethod
    def _check(result: CommandResult) -> CommandResult:
        """Return `result` if the command was accepted and succeeded; raise otherwise.

        The CLI-only build exits with code 0 on errors too (#7), so the output decides: a
        rejection, a usage message, an ``Error: …`` line, empty output from a ``show`` option, or a
        non-zero exit code. A "not connected" message (#17) raises `GPNotConnected`; another
        ``globalprotect`` session running (#41) raises `GPBusy`, and the agent running for another
        user (#62) `GPOtherUser`, both for every command. The output of
        ``help`` and ``show --error`` looks like an error but is data, so only the rejection and
        the exit code count there.
        """
        if is_unavailable(result.stdout):
            # Only the UI build lists the accepted commands after its rejection (#2).
            try:
                supported = parse_commands(result.stdout)
            except GPParseError:
                supported = ()
            raise GPCommandUnavailable(result.command, supported)
        output = result.stdout + result.stderr
        busy = find_busy(output)
        if busy is not None:
            # Never data: even `help` and `show --error` are refused while another session runs.
            raise GPBusy(result.command, result.returncode, output, busy)
        other_user = find_other_user(output)
        if other_user is not None:
            # Never data either: `show --error` would print the refusal as the last error (#62).
            user, line = other_user
            raise GPOtherUser(result.command, result.returncode, output, line, user)
        is_data = result.args in GP_DATA_OUTPUT_ARGS
        usage = None if is_data else find_usage_error(output)
        if usage is not None:
            raise GPUsageError(result.command, result.returncode, output, usage)
        not_connected = None if is_data else find_not_connected(output)
        if not_connected is not None:
            raise GPNotConnected(result.command, result.returncode, output, not_connected)
        reason = None if is_data else find_error(output)
        if (
            reason is None
            and not is_data
            and result.args[:1] == ("show",)
            and not clean_output(output).strip()
        ):
            reason = _("no output")
        if reason is not None or result.returncode != 0:
            raise GPCommandFailed(result.command, result.returncode, output, reason)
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
            with self._session(("help",)):
                result = self.runner.run(("help",), timeout=self.timeout)
            self._commands = parse_commands(result.stdout)
        return self._commands

    def supports(self, command: str, options: Sequence[str] = ()) -> bool:
        """Return True if the client accepts `command` with `options`.

        A listed command with options (``show --version``) accepts only those. For a listed
        command without options of its own, the options come from `known_options` (the CLI-only
        build's ``help`` lists none, #6); if those are unknown too, it accepts any options.

        Example: on the UI build ``supports("show", ["--version"])`` is True and
        ``supports("show", ["--status"])`` is False.
        """
        wanted = set(options)
        for spec in self.commands():
            if spec.name != command:
                continue
            allowed = spec.options or (self.known_options(command) if wanted else None)
            if allowed is None or wanted <= set(allowed):
                return True
        return False

    def known_options(self, command: str) -> tuple[str, ...] | None:
        """Return the options `command` accepts on the installed client, from the man page.

        The table (`GP_KNOWN_OPTIONS`, todo.md §10) is per client release; the newest release
        not newer than the installed one is used. Returns None if the options are not known
        (unknown command, older client, or the version cannot be read).
        """
        try:
            release = self.version().release
        except GPError:
            return None
        releases = [since for since in GP_KNOWN_OPTIONS if since <= release]
        if not releases:
            return None
        return GP_KNOWN_OPTIONS[max(releases)].get(command)

    def is_cli_build(self) -> bool:
        """Return True if this is the CLI-only build (it accepts ``connect``)."""
        return self.supports("connect")

    # ------------------------------------------------------------ status

    def status(self) -> Status:
        """Return the connection status (``show --status``).

        Raises:
            GPCommandUnavailable: the client does not accept ``show --status`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: the output has no ``GlobalProtect status:`` line (a new client version?).

        """
        status = parse_status(self._run("show", "--status").stdout)
        logger.debug("status: %s (%s)", status.state.value, status.text)
        return status

    def last_error(self) -> str | None:
        """Return the last error the client remembers (``show --error``), or None if it has none.

        This is history, not the current state (#14): the client keeps the message after the
        attempt has ended, and a fresh install already shows one (``Invalid portal address…``).
        Read the connection state from ``show --status``; show this only as "last error", and
        notify about it only when it changes. Empty output and ``No error.`` (#28) mean no error is
        remembered.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --error`` (UI build).
            GPCommandFailed: the command failed (non-zero exit code).

        """
        output = self._run("show", "--error").stdout
        message = find_error(output)
        if message is None:
            message = clean_output(output).strip()
        if message.rstrip(".").strip().casefold() in GP_NO_ERROR_TEXTS:
            return None
        return message or None

    # ------------------------------------------------------------ settings

    def ssl_only(self) -> SslOnlySetting:
        """Return the SSL-only setting (``show --ssl-only``) and whether the portal lets it change.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --ssl-only`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: the output is not ``yes``/``no`` (a new client version?).

        """
        return parse_ssl_only(self._run("show", "--ssl-only").stdout)

    def set_config(self, *, ssl_only: bool) -> CommandResult:
        """Turn SSL-only on or off: ``globalprotect set-config --ssl-only yes|no``.

        The man page describes a toggle without a value, but the 6.2.8 client rejects that form
        with its usage text; it accepts ``yes`` and ``no`` (#12). It reports a failure only as text
        (``Set ssl-only is failed, error is  Not allowed from portal.``, exit code 0).

        Raises:
            TypeError: `ssl_only` is not a bool.
            GPCommandUnavailable: the client does not accept ``set-config`` (UI build).
            GPNotAllowed: the portal does not allow changing SSL-only.
            GPUsageError: the client rejected the syntax.
            GPCommandFailed: the command failed for another reason.

        """
        if not isinstance(ssl_only, bool):
            raise TypeError(_("{name} must be True or False").format(name="ssl_only"))
        if not self.supports("set-config", ["--ssl-only"]):
            raise GPCommandUnavailable("set-config", self.commands())
        result = self._run("set-config", "--ssl-only", GP_SSL_ONLY_VALUES[ssl_only])
        reason = find_set_failure(result.stdout)
        if reason is None:
            logger.info("ssl-only set to %s", GP_SSL_ONLY_VALUES[ssl_only])
            return result
        if reason.rstrip(".").casefold() == GP_SET_NOT_ALLOWED.casefold():
            raise GPNotAllowed("ssl-only")
        raise GPCommandFailed(result.command, result.returncode, result.stdout, reason)

    # ------------------------------------------------------------ portals

    def known_portals(self, path: Path | None = None) -> tuple[KnownPortal, ...]:
        """Return the portals GlobalProtect remembers, last-used first (for a portal dropdown).

        Read-only, from ``~/.GlobalProtect/pangpa.xml`` (or `path`). Never raises: an unreadable
        or changed file gives an empty tuple. `connect` accepts any portal, listed or not.
        """
        return read_known_portals(path)

    # ------------------------------------------------------------ interactive commands

    def _interact(
        self,
        args: Sequence[str],
        *,
        auth: Authentication | None,
        on_challenge: ChallengeHandler | None,
        patterns: PromptPatterns,
        timeout: float,
        auto_confirm: bool = False,
    ) -> CommandResult:
        """Run a command that may ask questions and answer them.

        Who answers a prompt, in order:

        0. Nobody, when the client says it rejected the login (``Invalid username or password``,
           printed after a wrong OTP and looking like a prompt, #47): `GPAuthError` at once, so
           no password is sent in reply. The same if the command ends with that text.
        1. `auth` (username, password, passphrase). If the same host asks the same thing twice,
           the first answer was rejected: `GPAuthError`. The host is the one named in the last
           ``<host> - … Enter login credentials`` line, so a gateway may ask again for what the
           portal already asked (#19); with no such line, all prompts count as one host.
        2. ``y`` for a yes/no question, only if `auto_confirm` (the caller already asked for it).
        3. `on_challenge`, with a `Challenge` (MFA codes, security questions, unknown prompts).

        If the command ends right after a yes/no question, with nothing printed after it, it did
        not go on: the CLI-only build stops that way, with exit code 0 and no error, when ``n`` is
        answered to the untrusted-certificate question (#9). That raises `GPChallengeCancelled`.

        Raises:
            GPChallengeRequired: a question came but `on_challenge` is None.
            GPChallengeCancelled: `on_challenge` returned None, or the command stopped right after
                a yes/no question.
            GPAuthError: the client rejected the login, or a credential was asked again by the
                same host (rejected).
            TypeError: `on_challenge` returned something other than a string.
            ValueError: an answer contains a line break.

        """
        answered: set[tuple[str | None, PromptKind]] = set()  # (asking host, prompt kind)
        host: str | None = None  # who asks, from the last "<host> - … Enter login credentials"
        confirms: list[tuple[str, str]] = []  # yes/no questions asked and their answers

        def respond(prompt: Prompt) -> str:
            nonlocal host
            if GP_LOGIN_REJECTED_PATTERN.search(prompt.text):
                logger.info("login rejected by the client")
                raise GPAuthError.rejected()
            host = find_login_host(prompt.message) or host
            answer = auth.respond(prompt) if auth is not None else None
            if answer is not None:
                if (host, prompt.kind) in answered:
                    raise GPAuthError()
                answered.add((host, prompt.kind))
            elif prompt.kind is PromptKind.CONFIRM and auto_confirm:
                answer = CONFIRM_YES
            elif on_challenge is None:
                raise GPChallengeRequired(prompt.text)
            else:
                answer = on_challenge(Challenge.from_prompt(prompt))
                if answer is None:
                    raise GPChallengeCancelled(prompt.text)
                if not isinstance(answer, str):
                    raise TypeError(_("The answer to a question must be a string"))
            if "\n" in answer or "\r" in answer:
                raise ValueError(_("An answer must be a single line"))
            if prompt.kind is PromptKind.CONFIRM:
                confirms.append((prompt.text, answer))
            return answer

        with self._session(args):
            result = self.interactive_runner.run_interactive(
                args, respond=respond, patterns=patterns, timeout=timeout
            )
        if GP_LOGIN_REJECTED_PATTERN.search(clean_output(result.stdout)):
            logger.info("login rejected by the client")
            raise GPAuthError.rejected()
        result = self._check(result)
        if confirms and ends_at(result.stdout, *confirms[-1]):
            raise GPChallengeCancelled(confirms[-1][0])
        return result

    def import_certificate(
        self,
        path: str | Path,
        passphrase: str | None = None,
        *,
        on_challenge: ChallengeHandler | None = None,
    ) -> None:
        """Import a client certificate (``.p12``): ``globalprotect import-certificate``.

        Args:
            path: the certificate file.
            passphrase: its passphrase; if None and one is asked, `on_challenge` is asked.
            on_challenge: answers other questions.

        Raises:
            FileNotFoundError: `path` does not exist.
            GPCommandFailed: the client did not report success.

        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(
                errno.ENOENT, _("Certificate file not found: {path}").format(path=path), str(path)
            )
        result = self._interact(
            ["import-certificate", "--location", str(path)],
            auth=CertificateAuth(path, passphrase),
            on_challenge=on_challenge,
            patterns=CERTIFICATE_PROMPTS,
            timeout=self.timeout,
        )
        if GP_IMPORT_CERTIFICATE_OK not in result.stdout:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("certificate imported: %s", path)

    def connect(
        self,
        portal: str | None = None,
        *,
        gateway: str | None = None,
        auth: Authentication | None = None,
        on_challenge: ChallengeHandler | None = None,
        forget_saved: bool = False,
    ) -> CommandResult:
        """Connect to `portal` (or straight to `gateway`): ``globalprotect connect``.

        Credentials come from `auth` (or the client's default); MFA codes and other questions go
        to `on_challenge`. Returns the command's output once the client reports ``Connected``
        (#22); `status` reads the state later on.

        Once connected, the gateway's DNS servers and suffixes are given to the tunnel device
        through NetworkManager (#60, `NetworkManager.apply_gateway_dns`). That never raises: if it
        fails, the connection stays up and `details` shows none.

        GlobalProtect sends the saved credentials of the portal it remembers (the last-used one in
        `known_portals`) to any `portal` named, without asking, even with ``--username`` (#21).
        So a `portal` other than the remembered one is refused unless `forget_saved` is True,
        which runs `remove_user` first: that disconnects and clears the saved credentials. A
        connect with only a `gateway` is not checked.

        If the attempt stops once the client has started (a question not answered or cancelled,
        credentials rejected, a timeout, Ctrl-C), the agent may keep it going on its own (#30):
        ``show --status`` stayed at ``Discovering network...``. So ``disconnect`` is run before
        the error is raised again. That is best effort: if it fails, or asks for a passcode, the
        original error is still the one raised.

        Raises:
            ValueError: neither `portal` nor `gateway` given, or one is not a valid host name.
            TypeError: `forget_saved` is not a bool.
            GPCommandUnavailable: this client cannot connect (UI build).
            GPPortalChanged: `portal` is not the remembered portal and `forget_saved` is False.
            GPChallengeCancelled: a question was cancelled, or the client stopped after a yes/no
                question, e.g. ``n`` to the untrusted-certificate warning (#9).
            GPChallengeRequired, GPAuthError: see `_interact`.
            GPCommandFailed: the client reported an error, or ended without ``Connected``.
            GPTimeout: no result within ``connect_timeout`` seconds.

        """
        if portal is None and gateway is None:
            raise ValueError(_("Give a portal or a gateway to connect to"))
        for host in (portal, gateway):
            if host is not None and not Checker.is_host(host):
                raise ValueError(_("Not a valid host name: {host!r}").format(host=host))
        if not isinstance(forget_saved, bool):
            raise TypeError(_("{name} must be True or False").format(name="forget_saved"))
        if not self.supports("connect"):
            raise GPCommandUnavailable("connect", self.commands())
        remembered = None if portal is None else self._remembered_portal()
        if (
            portal is not None
            and remembered is not None
            and remembered.casefold() != portal.casefold()
        ):
            if not forget_saved:
                raise GPPortalChanged(portal, remembered)
            self.remove_user(on_challenge=on_challenge)
        auth = self.auth if auth is None else auth
        if auth is not None:
            auth.prepare(self)
        args = ["connect"]
        if portal is not None:
            args += ["--portal", portal]
        if gateway is not None:
            args += ["--gateway", gateway]
        if auth is not None:
            args += auth.connect_args()
        logger.info("connect: portal %s, gateway %s", portal, gateway)
        try:
            result = self._interact(
                args,
                auth=auth,
                on_challenge=on_challenge,
                patterns=CONNECT_PROMPTS,
                timeout=self.connect_timeout,
            )
        except (GPAuthError, GPTimeout, KeyboardInterrupt) as error:
            logger.warning("connect failed: %s", getattr(error, "code", type(error).__name__))
            self._end_failed_connect(error)
            raise
        if not reports_connected(result.stdout):
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("connected to %s in %.1fs", portal or gateway, result.duration)
        self.network.apply_gateway_dns()
        return result

    def _end_failed_connect(self, error: BaseException) -> None:
        """Run ``disconnect`` after `error` stopped a connect; never raises (#30)."""
        logger.info("connect stopped (%s); disconnecting", type(error).__name__)
        try:
            self.disconnect()
        except GPNotConnected:
            pass
        except (GPError, OSError) as cleanup_error:
            logger.warning(
                "disconnect after a failed connect failed: %s",
                getattr(cleanup_error, "code", type(cleanup_error).__name__),
            )

    def _remembered_portal(self) -> str | None:
        """Return the portal whose credentials GlobalProtect may have saved (the last-used one)."""
        for known in self.known_portals():
            if known.is_last_used:
                return known.address
        return None

    def remove_user(self, *, on_challenge: ChallengeHandler | None = None) -> CommandResult:
        """Clear the saved credentials and disconnect: ``globalprotect remove-user``.

        The client asks ``Do you want to continue(y/n)?``; calling this is the yes. Other
        questions go to `on_challenge`.

        Raises:
            GPCommandUnavailable: this client does not accept ``remove-user`` (UI build).
            GPCommandFailed: the client did not report success.
            GPChallengeRequired, GPChallengeCancelled: see `_interact`.

        """
        if not self.supports("remove-user"):
            raise GPCommandUnavailable("remove-user", self.commands())
        result = self._interact(
            ["remove-user"],
            auth=None,
            on_challenge=on_challenge,
            patterns=REMOVE_USER_PROMPTS,
            timeout=self.timeout,
            auto_confirm=True,
        )
        if GP_REMOVE_USER_OK not in result.stdout:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("saved credentials removed")
        return result

    def disconnect(
        self,
        *,
        reason: str | None = None,
        passcode: str | None = None,
        ticket: str | None = None,
        on_challenge: ChallengeHandler | None = None,
    ) -> CommandResult:
        """Disconnect the tunnel and disable the app: ``globalprotect disconnect``.

        An administrator may require a reason, a passcode or a ticket number to disable the app.
        `reason` and `ticket` go on the command line (``--reason``, ``--ticket``). `passcode` is a
        secret, so it never does: it answers the client's passcode prompt instead (#13). Other
        questions go to `on_challenge`.

        Args:
            reason: why the app is disabled.
            passcode: the administrator's disable passcode.
            ticket: a ticket number.
            on_challenge: answers questions that `passcode` does not.

        Raises:
            TypeError: an argument is not a string.
            ValueError: an argument is blank, not on one line, or `reason`/`ticket` starts
                with ``-``.
            GPCommandUnavailable: this client cannot disconnect (UI build).
            GPNotConnected: nothing to disconnect (``Configuration was not downloaded, …``, #17).
            GPAuthError: the passcode was asked again (rejected).
            GPChallengeRequired, GPChallengeCancelled: see `_interact`.
            GPCommandFailed: the client reported an error, or ended without a ``Disconnected``
                status line (#22).

        """
        args = ["disconnect"]
        for option, value in (("--reason", reason), ("--ticket", ticket)):
            if value is None:
                continue
            if not isinstance(value, str):
                raise TypeError(_("{name} must be a string").format(name=option.lstrip("-")))
            if not Checker.is_option_value(value):
                raise ValueError(
                    _("Not a valid value for {option}: {value!r}").format(
                        option=option, value=value
                    )
                )
            args += [option, value]
        answer = None if passcode is None else PasscodeAnswer(passcode)
        if not self.supports("disconnect"):
            raise GPCommandUnavailable("disconnect", self.commands())
        result = self._interact(
            args,
            auth=answer,
            on_challenge=on_challenge,
            patterns=DISCONNECT_PROMPTS,
            timeout=self.timeout,
        )
        status = find_status(result.stdout)
        if status is None or status.state is not ConnectionState.DISCONNECTED:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("disconnected")
        return result

    # ------------------------------------------------------------ more information (#27)

    def _show(self, option: str, *args: str) -> str:
        """Return the output of ``show <option>``, after checking the client accepts it."""
        if not self.supports("show", [option]):
            raise GPCommandUnavailable(f"show {option}", self.commands())
        return self._run("show", option, *args).stdout

    def details(self) -> ConnectionDetails:
        """Return the connection's details (``show --details``): gateway, addresses, uptime.

        While disconnected the client prints every label with an empty value, so every field is
        None. While connected the values are filled, but ``Gateway Location`` may stay empty
        (recorded, #34). With an assigned address, `dns_servers` and `dns_suffixes` are what the
        tunnel device has, read from NetworkManager (#60); reading them never raises.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --details`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: none of the known labels was printed.

        """
        details = parse_details(self._show("--details"))
        if details.assigned_ip is None:  # not connected: no tunnel device to ask about
            return details
        dns = self.network.dns_in_use()
        return replace(details, dns_servers=dns.servers, dns_suffixes=dns.suffixes)

    def statistics(self) -> Statistics:
        """Return the tunnel's traffic counters (``show --statistics``); None while empty.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --statistics`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: none of the known labels was printed.

        """
        return parse_statistics(self._show("--statistics"))

    def host_state(self, category: str | None = None) -> HostState | None:
        """Return the host information sent for HIP checks (``show --host-state``), or None.

        `category` is one of ``hip-interval``, ``generate-time``, ``host-info``, ``antivirus``
        (man page); the 6.2.8 client prints the whole report for each (#27). None means the client
        has collected nothing yet (``Host State info is not available.``).

        Raises:
            ValueError: `category` is not one of those.
            GPCommandUnavailable: the client does not accept ``show --host-state`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: the report could not be read.

        """
        if category is not None and category not in GP_HOST_STATE_CATEGORIES:
            raise ValueError(
                _("Not a host-state category: {value!r} (expected one of {choices})").format(
                    value=category, choices=", ".join(GP_HOST_STATE_CATEGORIES)
                )
            )
        extra = () if category is None else (category,)
        return parse_host_state(self._show("--host-state", *extra))

    def notifications(self) -> tuple[str, ...]:
        """Return the client's notifications (``show --notification``); ``()`` if it has none.

        Only the empty answer is recorded, while connected too (#34): other output is returned
        line by line.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --notification`` (UI build).
            GPCommandFailed: the command failed.

        """
        return parse_notifications(self._show("--notification"))

    def welcome_page(self) -> str | None:
        """Return the portal's welcome page text (``show --welcome-page``), or None if none.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --welcome-page`` (UI build).
            GPCommandFailed: the command failed.

        """
        return parse_welcome_page(self._show("--welcome-page"))

    def manual_gateways(self) -> tuple[ManualGateway, ...]:
        """Return the gateways the portal lets the user pick by hand (``show --manual-gateway``).

        The list comes from the portal's configuration, so it is filled after a first connect.

        Raises:
            GPCommandUnavailable: the client does not accept ``show --manual-gateway`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: the table has no header.

        """
        return parse_manual_gateways(self._show("--manual-gateway"))

    def directories(self) -> Directories:
        """Return where GlobalProtect keeps its files (``show --gp-dir``).

        Raises:
            GPCommandUnavailable: the client does not accept ``show --gp-dir`` (UI build).
            GPCommandFailed: the command failed.
            GPParseError: a directory is missing from the output.

        """
        return parse_directories(self._show("--gp-dir"))

    # ------------------------------------------------------------ more actions (#27)

    def collect_log(self) -> Path:
        """Pack the client's logs into a support archive (``collect-log``) and return its path.

        The client writes ``~/.GlobalProtect/GlobalProtectLogs.tgz``, replacing an older one; it
        takes a few seconds. The archive holds logs and machine details: share it with care.

        Raises:
            GPCommandFailed: the command failed or did not say where it saved the archive.
            GPTimeout: it did not finish in time.

        """
        with self._session(("collect-log",)):
            result = self.runner.run(("collect-log",), timeout=COLLECT_LOG_TIMEOUT)
        result = self._check(result)
        path = find_support_file(result.stdout)
        if path is None:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("support archive saved: %s", path)
        return path

    def resubmit_hip(self) -> CommandResult:
        """Send the host information (HIP report) to the gateway again (``resubmit-hip``).

        Use it after fixing what a HIP-based policy complained about.

        Raises:
            GPCommandUnavailable: the client does not accept ``resubmit-hip`` (UI build).
            GPCommandFailed: the client did not report success.

        """
        if not self.supports("resubmit-hip"):
            raise GPCommandUnavailable("resubmit-hip", self.commands())
        result = self._run("resubmit-hip")
        if GP_RESUBMIT_HIP_OK not in result.stdout:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("HIP report resubmitted")
        return result

    def set_log(self, level: str) -> CommandResult:
        """Set the client's own log level (``set-log --level debug|dump``).

        This is GlobalProtect's logging, not ours (``journalctl``). The man page offers only
        ``debug`` and ``dump`` (trace), so there is no way back to a quieter level. It answers
        ``Set is successful.`` (recorded with ``debug``, #35); any other answer is a failure.

        Raises:
            ValueError: `level` is not ``debug`` or ``dump``.
            GPCommandUnavailable: the client does not accept ``set-log`` (UI build).
            GPUsageError: the client rejected the level.
            GPCommandFailed: the command failed or did not report success.

        """
        if level not in GP_LOG_LEVELS:
            raise ValueError(
                _("Not a GlobalProtect log level: {value!r} (expected one of {choices})").format(
                    value=level, choices=", ".join(GP_LOG_LEVELS)
                )
            )
        if not self.supports("set-log", ["--level"]):
            raise GPCommandUnavailable("set-log", self.commands())
        result = self._run("set-log", "--level", level)
        if GP_SET_LOG_OK not in result.stdout:
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("GlobalProtect log level set to %s", level)
        return result

    def set_preferred_gateway(self, name: str) -> CommandResult:
        """Make `name` the preferred gateway (``set-preferred-gateway --name``).

        `name` is a gateway's name from `manual_gateways`. The client answers
        ``Invalid response from PanGPA.`` when it cannot: while disconnected (#27), and also
        while connected to a portal with one manual gateway (#35). That and ``Cannot find gateway
        name info…`` raise `GPCommandFailed`. A success has never been seen, so any other answer
        counts as one. The man page allows leaving ``--name`` out; what the client does then while
        connected is unknown, so this method always names the gateway.

        Raises:
            TypeError: `name` is not a string.
            ValueError: `name` is blank, not on one line, or starts with ``-``.
            GPCommandUnavailable: the client does not accept ``set-preferred-gateway`` (UI build).
            GPCommandFailed: the client refused or failed.

        """
        if not isinstance(name, str):
            raise TypeError(_("{name} must be a string").format(name="name"))
        if not Checker.is_option_value(name):
            raise ValueError(
                _("Not a valid value for {option}: {value!r}").format(option="--name", value=name)
            )
        if not self.supports("set-preferred-gateway", ["--name"]):
            raise GPCommandUnavailable("set-preferred-gateway", self.commands())
        result = self._run("set-preferred-gateway", "--name", name)
        text = clean_output(result.stdout).strip()
        if text.startswith(GP_PREFERRED_GATEWAY_FAILURES):
            raise GPCommandFailed(
                result.command, result.returncode, result.stdout, text.splitlines()[0]
            )
        logger.info("preferred gateway set to %s", name)
        return result

    def launch_ui(self, *, recover: bool = False) -> CommandResult:
        """Show the official GlobalProtect UI (``launch-ui [--recover]``); UI build only.

        The CLI-only build, which this library is for, rejects it (``Cannot parse command
        line.``, #27). `recover` restarts the UI first.

        Raises:
            TypeError: `recover` is not a bool.
            GPCommandUnavailable: this client has no UI (CLI-only build).
            GPCommandFailed: the command failed.

        """
        if not isinstance(recover, bool):
            raise TypeError(_("{name} must be True or False").format(name="recover"))
        return self._run("launch-ui", *(["--recover"] if recover else []))

    def rediscover_network(
        self,
        *,
        auth: Authentication | None = None,
        on_challenge: ChallengeHandler | None = None,
    ) -> CommandResult:
        """Drop the tunnel and connect again to the best gateway (``rediscover-network``).

        Only while connected: when not, the 6.2.8 client starts discovering, never ends, and
        leaves the agent at ``Discovering network...`` (#27), so this checks `status` first and
        refuses. It runs like `connect`: questions go to `auth` and `on_challenge`, and if it
        stops half-way, ``disconnect`` is run. Recorded while connected (#34): it prints
        ``Disconnecting...``, then connects like `connect` and asks only for the OTP. The new
        tunnel device gets the gateway's DNS servers and suffixes, as after `connect` (#60).

        Raises:
            GPNotConnected: not connected, so nothing was run.
            GPCommandUnavailable: the client does not accept ``rediscover-network`` (UI build).
            GPChallengeRequired, GPChallengeCancelled, GPAuthError: see `_interact`.
            GPCommandFailed: the client reported an error, or ended without ``Connected``.
            GPTimeout: no result within ``connect_timeout`` seconds.

        """
        if not self.supports("rediscover-network"):
            raise GPCommandUnavailable("rediscover-network", self.commands())
        status = self.status()
        if status.state is not ConnectionState.CONNECTED:
            raise GPNotConnected("rediscover-network", 0, "", status.text or status.state.value)
        auth = self.auth if auth is None else auth
        if auth is not None:
            auth.prepare(self)
        logger.info("rediscovering the network")
        try:
            result = self._interact(
                ["rediscover-network"],
                auth=auth,
                on_challenge=on_challenge,
                patterns=CONNECT_PROMPTS,
                timeout=self.connect_timeout,
            )
        except (GPAuthError, GPTimeout, KeyboardInterrupt) as error:
            logger.warning(
                "rediscover-network failed: %s", getattr(error, "code", type(error).__name__)
            )
            self._end_failed_connect(error)
            raise
        if not reports_connected(result.stdout):
            raise GPCommandFailed(result.command, result.returncode, result.stdout)
        logger.info("reconnected after rediscovering in %.1fs", result.duration)
        self.network.apply_gateway_dns()
        return result
