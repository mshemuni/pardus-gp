# SPDX-License-Identifier: GPL-3.0-or-later
"""Send Pardus GP Client's log to the systemd journal (todo.md §3, #25).

The library itself only writes to ``logging.getLogger("pardus_gp")`` and never adds handlers;
programs that import it keep control of their own logging. The CLI, TUI and GUI call
`log_to_journal` once::

    with log_to_journal("info"):
        ...                                 # journalctl --user -t pardus-gp -f

Messages go through the journal's syslog socket (``/dev/log``) with the tag ``pardus-gp``; journald
stores, rotates and limits them, so there is no log file of our own. Log text is English. Passwords,
passphrases, MFA codes and prompt answers are never logged.
"""

import logging
import os
import socket as _socket
from collections.abc import Iterator
from contextlib import closing, contextmanager
from logging.handlers import SysLogHandler
from pathlib import Path
from typing import TextIO

from pardus_gp.i18n import _
from pardus_gp.utils import (
    JOURNAL_FORMAT,
    JOURNAL_IDENT,
    JOURNAL_SOCKET,
    LOG_LEVELS,
    LOGGER_NAME,
    STDERR_LOG_FORMAT,
)


def level_number(name: str) -> int:
    """Return the `logging` level for one of `LOG_LEVELS` (``"warning"``, ``"info"``, ``"debug"``).

    Raises:
        ValueError: `name` is not one of them.

    """
    if name not in LOG_LEVELS:
        raise ValueError(
            _("Not a log level: {name!r} (choose from {choices})").format(
                name=name, choices=", ".join(LOG_LEVELS)
            )
        )
    return logging.getLevelNamesMapping()[name.upper()]


def journal_handler(socket: Path | None = None) -> logging.Handler | None:
    """Return a handler that writes to the journal, or None if its socket is not there.

    `socket` is the journal's syslog socket, ``/dev/log`` by default. Since Python 3.11
    `SysLogHandler` no longer fails when it cannot connect (it complains on every message
    instead), so the socket is tried here first.
    """
    address = str(JOURNAL_SOCKET if socket is None else socket)
    try:
        with closing(_socket.socket(_socket.AF_UNIX, _socket.SOCK_DGRAM)) as probe:
            probe.connect(address)
    except OSError:
        return None
    handler = SysLogHandler(address=address)
    handler.ident = JOURNAL_IDENT.format(pid=os.getpid())
    handler.setFormatter(logging.Formatter(JOURNAL_FORMAT))
    return handler


@contextmanager
def log_to_journal(
    level: str,
    *,
    fallback: TextIO | None = None,
    fallback_level: str | None = None,
    socket: Path | None = None,
) -> Iterator[logging.Handler]:
    """Log the ``pardus_gp`` logger at `level` to the journal while the block runs.

    Without a journal (no `socket`, e.g. in a container), messages go to `fallback` at
    `fallback_level` (default `level`) instead, or nowhere if `fallback` is None (not even to
    Python's last-resort stderr output). The logger's level, handlers and propagation are restored
    afterwards. Yields the handler in use.

    Raises:
        ValueError: `level` or `fallback_level` is not one of `LOG_LEVELS`.

    """
    number = level_number(level)
    handler = journal_handler(socket)
    if handler is None and fallback is not None:
        handler = logging.StreamHandler(fallback)
        handler.setFormatter(logging.Formatter(STDERR_LOG_FORMAT))
        handler.setLevel(level_number(fallback_level or level))
    if handler is None:
        handler = logging.NullHandler()
    logger = logging.getLogger(LOGGER_NAME)
    saved = (logger.level, logger.propagate)
    logger.setLevel(number)
    logger.addHandler(handler)
    logger.propagate = False
    try:
        yield handler
    finally:
        logger.setLevel(saved[0])
        logger.propagate = saved[1]
        logger.removeHandler(handler)
        handler.close()
