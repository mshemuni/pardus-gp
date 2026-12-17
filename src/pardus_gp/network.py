# SPDX-License-Identifier: GPL-3.0-or-later
"""The gateway's DNS servers and suffixes, applied through NetworkManager (#60, todo.md §3).

On Pardus, GlobalProtect's own DNS step never reaches the resolver. PanGPS sees NetworkManager
running and only edits a stored ``gpd0`` profile (``nmcli connection modify``), but the live
``gpd0`` is a device NetworkManager treats as an outside one. So right after a connect the library
applies the gateway's settings to the live device::

    nmcli device modify gpd0 ipv4.dns <servers> ipv4.dns-search <suffixes> ipv4.dns-priority 50

NetworkManager then writes ``/etc/resolv.conf`` itself: the tunnel's servers first, the LAN
resolver after them, and the suffixes on its ``search`` line. The change lasts until ``gpd0`` goes
down.

Rules:

- **Nothing here writes a file**: ``/etc/resolv.conf`` stays NetworkManager's.
- **The settings come from PanGPS**, from the resolv.conf it writes on every connect (only read).
  Only its part under ``### Added by GlobalProtect ###`` counts: the ``nameserver`` lines (IPv4
  only, since PanGPS turns IPv6 off on ``gpd0``) and the ``search`` line with the gateway's DNS
  suffixes. PanGPS writes that line only when the gateway sends suffixes; its exact form is not
  recorded yet, so suffixes may be separated by spaces or commas.
- **Shown, never modified**: there is no way to add, change or remove a server or a suffix.
- **Fail soft**: the tunnel is up either way, so nothing here raises. A missing file, a missing
  ``nmcli`` or a refusal is logged, and the settings in use then read as none. NetworkManager lets
  a local desktop session do this, but asks an SSH session to authenticate, which fails here.
"""

import logging
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from pardus_gp.errors import GPError
from pardus_gp.i18n import _
from pardus_gp.models import CommandResult, DnsSettings
from pardus_gp.runner import Runner, SubprocessRunner
from pardus_gp.utils import (
    GATEWAY_DNS_PRIORITY,
    GP_NAMESERVER_PATTERN,
    GP_RESOLV_ADDED_MARKER,
    GP_RESOLV_MAX_BYTES,
    GP_RESOLV_ORIGINAL_MARKER,
    GP_RESOLV_PATH,
    GP_SEARCH_PATTERN,
    GP_TUNNEL_DEVICE,
    LOGGER_NAME,
    NMCLI_PATH,
    NMCLI_TIMEOUT,
    NMCLI_VALUE_SEPARATOR,
    Checker,
)

logger = logging.getLogger(LOGGER_NAME)


def _unique(values: Iterable[str], valid: Callable[[object], bool]) -> tuple[str, ...]:
    """Return the `valid` values, in order, each once."""
    found: list[str] = []
    for value in values:
        if valid(value) and value not in found:
            found.append(value)
    return tuple(found)


def parse_gateway_dns(text: str) -> DnsSettings:
    """Return the DNS settings PanGPS added, from the text of its resolv.conf; never raises.

    Only the part after ``### Added by GlobalProtect ###`` and before ``### Original Contents ###``
    counts; without the first marker there is nothing.
    """
    _before, found, added = text.partition(GP_RESOLV_ADDED_MARKER)
    if not found:
        return DnsSettings()
    added = added.partition(GP_RESOLV_ORIGINAL_MARKER)[0]
    servers = [match.group(1) for match in GP_NAMESERVER_PATTERN.finditer(added)]
    suffixes = [
        suffix
        for match in GP_SEARCH_PATTERN.finditer(added)
        for suffix in re.split(r"[\s,]+", match.group(1).partition("#")[0])
    ]
    return DnsSettings(_unique(servers, Checker.is_ipv4), _unique(suffixes, Checker.is_domain))


def parse_nmcli_dns(text: str) -> DnsSettings:
    """Return the settings in ``nmcli -g IP4.DNS,IP4.SEARCHES device show`` output; never raises.

    nmcli prints one line per field (servers, then suffixes), its values separated by `` | ``.
    """
    lines = [*text.splitlines(), "", ""]

    def values(line: str) -> list[str]:
        return [value.strip() for value in line.split(NMCLI_VALUE_SEPARATOR)]

    return DnsSettings(
        _unique(values(lines[0]), Checker.is_ipv4), _unique(values(lines[1]), Checker.is_domain)
    )


