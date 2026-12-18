# SPDX-License-Identifier: GPL-3.0-or-later
"""Show library results to people or programs: `format_result` (todo.md §3, §10a).

Human-readable text is translated; machine-readable output is one JSON object with
``"schema": 1``, stable English keys and enum values as strings, never translated.

Example::

    from pardus_gp import GlobalProtect, format_result

    print(format_result(GlobalProtect().status()))                         # Status: Disconnected
    print(format_result(GlobalProtect().status(), machine_readable=True))  # {"schema": 1, ...}
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pardus_gp.errors import GPError
from pardus_gp.i18n import _
from pardus_gp.models import (
    ConnectionDetails,
    ConnectionState,
    Directories,
    HostState,
    InfoNode,
    KnownPortal,
    ManualGateway,
    SslOnlySetting,
    Statistics,
    Status,
    Version,
)
from pardus_gp.utils import (
    ANSI_RESET,
    APP_COPYRIGHT,
    APP_LICENSE,
    CLI_PROG,
    JSON_SCHEMA,
    STATE_COLORS,
)


@dataclass(frozen=True)
class ActionDone:
    """A command that changes something finished (``connect``, ``disconnect``, ...).

    Attributes:
        action: what was done, a stable English name (``"connect"``).
        message: what to tell a person (translated).
        target: what it was done to (portal, gateway, file), if anything.
        details: more facts for programs (``{"remembered": True}``), added to the JSON.

    """

    action: str
    message: str
    target: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LastError:
    """The last error GlobalProtect remembers (`GlobalProtect.last_error`), or None."""

    message: str | None


@dataclass(frozen=True)
class AboutReport:
    """``pardus-gp about`` (#42): this package and the GlobalProtect client.

    Attributes:
        pardus_gp: this package's version.
        client: the GlobalProtect client's version; None if it could not be read.
        client_error: why it could not be read (translated), else None.

    """

    pardus_gp: str
    client: Version | None
    client_error: str | None = None


def about_lines(name: str, version: str) -> tuple[str, ...]:
    """Return the About text, one line each: `name` and `version`, what it is, copyright, license.

    ``pardus-gp about`` prints it (with the program name and the client's version after the first
    line); the TUI and GUI show it in their About dialogs (with the app name).
    """
    return (
        f"{name} {version}",
        _("Connects to GlobalProtect VPNs through the GlobalProtect Linux client."),
        APP_COPYRIGHT,
        _("License: {license}").format(license=APP_LICENSE),
    )


@dataclass(frozen=True)
class SettingsReport:
    """All settings (``pardus-gp config list``) and the file they come from."""

    path: Path
    values: Mapping[str, str]


@dataclass(frozen=True)
class SettingValue:
    """One setting (``pardus-gp config get``)."""

    name: str
    value: str


@dataclass(frozen=True)
class Notifications:
    """The client's notifications (`GlobalProtect.notifications`)."""

    messages: tuple[str, ...]


@dataclass(frozen=True)
class WelcomePage:
    """The portal's welcome page (`GlobalProtect.welcome_page`), or None."""

    text: str | None


@dataclass(frozen=True)
class GatewayList:
    """The manual gateways (`GlobalProtect.manual_gateways`)."""

    gateways: tuple[ManualGateway, ...]


@dataclass(frozen=True)
class ErrorReport:
    """A failure to report: a stable `code` and a translated `message`."""

    code: str
    message: str

    @classmethod
    def from_error(cls, error: GPError) -> "ErrorReport":
        """Return the report for one of our exceptions."""
        return cls(code=error.code, message=str(error))


type Result = (
    Status
    | SslOnlySetting
    | Sequence[KnownPortal]
    | ActionDone
    | LastError
    | AboutReport
    | SettingsReport
    | SettingValue
    | ErrorReport
    | ConnectionDetails
    | Statistics
    | HostState
    | Notifications
    | WelcomePage
    | GatewayList
    | Directories
)


def state_name(state: ConnectionState) -> str:
    """Return the translated name of `state`."""
    names = {
        ConnectionState.CONNECTED: _("Connected"),
        ConnectionState.CONNECTING: _("Connecting"),
        ConnectionState.DISCONNECTED: _("Disconnected"),
        ConnectionState.DISCONNECTING: _("Disconnecting"),
        ConnectionState.ERROR: _("Error"),
        ConnectionState.UNKNOWN: _("Unknown"),
    }
    return names[state]


def other_user_text(user: str) -> str:
    """Return the apps' status line while GlobalProtect runs for `user`, not this one (#62)."""
    return _(
        "GlobalProtect is in use by user {user}. Once {user} logs out, log out and back in to "
        "use it."
    ).format(user=user)


def _paint(text: str, state: ConnectionState, color: bool) -> str:
    """Return `text` in the color of `state`, if `color` and the state has one."""
    code = STATE_COLORS.get(state)
    return f"{code}{text}{ANSI_RESET}" if color and code else text


def to_data(result: Result) -> dict[str, Any]:
    """Return `result` as a JSON-ready dict with ``schema`` and ``type`` keys.

    Raises:
        TypeError: `result` is not something this module shows.

    """
    data: dict[str, Any]
    match result:
        case Status(state=state, text=text):
            data = {"type": "status", "state": state.value, "text": text}
        case SslOnlySetting(enabled=enabled, changeable=changeable):
            data = {"type": "ssl_only", "enabled": enabled, "changeable": changeable}
        case ActionDone(action=action, target=target, details=details):
            data = {**details, "type": "done", "action": action, "target": target}
        case LastError(message=message):
            data = {"type": "last_error", "message": message}
        case AboutReport(pardus_gp=own, client=client, client_error=client_error):
            data = {
                "type": "about",
                "pardus_gp": own,
                "client": None if client is None else str(client),
                "client_error": client_error,
                "copyright": APP_COPYRIGHT,
                "license": APP_LICENSE,
            }
        case SettingsReport(path=path, values=values):
            data = {"type": "settings", "path": str(path), "settings": dict(values)}
        case SettingValue(name=name, value=value):
            data = {"type": "setting", "name": name, "value": value}
        case ErrorReport(code=code, message=message):
            data = {"type": "error", "error": {"code": code, "message": message}}
        case ConnectionDetails():
            data = {"type": "details", **_fields(result, DETAILS_FIELDS)}
        case Statistics():
            data = {"type": "statistics", **_fields(result, STATISTICS_FIELDS)}
        case HostState(report=report):
            data = {"type": "host_state", "report": [_node_data(node) for node in report]}
        case Notifications(messages=messages):
            data = {"type": "notifications", "notifications": list(messages)}
        case WelcomePage(text=text):
            data = {"type": "welcome_page", "text": text}
        case GatewayList(gateways=gateways):
            data = {
                "type": "gateways",
                "gateways": [
                    {"name": item.name, "address": item.address, "preferred": item.preferred}
                    for item in gateways
                ],
            }
        case Directories(working=working, user=user):
            data = {"type": "directories", "working": str(working), "user": str(user)}
        case [*items] if all(isinstance(item, KnownPortal) for item in items):
            data = {
                "type": "portals",
                "portals": [
                    {
                        "address": item.address,
                        "username": item.username,
                        "is_last_used": item.is_last_used,
                    }
                    for item in items
                ],
            }
        case _:
            raise TypeError(
                _("Cannot show a result of type {type}").format(type=type(result).__name__)
            )
    return {"schema": JSON_SCHEMA, **data}


def to_text(result: Result, *, color: bool = False) -> str:
    """Return `result` as translated text for people; `color` paints the connection state.

    Raises:
        TypeError: `result` is not something this module shows.

    """
    match result:
        case Status(state=state, text=text):
            name = state_name(state)
            shown = _paint(name, state, color)
            # The client's words are English: add them only when they say more than the state.
            if text and text.rstrip(".").casefold() != state.value:
                return _("Status: {state} ({text})").format(state=shown, text=text)
            return _("Status: {state}").format(state=shown)
        case SslOnlySetting(enabled=enabled, changeable=changeable):
            value = _("on") if enabled else _("off")
            if changeable:
                return _("SSL only: {value}").format(value=value)
            return _("SSL only: {value} (the portal does not allow changing it)").format(
                value=value
            )
        case ActionDone(message=message):
            return message
        case LastError(message=message):
            return message if message is not None else _("No error remembered.")
        case AboutReport(pardus_gp=own, client=client, client_error=client_error):
            first, *rest = about_lines(CLI_PROG, own)
            if client is not None:
                client_line = f"GlobalProtect {client}"
            else:
                client_line = _("GlobalProtect: version unknown ({reason})").format(
                    reason=client_error
                )
            return "\n".join([first, client_line, *rest])
        case SettingsReport(path=path, values=values):
            lines = [f"{name} = {value}" for name, value in values.items()]
            return "\n".join([*lines, _("(file: {path})").format(path=path)])
        case SettingValue(value=value):
            return value
        case ErrorReport(message=message):
            return message
        case ConnectionDetails() | Statistics():
            return _labelled(result)
        case HostState(report=report):
            if not report:
                return _("No host information has been collected.")
            return "\n".join(_node_lines(report, 0))
        case Notifications(messages=messages):
            return "\n".join(messages) if messages else _("No notifications.")
        case WelcomePage(text=text):
            return text if text is not None else _("No welcome page.")
        case GatewayList(gateways=gateways):
            if not gateways:
                return _("No manual gateways.")
            return "\n".join(_gateway_line(item) for item in gateways)
        case Directories(working=working, user=user):
            return _("Working directory: {working}\nUser directory: {user}").format(
                working=working, user=user
            )
        case [*items] if all(isinstance(item, KnownPortal) for item in items):
            if not items:
                return _("No known portals.")
            return "\n".join(_portal_line(item) for item in items)
        case _:
            raise TypeError(
                _("Cannot show a result of type {type}").format(type=type(result).__name__)
            )


# The fields of `ConnectionDetails` and `Statistics` that are shown, in order.
DETAILS_FIELDS = (
    "gateway_name",
    "gateway_description",
    "gateway_ip",
    "gateway_location",
    "assigned_ip",
    "dns_servers",
    "dns_suffixes",
    "protocol",
    "uptime",
)
STATISTICS_FIELDS = (
    "bytes_in",
    "bytes_out",
    "packets_in",
    "packets_out",
    "errors_in",
    "errors_out",
)


def _fields(result: ConnectionDetails | Statistics, names: Sequence[str]) -> dict[str, Any]:
    """Return the fields `names` of `result`; tuples (the DNS settings, #60) as lists, for JSON."""
    values = {name: getattr(result, name) for name in names}
    return {
        name: list(value) if isinstance(value, tuple) else value for name, value in values.items()
    }


def _field_labels() -> dict[str, str]:
    """Return the translated label of each shown field."""
    return {
        "gateway_name": _("Gateway"),
        "gateway_description": _("Description"),
        "gateway_ip": _("Gateway address"),
        "gateway_location": _("Location"),
        "assigned_ip": _("Assigned address"),
        "dns_servers": _("DNS servers"),
        "dns_suffixes": _("DNS suffixes"),
        "protocol": _("Protocol"),
        "uptime": _("Uptime"),
        "bytes_in": _("Bytes received"),
        "bytes_out": _("Bytes sent"),
        "packets_in": _("Packets received"),
        "packets_out": _("Packets sent"),
        "errors_in": _("Errors received"),
        "errors_out": _("Errors sent"),
    }


def duration_text(seconds: int) -> str:
    """Return `seconds` as ``H:MM:SS``."""
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02d}:{second:02d}"


