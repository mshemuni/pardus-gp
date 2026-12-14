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
from pardus_gp.models import ConnectionState, KnownPortal, SslOnlySetting, Status, Version
from pardus_gp.utils import ANSI_RESET, JSON_SCHEMA, STATE_COLORS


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
class VersionReport:
    """The GlobalProtect client's version and this package's own."""

    client: Version
    pardus_gp: str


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
    | VersionReport
    | SettingsReport
    | SettingValue
    | ErrorReport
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
        case VersionReport(client=client, pardus_gp=own):
            data = {"type": "version", "client": str(client), "pardus_gp": own}
        case SettingsReport(path=path, values=values):
            data = {"type": "settings", "path": str(path), "settings": dict(values)}
        case SettingValue(name=name, value=value):
            data = {"type": "setting", "name": name, "value": value}
        case ErrorReport(code=code, message=message):
            data = {"type": "error", "error": {"code": code, "message": message}}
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
        case VersionReport(client=client, pardus_gp=own):
            return _("GlobalProtect {client}\nPardus GP Client {own}").format(
                client=client, own=own
            )
        case SettingsReport(path=path, values=values):
            lines = [f"{name} = {value}" for name, value in values.items()]
            return "\n".join([*lines, _("(file: {path})").format(path=path)])
        case SettingValue(value=value):
            return value
        case ErrorReport(message=message):
            return message
        case [*items] if all(isinstance(item, KnownPortal) for item in items):
            if not items:
                return _("No known portals.")
            return "\n".join(_portal_line(item) for item in items)
        case _:
            raise TypeError(
                _("Cannot show a result of type {type}").format(type=type(result).__name__)
            )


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
