# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``pardus-gp`` command (todo.md §10a, #23).

Every command calls one `GlobalProtect` method and prints its result with `format_result`.
Questions (password, MFA codes, passcodes) are asked on the terminal (``/dev/tty``), never taken
from the command line. Exit codes: 0 ok, 1 GlobalProtect or OS error, 2 usage, 130 Ctrl-C.
"""

import argparse
import getpass
import io
import logging
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn, Protocol, TextIO

from pardus_gp import __version__
from pardus_gp.auth import Authentication
from pardus_gp.challenge import Challenge, ChallengeHandler, ChallengeKind, Prompt, PromptKind
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPAuthError,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPError,
    GPKeyringUnavailable,
    GPPortalChanged,
)
from pardus_gp.i18n import _, set_language
from pardus_gp.journal import log_to_journal
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import HostState
from pardus_gp.output import (
    ActionDone,
    ErrorReport,
    GatewayList,
    LastError,
    Notifications,
    Result,
    SettingsReport,
    SettingValue,
    VersionReport,
    WelcomePage,
    format_result,
)
from pardus_gp.settings import (
    SETTINGS_SPECS,
    load_settings,
    resolve_language,
    save_settings,
    setting_names,
    settings_path,
)
from pardus_gp.utils import (
    CLI_INTERRUPTED_CODE,
    CLI_OS_ERROR_CODE,
    CLI_PROG,
    CLI_USAGE_CODE,
    CONFIRM_YES,
    EXIT_ERROR,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_USAGE,
    GP_HOST_STATE_CATEGORIES,
    GP_LOG_LEVELS,
    LOG_LEVELS,
    LOGGER_NAME,
    NO_COLOR_ENV,
    SSL_ONLY_CHOICES,
    SUPPORTED_LANGUAGES,
    TTY_PATH,
)

logger = logging.getLogger(f"{LOGGER_NAME}.cli")


class UsageError(Exception):
    """The command line is wrong (exit code 2)."""


class Terminal(Protocol):
    """Where questions are asked. `TtyTerminal` in real use; tests pass their own."""

    def available(self) -> bool:
        """Return True if questions can be asked."""
        ...

    def ask(self, prompt: str, *, secret: bool) -> str | None:
        """Ask `prompt` and return the answer (typed hidden if `secret`), or None if cancelled."""
        ...

    def say(self, text: str) -> None:
        """Show `text` (e.g. the message before a question)."""
        ...


class TtyTerminal:
    """Asks on the controlling terminal, so it works when stdin is a pipe (``--password-stdin``).

    A terminal cannot seek, so it is read and written through its file descriptor, unbuffered.
    """

    def __init__(self, path: Path = TTY_PATH) -> None:
        """Use the terminal at `path`."""
        self.path = path

    def _open(self) -> io.FileIO:
        """Open the terminal for reading and writing, without making it the controlling one."""
        return io.FileIO(os.open(self.path, os.O_RDWR | os.O_NOCTTY), "r+")

    def available(self) -> bool:
        """Return True if the terminal can be opened."""
        try:
            with self._open():
                return True
        except OSError:
            return False

    def ask(self, prompt: str, *, secret: bool) -> str | None:
        """Ask `prompt`; Ctrl-C or end of input cancels (None)."""
        try:
            if secret:
                return getpass.getpass(prompt)
            with self._open() as tty:
                tty.write(prompt.encode())
                line = tty.readline()
        except (EOFError, KeyboardInterrupt):
            return None
        return line.decode(errors="replace").rstrip("\r\n") if line else None

    def say(self, text: str) -> None:
        """Write `text` and a line break to the terminal."""
        with self._open() as tty:
            tty.write(f"{text}\n".encode())


def _prompt_text(prompt: str) -> str:
    """Return `prompt` followed by one space, as shown before the answer."""
    return prompt.rstrip() + " "


class TerminalAuth(Authentication):
    """Answers the username and password prompts: from the command line, stdin or the terminal.

    A typed answer is kept, so a gateway that asks again after the portal (#19) gets the same one.
    Without a given password, `saved` (username -> password or None) is tried before asking: the
    password saved in the keyring (#26).
    """

    def __init__(
        self,
        terminal: Terminal,
        username: str | None = None,
        password: str | None = None,
        saved: Callable[[str], str | None] | None = None,
    ) -> None:
        """Use `username` and `password` if given; else `saved`, else ask on `terminal`."""
        self.terminal = terminal
        self.username = username
        self._password = password
        self._saved = saved
        self.from_keyring = False  # the password came from `saved`
        self.typed = False  # the password was typed at the terminal

    @property
    def password(self) -> str | None:
        """Return the password used so far, if any."""
        return self._password

    def respond(self, prompt: Prompt) -> str | None:
        """Answer a username or password prompt; other prompts are not ours (None)."""
        if prompt.kind is PromptKind.USERNAME:
            if self.username is None:
                self.username = self._ask(prompt, secret=False)
            return self.username
        if prompt.kind is PromptKind.PASSWORD:
            if self._password is None and self._saved is not None and self.username:
                self._password = self._saved(self.username)
                self.from_keyring = self._password is not None
            if self._password is None:
                self._password = self._ask(prompt, secret=True)
                self.typed = True
            return self._password
        return None

    def _ask(self, prompt: Prompt, *, secret: bool) -> str:
        """Ask `prompt` on the terminal.

        Raises:
            GPChallengeRequired: there is no terminal.
            GPChallengeCancelled: the person cancelled.

        """
        if not self.terminal.available():
            raise GPChallengeRequired(prompt.text)
        if prompt.message.strip():
            self.terminal.say(prompt.message.strip())
        answer = self.terminal.ask(_prompt_text(prompt.text), secret=secret)
        if answer is None:
            raise GPChallengeCancelled(prompt.text)
        return answer

    def __repr__(self) -> str:
        """Show the username only."""
        return f"TerminalAuth(username={self.username!r})"


def challenge_handler(terminal: Terminal) -> ChallengeHandler | None:
    """Return a handler that asks challenges on `terminal`, or None if there is no terminal.

    Yes/no questions are typed visibly; codes, passcodes and passphrases hidden.
    """
    if not terminal.available():
        return None

    def ask(challenge: Challenge) -> str | None:
        if challenge.message.strip():
            terminal.say(challenge.message.strip())
        secret = challenge.kind is not ChallengeKind.CONFIRM
        return terminal.ask(_prompt_text(challenge.prompt), secret=secret)

    return ask


class _Parser(argparse.ArgumentParser):
    """An argument parser that raises `UsageError` instead of exiting."""

    def error(self, message: str) -> NoReturn:
        """Raise `UsageError` with `message`."""
        raise UsageError(message)


def _pre_parse(argv: Sequence[str]) -> argparse.Namespace:
    """Read ``--lang``, ``-m`` and ``--log-level`` before the real parser is built.

    The language must be set before the parser exists (its help is translated), and logging must
    run before the command does.
    """
    parser = _Parser(add_help=False)
    parser.add_argument("--lang", choices=SUPPORTED_LANGUAGES)
    parser.add_argument("-m", "--machine-readable", action="store_true")
    parser.add_argument("--log-level", choices=LOG_LEVELS)
    known, _rest = parser.parse_known_args(argv)
    return known


def build_parser() -> argparse.ArgumentParser:
    """Return the parser of the ``pardus-gp`` command line, in the current language."""
    parser = _Parser(
        prog=CLI_PROG, description=_("Pardus GP Client: connect to GlobalProtect VPNs.")
    )
    parser.add_argument(
        "-m",
        "--machine-readable",
        action="store_true",
        help=_("print JSON instead of text"),
    )
    parser.add_argument(
        "--lang", choices=SUPPORTED_LANGUAGES, help=_("language of the output for this run")
    )
    parser.add_argument(
        "--log-level",
        choices=LOG_LEVELS,
        help=_("how much to log to the journal for this run (journalctl --user -t pardus-gp)"),
    )
    parser.add_argument("--version", action="version", version=f"{CLI_PROG} {__version__}")
    commands = parser.add_subparsers(dest="command", metavar=_("COMMAND"), required=True)

    commands.add_parser("status", help=_("show the connection state"))

    connect = commands.add_parser("connect", help=_("connect to a portal or gateway"))
    connect.add_argument(
        "portal",
        nargs="?",
        help=_("portal to connect to (default: the last-used portal)"),
    )
    connect.add_argument("-g", "--gateway", help=_("connect to this gateway"))
    connect.add_argument("-u", "--username", help=_("log in as this user"))
    connect.add_argument(
        "--password-stdin",
        action="store_true",
        help=_("read the password from the first line of stdin (needs --username)"),
    )
    connect.add_argument(
        "--forget-saved",
        action="store_true",
        help=_("clear the saved credentials first when the portal changes"),
    )
    connect.add_argument(
        "--remember",
        action="store_true",
        help=_("save the password in the system keyring after a successful login"),
    )

    disconnect = commands.add_parser("disconnect", help=_("disconnect and disable the VPN"))
    disconnect.add_argument("--reason", help=_("why the VPN is disabled"))
    disconnect.add_argument("--ticket", help=_("ticket number from the help desk"))

    commands.add_parser("portals", help=_("list the portals GlobalProtect remembers"))
    commands.add_parser("last-error", help=_("show the last error GlobalProtect remembers"))
    commands.add_parser("version", help=_("show the GlobalProtect and Pardus GP Client versions"))

    ssl_only = commands.add_parser("ssl-only", help=_("show or change the SSL-only setting"))
    ssl_only.add_argument(
        "value", nargs="?", choices=tuple(SSL_ONLY_CHOICES), help=_("turn SSL-only on or off")
    )

    remove_user = commands.add_parser(
        "remove-user", help=_("clear the saved credentials and disconnect")
    )
    remove_user.add_argument("-y", "--yes", action="store_true", help=_("do not ask first"))

    forget = commands.add_parser("forget", help=_("remove a password saved in the system keyring"))
    forget.add_argument("portal", nargs="?", help=_("its portal (default: the last-used portal)"))
    forget.add_argument(
        "-u", "--username", help=_("only this user's password (default: every user)")
    )

    certificate = commands.add_parser(
        "import-certificate", help=_("import a client certificate (.p12)")
    )
    certificate.add_argument("file", type=Path, help=_("the certificate file"))

    commands.add_parser("details", help=_("show the connection's gateway, addresses and uptime"))
    commands.add_parser("statistics", help=_("show the tunnel's traffic counters"))
    host_state = commands.add_parser(
        "host-state", help=_("show the host information sent for HIP checks")
    )
    host_state.add_argument(
        "category", nargs="?", choices=GP_HOST_STATE_CATEGORIES, help=_("only this category")
    )
    commands.add_parser("notifications", help=_("show GlobalProtect's notifications"))
    commands.add_parser("welcome-page", help=_("show the portal's welcome page"))
    commands.add_parser("gateways", help=_("list the gateways you can pick by hand"))
    prefer = commands.add_parser("prefer-gateway", help=_("set the preferred gateway"))
    prefer.add_argument("name", help=_("the gateway's name (see: pardus-gp gateways)"))
    commands.add_parser("rediscover", help=_("reconnect to the best gateway (while connected)"))
    commands.add_parser("resubmit-hip", help=_("send the host information (HIP) again"))
    commands.add_parser("collect-log", help=_("pack GlobalProtect's logs into a support archive"))
    client_log = commands.add_parser(
        "client-log", help=_("set GlobalProtect's own log level (debug or dump)")
    )
    client_log.add_argument("level", choices=GP_LOG_LEVELS, help=_("the log level"))
    commands.add_parser("dirs", help=_("show where GlobalProtect keeps its files"))

    config = commands.add_parser("config", help=_("show or change Pardus GP Client's settings"))
    config_commands = config.add_subparsers(
        dest="config_command", metavar=_("ACTION"), required=True
    )
    config_commands.add_parser("list", help=_("show all settings and the settings file"))
    config_get = config_commands.add_parser("get", help=_("show one setting"))
    config_get.add_argument("name", choices=setting_names(), help=_("the setting"))
    config_set = config_commands.add_parser(
        "set",
        help=_("change one setting"),
        description="\n".join(
            f"{spec.name}: {' | '.join(spec.choices)}" for spec in SETTINGS_SPECS
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    config_set.add_argument("name", choices=setting_names(), help=_("the setting"))
    config_set.add_argument("value", help=_("its new value"))
    return parser


def _read_password(stdin: TextIO) -> str:
    """Return the first line of `stdin` without its line break.

    Raises:
        UsageError: stdin is empty.

    """
    password = stdin.readline().rstrip("\r\n")
    if not password:
        raise UsageError(_("--password-stdin: no password on stdin"))
    return password


def _last_portal(client: GlobalProtect) -> str | None:
    """Return the portal GlobalProtect used last, or None."""
    return next((known.address for known in client.known_portals() if known.is_last_used), None)


def _saved_password(keyring: PasswordKeyring, host: str) -> Callable[[str], str | None]:
    """Return a lookup of passwords saved for `host`; a keyring that cannot be used gives None."""

    def lookup(username: str) -> str | None:
        try:
            return keyring.lookup(host, username)
        except (GPKeyringUnavailable, ValueError) as error:
            logger.debug("no saved password: %s", getattr(error, "code", "invalid"))
            return None

    return lookup


def _confirm(terminal: Terminal, question: str) -> bool:
    """Ask a yes/no `question` on the terminal (it must be available); no answer is no."""
    return (terminal.ask(question, secret=False) or "").strip().casefold() == CONFIRM_YES


def _connect(
    args: argparse.Namespace,
    client: GlobalProtect,
    terminal: Terminal,
    stdin: TextIO,
    keyring: PasswordKeyring,
) -> Result:
    """Run ``connect``.

    The password comes from ``--password-stdin``, else the keyring, else the terminal. If a saved
    password is rejected, it is asked once more and the connect tried again (#26).
    """
    if args.password_stdin and not args.username:
        raise UsageError(_("--password-stdin needs --username"))
    portal: str | None = args.portal
    if portal is None and args.gateway is None:
        portal = _last_portal(client)
        if portal is None:
            raise UsageError(_("no portal given and none remembered; name a portal"))
    target: str = portal if portal is not None else args.gateway
    password = _read_password(stdin) if args.password_stdin else None
    auth = TerminalAuth(terminal, args.username, password, _saved_password(keyring, target))
    on_challenge = challenge_handler(terminal)
    try:
        client.connect(
            portal,
            gateway=args.gateway,
            auth=auth,
            on_challenge=on_challenge,
            forget_saved=args.forget_saved,
        )
    except GPAuthError as error:
        if type(error) is not GPAuthError or not auth.from_keyring:
            raise
        logger.info("saved password rejected; asking again")
        if terminal.available():
            terminal.say(_("The saved password was rejected; type it again."))
        auth = TerminalAuth(terminal, auth.username)
        client.connect(portal, gateway=args.gateway, auth=auth, on_challenge=on_challenge)
        if not args.remember and auth.typed:
            args.remember = _confirm(terminal, _("Save the new password in the keyring? [y/N] "))
    message = _("Connected to {host}").format(host=target)
    remembered = False
    if args.remember:
        note, remembered = _remember(keyring, target, auth)
        message = f"{message}\n{note}"
    return ActionDone("connect", message, target, {"remembered": remembered})


def _remember(keyring: PasswordKeyring, host: str, auth: TerminalAuth) -> tuple[str, bool]:
    """Save the password `auth` used for `host`.

    Returns a note for the person and whether the password is saved now.
    """
    if auth.password is None or not auth.username or auth.from_keyring:
        if auth.from_keyring:
            return _("The password was already saved."), True
        return _("No password was asked, so none was saved."), False
    try:
        keyring.save(host, auth.username, auth.password)
    except GPKeyringUnavailable as error:
        logger.warning("password not saved: %s", error.code)
        return _("The password was not saved: {reason}").format(reason=error.reason), False
    logger.info("password saved for %s", host)
    return _("Password saved in the system keyring."), True


def _forget(args: argparse.Namespace, client: GlobalProtect, keyring: PasswordKeyring) -> Result:
    """Run ``forget``: delete passwords saved in the keyring."""
    portal: str | None = args.portal or _last_portal(client)
    if portal is None:
        raise UsageError(_("no portal given and none remembered; name a portal"))
    if keyring.forget(portal, args.username):
        return ActionDone("forget", _("Saved password removed."), portal, {"removed": True})
    return ActionDone("forget", _("No saved password found."), portal, {"removed": False})


def _disconnect(args: argparse.Namespace, client: GlobalProtect, terminal: Terminal) -> Result:
    """Run ``disconnect``; a passcode, if asked, is asked on the terminal."""
    client.disconnect(
        reason=args.reason, ticket=args.ticket, on_challenge=challenge_handler(terminal)
    )
    return ActionDone("disconnect", _("Disconnected"))


def _ssl_only(args: argparse.Namespace, client: GlobalProtect) -> Result:
    """Show the SSL-only setting, or change it."""
    if args.value is None:
        return client.ssl_only()
    enabled = SSL_ONLY_CHOICES[args.value]
    client.set_config(ssl_only=enabled)
    message = _("SSL only turned on") if enabled else _("SSL only turned off")
    return ActionDone("ssl_only", message, args.value)


def _remove_user(
    args: argparse.Namespace, client: GlobalProtect, terminal: Terminal, keyring: PasswordKeyring
) -> Result:
    """Clear the saved credentials (also ours in the keyring), after asking unless ``--yes``."""
    if not args.yes:
        if not terminal.available():
            raise UsageError(_("cannot ask for confirmation without a terminal; use --yes"))
        answer = terminal.ask(_("Clear the saved credentials and disconnect? [y/N] "), secret=False)
        if (answer or "").strip().casefold() != CONFIRM_YES:
            return ActionDone("remove_user_cancelled", _("Nothing changed."))
    portal = _last_portal(client)
    client.remove_user(on_challenge=challenge_handler(terminal))
    if portal is not None:  # our own saved passwords for that portal go too (todo.md §8)
        try:
            keyring.forget(portal)
        except (GPKeyringUnavailable, ValueError) as error:
            logger.debug("keyring not cleared: %s", getattr(error, "code", "invalid"))
    return ActionDone("remove_user", _("Saved credentials cleared."))


def _import_certificate(
    args: argparse.Namespace, client: GlobalProtect, terminal: Terminal
) -> Result:
    """Import a certificate; its passphrase, if asked, is asked on the terminal."""
    client.import_certificate(args.file, on_challenge=challenge_handler(terminal))
    return ActionDone("import_certificate", _("Certificate imported."), str(args.file))


def _config(args: argparse.Namespace) -> Result:
    """Run ``config list|get|set`` on the settings file."""
    path = settings_path()
    settings = load_settings(path)
    if args.config_command == "list":
        return SettingsReport(path, settings.as_dict())
    if args.config_command == "get":
        return SettingValue(args.name, settings.get(args.name))
    changed = settings.with_value(args.name, args.value)
    save_settings(changed, path)
    value = changed.get(args.name)
    return ActionDone(
        "config_set",
        _("{name} set to {value}; it applies from the next run.").format(
            name=args.name, value=value
        ),
        args.name,
    )


def _done(action: Callable[[], object], name: str, message: str) -> ActionDone:
    """Run `action` and report it as done."""
    action()
    return ActionDone(name, message)


def _prefer_gateway(args: argparse.Namespace, client: GlobalProtect) -> Result:
    """Run ``prefer-gateway``."""
    try:
        client.set_preferred_gateway(args.name)
    except ValueError as error:
        raise UsageError(str(error)) from error
    return ActionDone(
        "prefer_gateway",
        _("Preferred gateway: {name}").format(name=args.name),
        args.name,
    )


def _rediscover(client: GlobalProtect, terminal: Terminal) -> Result:
    """Run ``rediscover``; questions are asked on the terminal like for ``connect``."""
    client.rediscover_network(auth=TerminalAuth(terminal), on_challenge=challenge_handler(terminal))
    return ActionDone("rediscover", _("Connected again after rediscovering the network."))


def _collect_log(client: GlobalProtect) -> Result:
    """Run ``collect-log``."""
    path = client.collect_log()
    return ActionDone(
        "collect_log",
        _(
            "Support archive saved: {path}\nIt contains logs and details of this computer; share "
            "it only with your help desk."
        ).format(path=path),
        str(path),
    )


def _client_log(args: argparse.Namespace, client: GlobalProtect) -> Result:
    """Run ``client-log``."""
    client.set_log(args.level)
    return ActionDone(
        "client_log",
        _("GlobalProtect's log level is now {level}.").format(level=args.level),
        args.level,
    )


def run_command(
    args: argparse.Namespace,
    client: GlobalProtect,
    terminal: Terminal,
    stdin: TextIO,
    keyring: PasswordKeyring | None = None,
) -> Result:
    """Run the command in `args` and return what to print."""
    keyring = PasswordKeyring() if keyring is None else keyring
    commands: dict[str, Callable[[], Result]] = {
        "status": client.status,
        "connect": lambda: _connect(args, client, terminal, stdin, keyring),
        "disconnect": lambda: _disconnect(args, client, terminal),
        "portals": client.known_portals,
        "last-error": lambda: LastError(client.last_error()),
        "version": lambda: VersionReport(client.version(), __version__),
        "ssl-only": lambda: _ssl_only(args, client),
        "remove-user": lambda: _remove_user(args, client, terminal, keyring),
        "forget": lambda: _forget(args, client, keyring),
        "import-certificate": lambda: _import_certificate(args, client, terminal),
        "config": lambda: _config(args),
        "details": client.details,
        "statistics": client.statistics,
        "host-state": lambda: client.host_state(args.category) or HostState(()),
        "notifications": lambda: Notifications(client.notifications()),
        "welcome-page": lambda: WelcomePage(client.welcome_page()),
        "gateways": lambda: GatewayList(client.manual_gateways()),
        "prefer-gateway": lambda: _prefer_gateway(args, client),
        "rediscover": lambda: _rediscover(client, terminal),
        "resubmit-hip": lambda: _done(client.resubmit_hip, "resubmit_hip", _("HIP report sent.")),
        "collect-log": lambda: _collect_log(client),
        "client-log": lambda: _client_log(args, client),
        "dirs": client.directories,
    }
    return commands[args.command]()


def _uses_color(stream: TextIO) -> bool:
    """Return True if `stream` is a terminal and ``NO_COLOR`` is not set."""
    return stream.isatty() and not os.environ.get(NO_COLOR_ENV)


def _hint(error: GPError) -> str | None:
    """Return a command-line hint for `error`, if there is one."""
    if isinstance(error, GPPortalChanged):
        return _("Run the connect again with --forget-saved to clear them.")
    if isinstance(error, GPChallengeRequired):
        return _("Run pardus-gp in a terminal to answer it.")
    return None


def _report(
    code: str, message: str, exit_code: int, *, machine_readable: bool, hint: str | None = None
) -> int:
    """Print a failure: JSON on stdout with `machine_readable`, else text on stderr.

    Returns `exit_code`.
    """
    if machine_readable:
        print(format_result(ErrorReport(code, message), machine_readable=True), file=sys.stdout)
    else:
        text = _("{prog}: error: {message}").format(prog=CLI_PROG, message=message)
        print(text if hint is None else f"{text}\n{hint}", file=sys.stderr)
    return exit_code


def main(
    argv: Sequence[str] | None = None,
    *,
    machine_readable: bool = False,
    client: GlobalProtect | None = None,
    terminal: Terminal | None = None,
    keyring: PasswordKeyring | None = None,
) -> int:
    """Run the ``pardus-gp`` command line and return its exit code.

    The language comes from ``--lang``, the settings file or the system; the log level from
    ``--log-level`` or the settings file. The log goes to the journal; without one, to stderr
    if ``--log-level`` is given, else nowhere.

    Args:
        argv: the arguments; by default ``sys.argv[1:]``.
        machine_readable: print JSON, as if ``-m`` was given.
        client: the `GlobalProtect` to use; by default a new one.
        terminal: where questions are asked; by default the controlling terminal.
        keyring: where passwords are saved; by default the system keyring.

    """
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        early = _pre_parse(argv)
    except UsageError as error:
        return _report(CLI_USAGE_CODE, str(error), EXIT_USAGE, machine_readable=machine_readable)
    machine_readable = machine_readable or early.machine_readable
    settings = load_settings()
    set_language(resolve_language(early.lang, settings))
    # Without a journal, stderr gets the log only when --log-level asks for it: errors are
    # printed anyway, and repeating them as log lines is noise.
    with log_to_journal(
        early.log_level or settings.log_level,
        fallback=None if early.log_level is None else sys.stderr,
    ):
        return _run(
            argv,
            machine_readable=machine_readable,
            client=client,
            terminal=terminal,
            keyring=keyring,
        )


def _run(
    argv: Sequence[str],
    *,
    machine_readable: bool,
    client: GlobalProtect | None,
    terminal: Terminal | None,
    keyring: PasswordKeyring | None,
) -> int:
    """Parse `argv`, run the command, print its result or failure; return the exit code."""

    def report(code: str, message: str, exit_code: int, hint: str | None = None) -> int:
        return _report(code, message, exit_code, machine_readable=machine_readable, hint=hint)

    command = "?"
    try:
        args = build_parser().parse_args(argv)
        command = args.command
        logger.debug("command: %s", command)
        result = run_command(
            args,
            GlobalProtect() if client is None else client,
            TtyTerminal() if terminal is None else terminal,
            sys.stdin,
            keyring,
        )
    except SystemExit as exit_:  # --help and --version
        return exit_.code if isinstance(exit_.code, int) else EXIT_OK
    except UsageError as error:
        return report(CLI_USAGE_CODE, str(error), EXIT_USAGE)
    except ValueError as error:  # values the library refused (e.g. not a host name)
        return report(CLI_USAGE_CODE, str(error), EXIT_USAGE)
    except GPError as error:
        logger.warning("%s failed: %s", command, error.code)
        return report(error.code, str(error), EXIT_ERROR, _hint(error))
    except OSError as error:
        logger.warning("%s failed: %s (errno %s)", command, type(error).__name__, error.errno)
        return report(CLI_OS_ERROR_CODE, str(error), EXIT_ERROR)
    except KeyboardInterrupt:
        logger.info("%s interrupted", command)
        return report(CLI_INTERRUPTED_CODE, _("Interrupted"), EXIT_INTERRUPTED)
    print(
        format_result(result, machine_readable=machine_readable, color=_uses_color(sys.stdout)),
        file=sys.stdout,
    )
    return EXIT_OK
