# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn ``globalprotect`` text output into typed results.

Parsers never run anything; they only read text. Real outputs are kept in ``tests/fixtures``.
"""

from pardus_gp.errors import GPParseError
from pardus_gp.models import CommandSpec, ConnectionState, SslOnlySetting, Status, Version
from pardus_gp.utils import (
    ANSI_ESCAPE_PATTERN,
    GP_COMMAND_LINE_PATTERN,
    GP_CONNECTED_PATTERN,
    GP_ERROR_LINE_PATTERN,
    GP_LOGIN_HOST_PATTERN,
    GP_NOT_CONNECTED_MARKERS,
    GP_SET_FAILED_PATTERN,
    GP_SSL_ONLY_LOCKED,
    GP_SSL_ONLY_PATTERN,
    GP_STATES,
    GP_STATUS_PATTERN,
    GP_UNAVAILABLE_MARKERS,
    GP_USAGE_ERROR_MARKERS,
    GP_VERSION_PATTERN,
)


def clean_output(text: str) -> str:
    r"""Return `text` as a terminal would show it: plain text, no escape codes or overwrites.

    Terminal escape sequences (colors, underline, ...) are removed first; the CLI prints them even
    when its output is not a terminal (#5). Then ``\r\n`` becomes ``\n``, and on each line, text
    after a ``\r`` overwrites the line from its start, as on a terminal; such lines lose their
    trailing blanks. The CLI clears its progress spinner this way (``\r`` + spaces + ``\r``) before
    most outputs (#4). Lines without escapes or ``\r`` are unchanged.
    """
    text = ANSI_ESCAPE_PATTERN.sub("", text)
    lines = text.replace("\r\n", "\n").split("\n")
    for index, line in enumerate(lines):
        if "\r" not in line:
            continue
        shown = ""
        for part in line.split("\r"):
            shown = part + shown[len(part) :]
        lines[index] = shown.rstrip()
    return "\n".join(lines)


def parse_version(output: str) -> Version:
    """Read the client version from ``show --version`` output.

    Raises:
        GPParseError: no version in `output`.

    """
    match = GP_VERSION_PATTERN.search(output)
    if match is None:
        raise GPParseError("show --version", output)
    return Version(
        major=int(match["major"]),
        minor=int(match["minor"]),
        patch=int(match["patch"]),
        build=int(match["build"] or 0),
        raw=match.group(0).split(":", 1)[1].strip(),
    )


def parse_ssl_only(output: str) -> SslOnlySetting:
    """Read the SSL-only setting from ``show --ssl-only``, e.g. ``no(Not allowed to change)``.

    Raises:
        GPParseError: `output` is not ``yes`` or ``no`` with an optional note in parentheses.

    """
    match = GP_SSL_ONLY_PATTERN.match(clean_output(output).strip())
    if match is None:
        raise GPParseError("show --ssl-only", output)
    note = (match["note"] or "").strip()
    return SslOnlySetting(
        enabled=match["value"].lower() == "yes",
        changeable=note.casefold() != GP_SSL_ONLY_LOCKED.casefold(),
    )


def find_status(output: str) -> Status | None:
    """Return the status from the last ``GlobalProtect status: …`` line in `output`, or None.

    The case of ``status`` does not matter: ``show --status`` prints ``GlobalProtect status:
    Disconnected``, a successful ``disconnect`` ``GlobalProtect Status: Disconnected`` (#18). A
    state this library does not know gives `ConnectionState.UNKNOWN`; `Status.text` keeps the words.
    """
    matches = GP_STATUS_PATTERN.findall(clean_output(output))
    if not matches:
        return None
    text = matches[-1]
    key = "".join(text.casefold().rstrip(".").split())
    return Status(state=GP_STATES.get(key, ConnectionState.UNKNOWN), text=text)


def parse_status(output: str) -> Status:
    """Read the connection status from ``show --status`` output.

    Raises:
        GPParseError: `output` has no ``GlobalProtect status:`` line.

    """
    status = find_status(output)
    if status is None:
        raise GPParseError("show --status", output)
    return status


def reports_connected(output: str) -> bool:
    """Return True if `output` says the connection is up.

    ``connect`` ends with a line ``Connected`` after ``Connecting...`` (#11); a status line saying
    connected counts too.
    """
    text = clean_output(output)
    if GP_CONNECTED_PATTERN.search(text):
        return True
    status = find_status(text)
    return status is not None and status.state is ConnectionState.CONNECTED


def is_unavailable(output: str) -> bool:
    """Return True if the client rejected the command.

    The UI build prints ``Cannot parse your input.`` and the accepted commands; the CLI-only build
    prints only ``Cannot parse command line.`` (#2).
    """
    return output.lstrip().startswith(GP_UNAVAILABLE_MARKERS)


def find_error(output: str) -> str | None:
    """Return the message of the first ``Error: …`` line in `output`, or None if there is none.

    The CLI-only build exits with code 0 on errors and reports them only as text (#7), e.g.
    ``Error: Cannot connect to GlobalProtect Portal.``. ``show --error`` prints the same kind of
    line, but there it is data: the last error the client remembers (`GlobalProtect.last_error`).
    """
    match = GP_ERROR_LINE_PATTERN.search(clean_output(output))
    if match is None:
        return None
    return match["message"] or match.group(0).strip()


def find_usage_error(output: str) -> str | None:
    """Return the first line of `output` if the client rejected the command's options, else None.

    The CLI-only build prints e.g. ``Wrong usage, no value following the option, …`` or
    ``Usage: set-config --ssl-only [yes|no]`` and still exits with code 0 (#7).
    """
    text = clean_output(output).strip()
    if not text.startswith(GP_USAGE_ERROR_MARKERS):
        return None
    return text.splitlines()[0].strip()


def find_set_failure(output: str) -> str | None:
    """Return the reason of a failed ``set-…`` command, or None if `output` reports no failure.

    ``set-config --ssl-only yes`` on a portal that locks the setting prints ``Set ssl-only is
    failed, error is  Not allowed from portal.`` and exits with code 0 (#12).
    """
    match = GP_SET_FAILED_PATTERN.search(clean_output(output))
    if match is None:
        return None
    return match["reason"] or match.group(0).strip()


def find_not_connected(output: str) -> str | None:
    """Return the first line of `output` if the client found no connection to act on, else None.

    With nothing connected, the CLI-only build's ``disconnect`` prints ``Configuration was not
    downloaded, cannot be disconnected.`` and exits with code 0 (#17).
    """
    text = clean_output(output).strip()
    if not text.startswith(GP_NOT_CONNECTED_MARKERS):
        return None
    return text.splitlines()[0].strip()


def find_login_host(output: str) -> str | None:
    """Return the host that asks for login credentials in `output` (the last one), or None.

    Before its credential prompts ``connect`` prints ``<portal> - Enter login credentials``, and
    ``<gateway> - Authentication Failed. Enter login credentials``
    when the gateway asks again (#19).
    """
    matches = GP_LOGIN_HOST_PATTERN.findall(clean_output(output))
    return matches[-1] if matches else None


def parse_command_line(line: str) -> CommandSpec:
    """Read one help line such as ``show --version`` or ``launch-ui [--recover]``.

    The command's own options are the ``--x`` words before the first optional ``[...]`` or
    placeholder ``<...>`` part. On the CLI-only build a line is ``connect  -- connect to server``:
    a lone ``--`` starts a description, which is not part of the usage (#1).
    """
    words = line.split()
    if "--" in words:
        words = words[: words.index("--")]
    usage = " ".join(words)
    name, *rest = usage.split(" ")
    options: list[str] = []
    for word in rest:
        if not word.startswith("--"):
            break
        options.append(word)
    return CommandSpec(name=name, options=tuple(options), usage=usage)


def parse_commands(output: str) -> tuple[CommandSpec, ...]:
    """Read the list of accepted commands from ``help`` output (or from a rejection message).

    Lines that start with a lower-case command name are commands; headers and blank lines are
    skipped.

    Raises:
        GPParseError: no command found in `output`.

    """
    commands = tuple(
        parse_command_line(line)
        for line in output.splitlines()
        if GP_COMMAND_LINE_PATTERN.match(line)
    )
    if not commands:
        raise GPParseError("help", output)
    return commands
