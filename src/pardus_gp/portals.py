# SPDX-License-Identifier: GPL-3.0-or-later
r"""Portals GlobalProtect remembers, read from its own settings file (todo.md §11).

We keep no portal list of our own. GlobalProtect's user agent saves every portal it has connected
to in ``~/.GlobalProtect/pangpa.xml``:

- ``<LastUrl>`` holds the portal of the last connection;
- one ``<Settings\<portal>>`` section per portal, with the remembered ``<username>``.

Rules:

- **Read-only.** We never write to GlobalProtect's files.
- **Not valid XML** (element names contain a backslash), so it is read with regular expressions,
  not ``xml.etree``.
- **Fail soft.** A missing, unreadable, oversized or changed file gives an empty list, never an
  exception: the format is undocumented and may change between client versions.
"""

import logging
from pathlib import Path
from xml.sax.saxutils import unescape

from pardus_gp.models import KnownPortal
from pardus_gp.utils import (
    GP_AGENT_SETTINGS_MAX_BYTES,
    GP_AGENT_SETTINGS_NAME,
    GP_LAST_PORTAL_PATTERN,
    GP_PORTAL_SECTION_PATTERN,
    GP_PORTAL_USERNAME_PATTERN,
    GP_USER_DIR_NAME,
    LOGGER_NAME,
    Checker,
)

logger = logging.getLogger(LOGGER_NAME)


def default_settings_path() -> Path:
    """Return the path of the current user's GlobalProtect agent settings file."""
    return Path.home() / GP_USER_DIR_NAME / GP_AGENT_SETTINGS_NAME


def parse_known_portals(text: str) -> tuple[KnownPortal, ...]:
    """Read the remembered portals from the text of ``pangpa.xml``.

    The last-used portal comes first, then the others in file order. Entries that do not look like
    a host name are skipped. Never raises.
    """
    last_match = GP_LAST_PORTAL_PATTERN.search(text)
    last = unescape(last_match.group(1)) if last_match else ""
    found: dict[str, str | None] = {}
    for section in GP_PORTAL_SECTION_PATTERN.finditer(text):
        address = unescape(section["portal"])
        if not Checker.is_host(address) or address in found:
            continue
        username_match = GP_PORTAL_USERNAME_PATTERN.search(section["body"])
        username = unescape(username_match.group(1)) if username_match else ""
        found[address] = username or None
    if Checker.is_host(last) and last not in found:
        found = {last: None, **found}
    portals = [
        KnownPortal(address=address, username=username, is_last_used=address == last)
        for address, username in found.items()
    ]
    portals.sort(key=lambda portal: not portal.is_last_used)  # stable: keeps file order
    return tuple(portals)


def read_known_portals(path: Path | None = None) -> tuple[KnownPortal, ...]:
    """Return the portals GlobalProtect remembers for the current user (see `parse_known_portals`).

    Args:
        path: the settings file; by default ``~/.GlobalProtect/pangpa.xml``.

    Never raises: problems are logged and give an empty tuple.

    """
    path = default_settings_path() if path is None else path
    try:
        if path.stat().st_size > GP_AGENT_SETTINGS_MAX_BYTES:
            logger.warning("known portals: %s is too large, ignored", path)
            return ()
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        logger.debug("known portals: cannot read %s: %s", path, error)
        return ()
    portals = parse_known_portals(text)
    logger.debug("known portals: %d found in %s", len(portals), path)
    return portals
