# SPDX-License-Identifier: GPL-3.0-or-later
"""Notice when the VPN connection changes: `StatusWatcher` (todo.md §3, #36).

The source of truth is ``show --status``. It is polled every few seconds: often while the state
is changing (connecting, disconnecting), rarely while it is settled. The client's event log is a
doorbell: when its size or time changes, the status is polled at once. Its text is never read.

Example::

    from pardus_gp import GlobalProtect, StatusWatcher

    def changed(old, new):                  # runs in the watcher's thread
        print("now", new.state.value)

    with StatusWatcher(GlobalProtect(), changed) as watcher:
        ...                                 # watcher.poll_now() after our own actions
"""

import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPBusy, GPError, GPOtherUser
from pardus_gp.i18n import _
from pardus_gp.models import ConnectionState, Status
from pardus_gp.utils import (
    GP_EVENT_LOG,
    LOGGER_NAME,
    WATCH_DOORBELL_INTERVAL,
    WATCH_FAST_INTERVAL,
    WATCH_SLOW_INTERVAL,
    Checker,
)

logger = logging.getLogger(LOGGER_NAME)

type ChangeHandler = Callable[[Status | None, Status], None]
type ErrorHandler = Callable[[Exception], None]
type BusyHandler = Callable[[GPBusy], None]
type OtherUserHandler = Callable[[GPOtherUser], None]
type Stat = Callable[[Path], os.stat_result]

# States that change soon by themselves, so they are polled often.
CHANGING_STATES = frozenset(
    {ConnectionState.CONNECTING, ConnectionState.DISCONNECTING, ConnectionState.UNKNOWN}
)


