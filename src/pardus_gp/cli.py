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
from typing import NoReturn, TextIO

from pardus_gp import __version__
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPBusy,
    GPChallengeRequired,
    GPError,
    GPOtherUser,
    GPPortalChanged,
)
from pardus_gp.frontend import (
    Terminal,
    TerminalAuth,
    challenge_handler,
    collect_log,
    connect_flow,
    import_certificate,
    last_portal,
    prefer_gateway,
    rediscover,
    remove_saved_credentials,
    resubmit_hip,
    set_client_log,
    set_ssl_only,
)
from pardus_gp.i18n import _, set_language
from pardus_gp.journal import log_to_journal
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import HostState
from pardus_gp.output import (
    AboutReport,
    ActionDone,
    ErrorReport,
    GatewayList,
    LastError,
    Notifications,
    Result,
    SettingsReport,
    SettingValue,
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
    CLI_GUI_UNAVAILABLE_CODE,
    CLI_INTERRUPTED_CODE,
    CLI_OS_ERROR_CODE,
    CLI_PROG,
    CLI_TUI_UNAVAILABLE_CODE,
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
    THEMES,
    TTY_PATH,
)

logger = logging.getLogger(f"{LOGGER_NAME}.cli")


class UsageError(Exception):
    """The command line is wrong (exit code 2)."""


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
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--gui", action="store_true")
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
    parser.add_argument(
        "--tui", action="store_true", help=_("open the full-screen terminal app (needs Textual)")
    )
    parser.add_argument(
        "--gui", action="store_true", help=_("open the desktop app (needs GTK 4 and libadwaita)")
    )
    parser.add_argument(
        "--theme", choices=THEMES, help=_("theme of the app for this run (with --tui or --gui)")
    )
    commands = parser.add_subparsers(dest="command", metavar=_("COMMAND"))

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
    commands.add_parser(
        "about",
        help=_("show versions (also GlobalProtect's), copyright and license"),
    )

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

    commands.add_parser(
        "details", help=_("show the connection's gateway, addresses, DNS settings and uptime")
    )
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


def _connect(
    args: argparse.Namespace,
    client: GlobalProtect,
    terminal: Terminal,
    stdin: TextIO,
    keyring: PasswordKeyring,
) -> Result:
    """Run ``connect``: the password from ``--password-stdin``, the keyring or the terminal."""
    if args.password_stdin and not args.username:
        raise UsageError(_("--password-stdin needs --username"))
    portal: str | None = args.portal
    if portal is None and args.gateway is None:
        portal = last_portal(client)
        if portal is None:
            raise UsageError(_("no portal given and none remembered; name a portal"))
    return connect_flow(
        client,
        keyring,
        terminal,
        portal=portal,
        gateway=args.gateway,
        username=args.username,
        password=_read_password(stdin) if args.password_stdin else None,
        forget_saved=args.forget_saved,
        remember=args.remember,
    )


def _forget(args: argparse.Namespace, client: GlobalProtect, keyring: PasswordKeyring) -> Result:
    """Run ``forget``: delete passwords saved in the keyring."""
    portal: str | None = args.portal or last_portal(client)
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
    return set_ssl_only(client, SSL_ONLY_CHOICES[args.value])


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
    return remove_saved_credentials(client, keyring, challenge_handler(terminal))


def _import_certificate(
    args: argparse.Namespace, client: GlobalProtect, terminal: Terminal
) -> Result:
    """Import a certificate; its passphrase, if asked, is asked on the terminal."""
    return import_certificate(client, args.file, challenge_handler(terminal))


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


def _prefer_gateway(args: argparse.Namespace, client: GlobalProtect) -> Result:
    """Run ``prefer-gateway``."""
    try:
        return prefer_gateway(client, args.name)
    except ValueError as error:
        raise UsageError(str(error)) from error


def _rediscover(client: GlobalProtect, terminal: Terminal) -> Result:
    """Run ``rediscover``; questions are asked on the terminal like for ``connect``."""
    return rediscover(client, TerminalAuth(terminal), challenge_handler(terminal))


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
        "about": lambda: _about(client),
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
        "resubmit-hip": lambda: resubmit_hip(client),
        "collect-log": lambda: collect_log(client),
        "client-log": lambda: set_client_log(client, args.level),
        "dirs": client.directories,
    }
    return commands[args.command]()


