# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn ``globalprotect`` text output into typed results.

Parsers never run anything; they only read text. Real outputs are kept in ``tests/fixtures``.
"""

from pathlib import Path

from pardus_gp.errors import GPParseError
from pardus_gp.models import (
    CommandSpec,
    ConnectionDetails,
    ConnectionState,
    Directories,
    HostState,
    InfoNode,
    ManualGateway,
    SslOnlySetting,
    Statistics,
    Status,
    Version,
)
from pardus_gp.utils import (
    ANSI_ESCAPE_PATTERN,
    GP_BUSY_MARKERS,
    GP_COMMAND_LINE_PATTERN,
    GP_CONNECTED_PATTERN,
    GP_DETAILS_LABELS,
    GP_ERROR_LINE_PATTERN,
    GP_LABEL_LINE_PATTERN,
    GP_LOGIN_HOST_PATTERN,
    GP_MANUAL_GATEWAY_COLUMNS,
    GP_NO_HOST_STATE,
    GP_NO_NOTIFICATION,
    GP_NO_WELCOME_PAGE,
    GP_NOT_CONNECTED_MARKERS,
    GP_NOT_PREFERRED_VALUES,
    GP_OTHER_USER_PATTERN,
    GP_SET_FAILED_PATTERN,
    GP_SSL_ONLY_LOCKED,
    GP_SSL_ONLY_PATTERN,
    GP_STATES,
    GP_STATISTICS_LABELS,
    GP_STATUS_PATTERN,
    GP_SUPPORT_FILE_PATTERN,
    GP_UNAVAILABLE_MARKERS,
    GP_USAGE_ERROR_MARKERS,
    GP_USER_DIR_LABEL,
    GP_VERSION_PATTERN,
    GP_WORKING_DIR_LABEL,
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


def find_busy(output: str) -> str | None:
    """Return the first line of `output` if another ``globalprotect`` session runs, else None.

    The CLI allows one session at a time: while one runs (e.g. a ``connect`` waiting at a prompt),
    every other command prints ``Unable to establish a new GlobalProtect connection as a
    GlobalProtect connection is already established …`` and exits with code 1 (#41).
    """
    text = clean_output(output).strip()
    if not text.startswith(GP_BUSY_MARKERS):
        return None
    return text.splitlines()[0].strip()


def find_other_user(output: str) -> tuple[str, str] | None:
    """Return the user GlobalProtect runs for and the client's line, if it refused ours (#62).

    The agent runs for one user at a time and rejects every other user's command with
    ``GlobalProtect is running for user <name>.`` and a request to log out and in again, exit
    code 0. Returns ``(name, first line)``, else None.
    """
    lines = clean_output(output).strip().splitlines()
    match = GP_OTHER_USER_PATTERN.match(lines[0].strip()) if lines else None
    if match is None or not match["user"]:
        return None
    return match["user"], lines[0].strip()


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


# ---------------------------------------------------------------- other commands (#27)


def _says(output: str, text: str) -> bool:
    """Return True if `output`, trimmed and without a final dot, is `text` (any case)."""
    return clean_output(output).strip().rstrip(".").casefold() == text.casefold()


def parse_labels(output: str) -> dict[str, str]:
    """Return the ``Label: value`` lines of `output` as a dict, labels as printed."""
    return {
        match["label"]: match["value"]
        for match in GP_LABEL_LINE_PATTERN.finditer(clean_output(output))
    }


def _known_fields(
    command: str, output: str, labels: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Return (all labels, known field -> value) of `output`; raise if no label is known."""
    fields = parse_labels(output)
    known = {
        labels[label.casefold()]: value
        for label, value in fields.items()
        if label.casefold() in labels
    }
    if not known:
        raise GPParseError(command, output)
    return fields, known


def _number(value: str | None) -> int | None:
    """Return `value` as an int (``1,234`` too), or None if it is empty or not a number."""
    if not value:
        return None
    digits = value.replace(",", "").strip()
    return int(digits) if digits.isdecimal() else None


def parse_details(output: str) -> ConnectionDetails:
    """Read ``show --details``: ``Gateway Name: …``, ``Uptime(sec): …`` and so on.

    Raises:
        GPParseError: none of the known labels is in `output`.

    """
    fields, known = _known_fields("show --details", output, dict(GP_DETAILS_LABELS))

    def text(name: str) -> str | None:
        return known.get(name) or None

    return ConnectionDetails(
        gateway_name=text("gateway_name"),
        gateway_description=text("gateway_description"),
        assigned_ip=text("assigned_ip"),
        gateway_ip=text("gateway_ip"),
        gateway_location=text("gateway_location"),
        protocol=text("protocol"),
        uptime=_number(known.get("uptime")),
        fields=fields,
    )


def parse_statistics(output: str) -> Statistics:
    """Read ``show --statistics``: ``Bytes In: …``, ``Packet Out Error: …`` and so on.

    Raises:
        GPParseError: none of the known labels is in `output`.

    """
    fields, known = _known_fields("show --statistics", output, dict(GP_STATISTICS_LABELS))
    return Statistics(**{name: _number(value) for name, value in known.items()}, fields=fields)


def _info_node(line: str) -> InfoNode:
    """Return the node of one report line: ``name: value``, ``name:`` or ``name``."""
    name, colon, value = line.strip().partition(":")
    return InfoNode(name.strip(), value.strip() if colon else None)


def parse_host_state(output: str) -> HostState | None:
    """Read ``show --host-state``: an indented ``name: value`` report; None if it has none.

    Indentation nests the lines: a line belongs to the nearest line above it with less indent.

    Raises:
        GPParseError: `output` has no report lines.

    """
    if _says(output, GP_NO_HOST_STATE):
        return None
    root: list[InfoNode] = []
    # (indent, node, its children); the children lists are filled, then frozen into tuples.
    stack: list[tuple[int, InfoNode, list[InfoNode]]] = []

    def close(levels: int) -> None:
        for _level in range(levels):
            _indent, node, children = stack.pop()
            done = InfoNode(node.name, node.value, tuple(children))
            (stack[-1][2] if stack else root)[-1] = done

    for line in clean_output(output).splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        node = _info_node(line)
        deeper = [entry for entry in stack if entry[0] >= indent]
        close(len(deeper))
        (stack[-1][2] if stack else root).append(node)
        stack.append((indent, node, []))
    close(len(stack))
    if not root:
        raise GPParseError("show --host-state", output)
    return HostState(tuple(root))


def parse_notifications(output: str) -> tuple[str, ...]:
    """Read ``show --notification``: its lines, or ``()`` for ``There is no notification.``.

    Only the empty answer is recorded (#27); any other output is kept line by line.
    """
    if _says(output, GP_NO_NOTIFICATION):
        return ()
    return tuple(line.strip() for line in clean_output(output).splitlines() if line.strip())


def parse_welcome_page(output: str) -> str | None:
    """Read ``show --welcome-page``: its text, or None for ``There is no welcome page.`` (#27)."""
    if _says(output, GP_NO_WELCOME_PAGE):
        return None
    return clean_output(output).strip() or None


def parse_manual_gateways(output: str) -> tuple[ManualGateway, ...]:
    """Read ``show --manual-gateway``: a table with the columns Name, Address and Preferred.

    The name is cut at the header's Address position, so names with spaces are kept whole.

    Raises:
        GPParseError: there is no header line.

    """
    lines = clean_output(output).splitlines()
    index = next(
        (i for i, line in enumerate(lines) if tuple(line.split()) == GP_MANUAL_GATEWAY_COLUMNS),
        None,
    )
    if index is None:
        raise GPParseError("show --manual-gateway", output)
    address_start, preferred_start = (
        lines[index].index(column) for column in GP_MANUAL_GATEWAY_COLUMNS[1:]
    )
    gateways = []
    for row in lines[index + 1 :]:
        if not row.strip() or set(row.strip()) == {"-"}:
            continue
        # A long address runs past its column (recorded, #27), so only the name is cut by
        # position; the address is the next word and anything after it is the Preferred value.
        # A word that starts in the Preferred column is not an address.
        name = row[:address_start].strip()
        rest = row[address_start:]
        if len(rest) - len(rest.lstrip()) >= preferred_start - address_start:
            continue
        address, _blank, preferred = rest.strip().partition(" ")
        preferred = preferred.strip()
        if name and address:
            gateways.append(
                ManualGateway(name, address, preferred.casefold() not in GP_NOT_PREFERRED_VALUES)
            )
    return tuple(gateways)


def parse_directories(output: str) -> Directories:
    """Read ``show --gp-dir``: the working and the user directory.

    Raises:
        GPParseError: one of them is missing.

    """
    labels = parse_labels(output)
    working = labels.get(GP_WORKING_DIR_LABEL)
    user = labels.get(GP_USER_DIR_LABEL)
    if not working or not user:
        raise GPParseError("show --gp-dir", output)
    return Directories(Path(working), Path(user))


def find_support_file(output: str) -> Path | None:
    """Return the archive ``collect-log`` says it saved, or None."""
    match = GP_SUPPORT_FILE_PATTERN.search(clean_output(output))
    return None if match is None else Path(match["path"])