def _labelled(result: ConnectionDetails | Statistics) -> str:
    """Return `result` as aligned ``label: value`` lines; a message if every value is empty."""
    is_details = isinstance(result, ConnectionDetails)
    values = _fields(result, DETAILS_FIELDS if is_details else STATISTICS_FIELDS)
    if all(value is None or value == [] for value in values.values()):
        return (
            _("No connection details (not connected).")
            if is_details
            else _("No statistics (not connected).")
        )
    labels = _field_labels()
    width = max(len(labels[name]) for name in values)
    lines = []
    for name, value in values.items():
        if name == "uptime" and value is not None:
            value = duration_text(value)
        elif name in ("dns_servers", "dns_suffixes"):  # lists (#60); none shows as "-"
            value = ", ".join(value) or None
        shown = "-" if value is None else str(value)
        lines.append(f"{labels[name] + ':':<{width + 1}} {shown}")
    return "\n".join(lines)


def _node_data(node: InfoNode) -> dict[str, Any]:
    """Return a report node and its children as JSON-ready dicts."""
    return {
        "name": node.name,
        "value": node.value,
        "children": [_node_data(child) for child in node.children],
    }


def _node_lines(nodes: Sequence[InfoNode], depth: int) -> list[str]:
    """Return report nodes as indented lines, as the client prints them."""
    lines = []
    for node in nodes:
        text = node.name if node.value is None else f"{node.name}: {node.value}".rstrip()
        lines.append("    " * depth + text)
        lines.extend(_node_lines(node.children, depth + 1))
    return lines


def _gateway_line(gateway: ManualGateway) -> str:
    """Return one line of the gateway list; the preferred one is marked with ``*``."""
    mark = "*" if gateway.preferred else " "
    return f"{mark} {gateway.name} ({gateway.address})"


def _portal_line(portal: KnownPortal) -> str:
    """Return one line of the portal list; the last-used portal is marked with ``*``."""
    mark = "*" if portal.is_last_used else " "
    if portal.username:
        return _("{mark} {address} (user {username})").format(
            mark=mark, address=portal.address, username=portal.username
        )
    return f"{mark} {portal.address}"


def format_result(result: Result, *, machine_readable: bool = False, color: bool = False) -> str:
    """Return `result` as text for people, or as JSON with `machine_readable` (never colored).

    Raises:
        TypeError: `result` is not something this module shows.

    """
    if machine_readable:
        return json.dumps(to_data(result), ensure_ascii=False, sort_keys=True)
    return to_text(result, color=color)
