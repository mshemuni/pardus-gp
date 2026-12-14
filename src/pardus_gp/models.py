# SPDX-License-Identifier: GPL-3.0-or-later
"""Typed results returned by the library."""

from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True, order=True)
class Version:
    """A GlobalProtect client version such as ``6.2.8-1057``.

    Versions compare by (major, minor, patch, build); `raw` is ignored when comparing.
    """

    major: int
    minor: int
    patch: int
    build: int = 0
    raw: str = field(default="", compare=False)

    @property
    def release(self) -> tuple[int, int, int]:
        """Return ``(major, minor, patch)`` without the build number."""
        return (self.major, self.minor, self.patch)

    def __str__(self) -> str:
        """Return the version as GlobalProtect prints it, e.g. ``6.2.8-1057``."""
        text = f"{self.major}.{self.minor}.{self.patch}"
        return f"{text}-{self.build}" if self.build else text


@dataclass(frozen=True)
class CommandSpec:
    """One command the installed client accepts, as listed by ``globalprotect help``.

    Example: ``show --version`` -> ``CommandSpec("show", ("--version",), "show --version")``.
    `options` holds the options that are part of the command itself (not the optional ones in
    ``[...]`` or the placeholders in ``<...>``).
    """

    name: str
    options: tuple[str, ...] = ()
    usage: str = ""


@dataclass(frozen=True)
class CommandResult:
    """What a finished ``globalprotect`` process returned."""

    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str = ""
    duration: float = 0.0

    @property
    def command(self) -> str:
        """Return the arguments as one string, e.g. ``"show --version"``."""
        return " ".join(self.args)


@dataclass(frozen=True)
class KnownPortal:
    """A portal GlobalProtect remembers from earlier connections (read from its own files).

    Attributes:
        address: the portal, e.g. ``"vpn.example.com"``.
        username: the username GlobalProtect remembered for it, if any.
        is_last_used: True for the portal of the last connection.

    """

    address: str
    username: str | None = None
    is_last_used: bool = False


@dataclass(frozen=True)
class SslOnlySetting:
    """The client's SSL-only setting (``show --ssl-only``).

    Attributes:
        enabled: True if the tunnel uses SSL only (no IPsec).
        changeable: False if the portal does not allow changing it (``no(Not allowed to change)``).

    """

    enabled: bool
    changeable: bool = True


class ConnectionState(Enum):
    """The state of the VPN connection, as ``show --status`` reports it."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    ERROR = "error"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Status:
    """The connection status (``show --status``).

    Attributes:
        state: the connection state; `ConnectionState.UNKNOWN` for a state this library does not
            know yet.
        text: the client's own words after ``GlobalProtect status:``, e.g. ``"OnDemand mode."``.

    """

    state: ConnectionState
    text: str = ""