class NetworkManager:
    """Applies the gateway's DNS settings to the tunnel device and reads them back, with nmcli."""

    def __init__(
        self,
        runner: Runner | None = None,
        *,
        resolv_path: Path | None = None,
        device: str = GP_TUNNEL_DEVICE,
        timeout: float = NMCLI_TIMEOUT,
    ) -> None:
        """Run nmcli with `runner` and read the gateway's settings from `resolv_path`.

        Args:
            runner: runs nmcli; by default a `SubprocessRunner` of ``/usr/bin/nmcli`` (no shell,
                stdin closed).
            resolv_path: the resolv.conf PanGPS writes; by default its place in the install dir.
            device: the tunnel device, ``gpd0``.
            timeout: seconds an nmcli command may run.

        Raises:
            ValueError: `timeout` is not a positive number.

        """
        if not Checker.is_positive_number(timeout):
            raise ValueError(
                _("Timeout must be a positive number, got {timeout!r}").format(timeout=timeout)
            )
        self.runner: Runner = SubprocessRunner(NMCLI_PATH) if runner is None else runner
        self.resolv_path = GP_RESOLV_PATH if resolv_path is None else resolv_path
        self.device = device
        self.timeout = timeout

    def gateway_dns(self) -> DnsSettings:
        """Return the servers and suffixes the gateway sent, from PanGPS's resolv.conf.

        Never raises: an unreadable or oversized file gives empty settings.
        """
        try:
            with self.resolv_path.open("rb") as file:
                data = file.read(GP_RESOLV_MAX_BYTES + 1)
        except OSError as error:
            logger.debug("gateway DNS not read from %s: %s", self.resolv_path, error.strerror)
            return DnsSettings()
        if len(data) > GP_RESOLV_MAX_BYTES:
            logger.debug("gateway DNS not read: %s is too large", self.resolv_path)
            return DnsSettings()
        return parse_gateway_dns(data.decode("utf-8", errors="replace"))

    def apply_gateway_dns(self) -> DnsSettings:
        """Give the tunnel device the gateway's servers and suffixes; return what was applied.

        Runs ``nmcli device modify <device> ipv4.dns <servers> ipv4.dns-search <suffixes>
        ipv4.dns-priority 50``, leaving out what the gateway did not send. Returns empty settings
        if nothing was applied. Never raises: the tunnel is up either way, so a failure is only
        logged.
        """
        dns = self.gateway_dns()
        if dns.is_empty:
            logger.info("gateway DNS: nothing to apply")
            return DnsSettings()
        args = ["device", "modify", self.device]
        if dns.servers:
            args += ["ipv4.dns", ",".join(dns.servers)]
        if dns.suffixes:
            args += ["ipv4.dns-search", ",".join(dns.suffixes)]
        args += ["ipv4.dns-priority", str(GATEWAY_DNS_PRIORITY)]
        if self._nmcli(args, failure_level=logging.WARNING) is None:
            return DnsSettings()
        logger.info(
            "gateway DNS applied to %s: servers %s, suffixes %s",
            self.device,
            ", ".join(dns.servers) or "-",
            ", ".join(dns.suffixes) or "-",
        )
        return dns

    def dns_in_use(self) -> DnsSettings:
        """Return the DNS servers and suffixes the tunnel device has now; empty if none or unknown.

        Reads ``nmcli -g IP4.DNS,IP4.SEARCHES device show <device>``. Never raises.
        """
        result = self._nmcli(("-g", "IP4.DNS,IP4.SEARCHES", "device", "show", self.device))
        return DnsSettings() if result is None else parse_nmcli_dns(result.stdout)

    def _nmcli(
        self, args: Sequence[str], *, failure_level: int = logging.DEBUG
    ) -> CommandResult | None:
        """Run ``nmcli <args>``; return the result, or None if it failed (logged at that level)."""
        command = " ".join(args)
        try:
            result = self.runner.run(args, timeout=self.timeout)
        except (GPError, OSError) as error:
            logger.log(
                failure_level,
                "nmcli %s failed: %s",
                command,
                getattr(error, "code", type(error).__name__),
            )
            return None
        if result.returncode != 0:
            reason = (result.stderr or result.stdout).strip()
            logger.log(
                failure_level, "nmcli %s failed (exit %d): %s", command, result.returncode, reason
            )
            return None
        return result
