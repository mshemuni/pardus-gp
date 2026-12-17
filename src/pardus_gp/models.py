# SPDX-License-Identifier: GPL-3.0-or-later
"""Typed results returned by the library."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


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


@dataclass(frozen=True)
class DnsSettings:
    """DNS servers and suffixes (search domains) of the tunnel (#60). Shown, never edited.

    Attributes:
        servers: IPv4 addresses of the DNS servers, in order.
        suffixes: the DNS suffixes tried for a name without a domain, e.g. ``"corp.example"``.

    """

    servers: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        """Return True if there are neither servers nor suffixes."""
        return not self.servers and not self.suffixes


@dataclass(frozen=True)
class ConnectionDetails:
    """The connection's details (``show --details``).

    A field is None while the client leaves it empty: all of them while disconnected, the
    location even while connected (recorded, #34).

    Attributes:
        gateway_name: the gateway's name; the recorded one was its host name (#34).
        gateway_description: its description.
        assigned_ip: the address the tunnel got.
        gateway_ip: the gateway's address.
        gateway_location: where the gateway is.
        protocol: the tunnel protocol, e.g. ``"IPSec"`` or ``"SSL"``.
        uptime: seconds since the tunnel came up.
        fields: every ``label: value`` line as printed, including labels not known here.
        dns_servers: the IPv4 DNS servers the tunnel device has, read from NetworkManager, not
            from ``show --details`` (#60); empty while disconnected or when it has none.
        dns_suffixes: its DNS suffixes (search domains), read the same way.

    """

    gateway_name: str | None = None
    gateway_description: str | None = None
    assigned_ip: str | None = None
    gateway_ip: str | None = None
    gateway_location: str | None = None
    protocol: str | None = None
    uptime: int | None = None
    fields: Mapping[str, str] = field(default_factory=dict)
    dns_servers: tuple[str, ...] = ()
    dns_suffixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Statistics:
    """Traffic counters (``show --statistics``); None while the client leaves a counter empty.

    Attributes:
        bytes_in, bytes_out: bytes received and sent through the tunnel.
        packets_in, packets_out: packets received and sent.
        errors_in, errors_out: packets with errors, received and sent.
        fields: every ``label: value`` line as printed.

    """

    bytes_in: int | None = None
    bytes_out: int | None = None
    packets_in: int | None = None
    packets_out: int | None = None
    errors_in: int | None = None
    errors_out: int | None = None
    fields: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class InfoNode:
    """One line of an indented report (``show --host-state``) and the lines under it.

    ``os: Linux`` is a node with name ``"os"`` and value ``"Linux"``; ``network-interface`` is a
    node without a value whose `children` are the indented lines below it. ``list: `` (a colon and
    nothing after it) has the value ``""``. Names repeat (``entry``), so children are a tuple.
    """

    name: str
    value: str | None = None
    children: tuple["InfoNode", ...] = ()

    def find(self, name: str) -> "InfoNode | None":
        """Return the first node named `name` here or below (depth first), or None."""
        if self.name == name:
            return self
        for child in self.children:
            found = child.find(name)
            if found is not None:
                return found
        return None


@dataclass(frozen=True)
class HostState:
    """The host information GlobalProtect sends to gateways for HIP checks (``show --host-state``).

    Attributes:
        report: the whole report as a tree; its top-level nodes are e.g. ``generate-time`` and
            ``categories``.

    """

    report: tuple[InfoNode, ...]

    def find(self, name: str) -> InfoNode | None:
        """Return the first node named `name` (e.g. ``"host-name"``), or None."""
        for node in self.report:
            found = node.find(name)
            if found is not None:
                return found
        return None


@dataclass(frozen=True)
class ManualGateway:
    """A gateway the app may connect to by hand (``show --manual-gateway``).

    Attributes:
        name: the gateway's name (used by `GlobalProtect.set_preferred_gateway`).
        address: its host name or address.
        preferred: True if it is marked as the preferred gateway.

    """

    name: str
    address: str
    preferred: bool = False


@dataclass(frozen=True)
class Directories:
    """Where GlobalProtect keeps its files (``show --gp-dir``).

    Attributes:
        working: the installation's working directory (``/opt/paloaltonetworks/globalprotect``).
        user: the user's own directory (``~/.GlobalProtect``), where `collect_log` saves.

    """

    working: Path
    user: Path