def _uses_color(stream: TextIO) -> bool:
    """Return True if `stream` is a terminal and ``NO_COLOR`` is not set."""
    return stream.isatty() and not os.environ.get(NO_COLOR_ENV)


def _about(client: GlobalProtect) -> AboutReport:
    """Return the About report; a client that cannot be asked only leaves its version out."""
    try:
        return AboutReport(__version__, client.version())
    except GPError as error:
        return AboutReport(__version__, None, str(error))


def _hint(error: GPError) -> str | None:
    """Return a command-line hint for `error`, if there is one."""
    if isinstance(error, GPPortalChanged):
        return _("Run the connect again with --forget-saved to clear them.")
    if isinstance(error, GPChallengeRequired):
        return _("Run pardus-gp in a terminal to answer it.")
    if isinstance(error, GPBusy):
        return _(
            "GlobalProtect runs one command at a time, e.g. a connect that waits for a password "
            "or code in another window."
        )
    if isinstance(error, GPOtherUser):
        return _(
            "GlobalProtect runs only in a user's own login session: a user switched to with su "
            "or sudo cannot use it."
        )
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
    # The apps (TUI, GUI) own the screen, so they never log to stderr.
    with log_to_journal(
        early.log_level or settings.log_level,
        fallback=None if early.log_level is None or early.tui or early.gui else sys.stderr,
    ):
        return _run(
            argv,
            machine_readable=machine_readable,
            client=client,
            terminal=terminal,
            keyring=keyring,
        )


def _restart_process() -> None:
    """Start this command again in place of this process (a new language needs a new start)."""
    logger.info("restarting")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, sys.orig_argv)  # noqa: S606 - the same command, no shell wanted


def _run_tui(
    client: GlobalProtect | None,
    keyring: PasswordKeyring | None,
    report: Callable[[str, str, int], int],
    *,
    theme: str | None = None,
    language: str | None = None,
) -> int:
    """Run the terminal app; a missing Textual is reported like an error.

    When the person asks for a restart (Settings, a new language), the command starts again.
    """
    try:
        from pardus_gp.tui import app as _app  # noqa: F401 - fails without Textual
        from pardus_gp.tui import run_tui
    except ImportError as error:
        logger.warning("tui unavailable: %s", error)
        return report(
            CLI_TUI_UNAVAILABLE_CODE,
            _(
                "The terminal app needs Textual: install python3-textual "
                '(or pip install "pardus-gp[tui]").'
            ),
            EXIT_ERROR,
        )
    logger.info("tui started")
    if run_tui(client=client, keyring=keyring, theme=theme, language=language):
        _restart_process()
    return EXIT_OK


def _run_gui(
    client: GlobalProtect | None,
    keyring: PasswordKeyring | None,
    report: Callable[[str, str, int], int],
    *,
    theme: str | None = None,
    language: str | None = None,
) -> int:
    """Run the desktop app; a missing PyGObject, GTK 4 or libadwaita is reported like an error.

    When the person asks for a restart (Settings, a new language), the command starts again.
    """
    try:
        from pardus_gp.gui import run_gui
        from pardus_gp.gui.windows import app as _app  # noqa: F401 - fails without GTK
    except (ImportError, ValueError) as error:  # gi.require_version raises ValueError
        logger.warning("gui unavailable: %s", error)
        return report(
            CLI_GUI_UNAVAILABLE_CODE,
            _(
                "The desktop app needs GTK 4 and libadwaita: install python3-gi, "
                "gir1.2-gtk-4.0 and gir1.2-adw-1."
            ),
            EXIT_ERROR,
        )
    ended = run_gui(client=client, keyring=keyring, theme=theme, language=language)
    if ended.restart:
        _restart_process()
    return EXIT_OK if ended.status == 0 else EXIT_ERROR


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
        if args.tui and args.gui:
            raise UsageError(_("give --tui or --gui, not both"))
        if args.tui:
            if args.command is not None:
                raise UsageError(_("--tui takes no command"))
            return _run_tui(client, keyring, report, theme=args.theme, language=args.lang)
        if args.gui:
            if args.command is not None:
                raise UsageError(_("--gui takes no command"))
            return _run_gui(client, keyring, report, theme=args.theme, language=args.lang)
        if args.theme is not None:
            raise UsageError(_("--theme needs --tui or --gui"))
        if args.command is None:
            raise UsageError(_("give a command (see pardus-gp --help), --tui or --gui"))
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