class StatusWatcher:
    """Polls the connection status in a thread and reports changes.

    `on_change(old, new)` is called with the previous `Status` (None the first time) and the new
    one whenever the `ConnectionState` differs, and also for the first good poll after a failed or
    busy one, even with the same state (#40), so a frontend can put its status back. Notify the
    user only when ``old.state`` differs from ``new.state``.

    `on_error(error)` gets a `GPError` or `OSError` from a poll; the watcher keeps going.
    `on_busy(error)` gets the `GPBusy` of a poll refused because another ``globalprotect`` command
    runs (#41), e.g. a ``connect`` waiting for an OTP; that is not an error, so `on_error` is not
    called, and the watcher polls often until the client answers again.
    `on_other_user(error)` gets the `GPOtherUser` of a poll refused because GlobalProtect runs for
    another user (#62). That lasts until they log out, so polls stay slow; without this handler
    `on_error` gets it.

    All handlers run in the watcher's thread: a GUI or TUI hands the result to its own thread
    (``GLib.idle_add``, Textual ``call_from_thread``). An exception raised by a handler is logged
    and does not stop the watcher.

    `check` does one round of work and returns how long to wait; tests call it directly with a
    fake `clock` and `stat`, without starting the thread.
    """

    def __init__(
        self,
        client: GlobalProtect,
        on_change: ChangeHandler,
        *,
        on_error: ErrorHandler | None = None,
        on_busy: BusyHandler | None = None,
        on_other_user: OtherUserHandler | None = None,
        fast_interval: float = WATCH_FAST_INTERVAL,
        slow_interval: float = WATCH_SLOW_INTERVAL,
        doorbell_interval: float = WATCH_DOORBELL_INTERVAL,
        event_log: Path | None = GP_EVENT_LOG,
        clock: Callable[[], float] = time.monotonic,
        stat: Stat = os.stat,
    ) -> None:
        """Watch `client`; nothing runs until `start`.

        Args:
            client: the client whose ``show --status`` is polled.
            on_change: called as ``on_change(old, new)`` when the state changes.
            on_error: called with an error from a poll; by default it is only logged.
            on_busy: called with `GPBusy` when another ``globalprotect`` command runs.
            on_other_user: called with `GPOtherUser` when GlobalProtect runs for another user;
                by default `on_error` is.
            fast_interval: seconds between polls while connecting or disconnecting.
            slow_interval: seconds between polls while connected or disconnected.
            doorbell_interval: seconds between looks at `event_log`.
            event_log: the client's event log; None to poll only.
            clock: monotonic seconds (for tests).
            stat: ``os.stat`` (for tests).

        Raises:
            ValueError: an interval is not a positive number.

        """
        for value in (fast_interval, slow_interval, doorbell_interval):
            if not Checker.is_positive_number(value):
                raise ValueError(
                    _("Interval must be a positive number, got {value!r}").format(value=value)
                )
        self.client = client
        self.on_change = on_change
        self.on_error = on_error
        self.on_busy = on_busy
        self.on_other_user = on_other_user
        self.fast_interval = fast_interval
        self.slow_interval = slow_interval
        self.doorbell_interval = doorbell_interval
        self.event_log = event_log
        self._clock = clock
        self._stat = stat
        self._status: Status | None = None
        self._stale = False  # the last poll failed or was refused: report the next good one
        self._busy = False  # the last poll was refused because another command runs
        self._other_user: str | None = None  # GlobalProtect runs for this user, not ours (#62)
        self._next_poll = clock()  # the first check polls at once
        self._next_look = clock()
        self._log_mark: tuple[int, int, int] | None = None
        self._log_seen = False
        self._wake = threading.Event()
        self._poll_requested = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ public

    @property
    def status(self) -> Status | None:
        """Return the last status read, or None before the first successful poll."""
        return self._status

    @property
    def running(self) -> bool:
        """Return True while the watcher's thread runs."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the watcher's thread (a daemon thread); the first poll happens at once.

        Raises:
            RuntimeError: it is already running.

        """
        if self.running:
            raise RuntimeError(_("The status watcher is already running"))
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, name="pardus-gp-watcher", daemon=True)
        self._thread.start()
        logger.debug("status watcher started")

    def stop(self, timeout: float | None = None) -> None:
        """Stop the thread; wait up to `timeout` seconds for a poll in progress to end."""
        self._stopping.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
        logger.debug("status watcher stopped")

    def poll_now(self) -> None:
        """Poll as soon as possible, e.g. after our own ``connect`` or ``disconnect``."""
        self._poll_requested.set()
        self._wake.set()

    def check(self) -> float:
        """Poll if it is due, the doorbell rang or `poll_now` asked; return seconds to wait."""
        now = self._clock()
        due = now >= self._next_poll or self._poll_requested.is_set()
        if self.event_log is not None and now >= self._next_look:
            self._next_look = now + self.doorbell_interval
            due = self._doorbell_rang() or due
        if due:
            self._poll_requested.clear()
            self._poll()
            now = self._clock()
            self._next_poll = now + self._interval()
        until_look = self._next_look - now if self.event_log is not None else float("inf")
        return max(0.0, min(self._next_poll - now, until_look))

    def __enter__(self) -> "StatusWatcher":
        """Start watching."""
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Stop watching."""
        self.stop()

    # ------------------------------------------------------------ inside

    def _run(self) -> None:
        """Thread body: check, then sleep until the next check or a wake-up."""
        while not self._stopping.is_set():
            wait = self.check()
            self._wake.wait(wait)
            self._wake.clear()

    def _interval(self) -> float:
        """Return the polling interval for the state seen last."""
        if self._other_user is not None:  # lasts until the other user logs out (#62)
            return self.slow_interval
        if self._busy or (self._status is not None and self._status.state in CHANGING_STATES):
            return self.fast_interval
        return self.slow_interval

    def _doorbell_rang(self) -> bool:
        """Return True if the event log changed since the last look (not on the first look)."""
        if self.event_log is None:
            return False
        try:
            info = self._stat(self.event_log)
            mark: tuple[int, int, int] | None = (info.st_mtime_ns, info.st_size, info.st_ino)
        except OSError:
            mark = None  # missing or unreadable: polling alone
        rang = self._log_seen and mark is not None and mark != self._log_mark
        self._log_mark = mark
        self._log_seen = True
        if rang:
            logger.debug("event log changed; polling now")
        return rang

    def _poll(self) -> None:
        """Read the status and report a change, a refusal (busy, another user) or an error."""
        try:
            new = self.client.status()
        except GPBusy as error:
            logger.debug("status poll refused: another globalprotect command runs")
            self._stale = self._busy = True
            self._other_user = None
            self._call(self.on_busy, error)
            return
        except GPOtherUser as error:
            if error.user != self._other_user:  # once, not on every poll while it lasts
                logger.info("status poll refused: GlobalProtect runs for another user")
            self._stale, self._busy, self._other_user = True, False, error.user
            handler = self.on_other_user if self.on_other_user is not None else self.on_error
            self._call(handler, error)
            return
        except (GPError, OSError) as error:
            logger.warning("status poll failed: %s", getattr(error, "code", type(error).__name__))
            self._stale, self._busy, self._other_user = True, False, None
            self._call(self.on_error, error)
            return
        old = self._status
        stale, self._stale, self._busy, self._other_user = self._stale, False, False, None
        self._status = new
        if old is None or old.state is not new.state or stale:
            logger.info(
                "state: %s -> %s", "none" if old is None else old.state.value, new.state.value
            )
            self._call(self.on_change, old, new)

    @staticmethod
    def _call(handler: Callable[..., None] | None, *args: object) -> None:
        """Call `handler`; log what it raises instead of stopping the watcher."""
        if handler is None:
            return
        try:
            handler(*args)
        except Exception:
            logger.exception("status watcher handler failed")
