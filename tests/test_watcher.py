# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.watcher (StatusWatcher, #36), with a fake client, clock and stat."""

import os
import threading
from pathlib import Path

import pytest

from pardus_gp.errors import GPBusy, GPCommandFailed, GPOtherUser
from pardus_gp.models import ConnectionState, Status
from pardus_gp.watcher import StatusWatcher

LOG = Path("/fake/pan_gp_event.log")
DISCONNECTED = Status(ConnectionState.DISCONNECTED, "Disconnected")
CONNECTING = Status(ConnectionState.CONNECTING, "Discovering network...")
CONNECTED = Status(ConnectionState.CONNECTED, "Connected")
OTHER_USER = GPOtherUser("show --status", 0, "", "GlobalProtect is running for user ali.", "ali")


class FakeClient:
    """Returns the statuses in `answers` in turn (the last repeats); an exception is raised."""

    def __init__(self, *answers: Status | Exception) -> None:
        self.answers = list(answers)
        self.polls = 0

    def status(self) -> Status:
        self.polls += 1
        answer = self.answers[min(self.polls, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class FakeLog:
    """A stand-in for ``os.stat`` of the event log; `touch` changes it, `missing` removes it."""

    def __init__(self) -> None:
        self.size = 10
        self.missing = False
        self.looks = 0

    def touch(self) -> None:
        self.size += 1

    def __call__(self, path: Path) -> os.stat_result:
        assert path == LOG
        self.looks += 1
        if self.missing:
            raise FileNotFoundError(path)
        return os.stat_result((0o644, 1, 0, 1, 0, 0, self.size, 0, 0, 0))


Changes = list[tuple[Status | None, Status]]


def make(
    client: FakeClient, **kwargs: object
) -> tuple[StatusWatcher, Clock, FakeLog, Changes, list[Exception]]:
    clock, log = Clock(), FakeLog()
    changes: Changes = []
    errors: list[Exception] = []
    kwargs.setdefault("event_log", LOG)
    watcher = StatusWatcher(
        client,  # type: ignore[arg-type]
        lambda old, new: changes.append((old, new)),
        on_error=errors.append,
        clock=clock,
        stat=log,
        **kwargs,  # type: ignore[arg-type]
    )
    return watcher, clock, log, changes, errors


class TestCheck:
    def test_first_poll_reports(self) -> None:
        client = FakeClient(DISCONNECTED)
        watcher, _clock, _log, changes, _errors = make(client)
        assert watcher.status is None
        assert watcher.check() == 1.0  # next look at the log
        assert changes == [(None, DISCONNECTED)]
        assert watcher.status == DISCONNECTED

    def test_same_state_is_not_reported(self) -> None:
        client = FakeClient(DISCONNECTED, Status(ConnectionState.DISCONNECTED, "OnDemand mode."))
        watcher, clock, _log, changes, _errors = make(client)
        watcher.check()
        clock.now += 10
        watcher.check()
        assert client.polls == 2
        assert len(changes) == 1
        assert watcher.status is not None
        assert watcher.status.text == "OnDemand mode."

    def test_slow_and_fast_intervals(self) -> None:
        client = FakeClient(DISCONNECTED, CONNECTING, CONNECTED)
        watcher, clock, _log, changes, _errors = make(client, event_log=None)
        assert watcher.check() == 10.0
        clock.now += 9.9
        assert watcher.check() == pytest.approx(0.1)
        assert client.polls == 1
        clock.now += 0.1
        assert watcher.check() == 1.5  # connecting: fast
        clock.now += 1.5
        assert watcher.check() == 10.0  # connected: slow again
        assert [new.state for _old, new in changes] == [
            ConnectionState.DISCONNECTED,
            ConnectionState.CONNECTING,
            ConnectionState.CONNECTED,
        ]
        assert changes[2][0] == CONNECTING

    def test_doorbell(self) -> None:
        client = FakeClient(DISCONNECTED, CONNECTED)
        watcher, clock, log, changes, _errors = make(client)
        watcher.check()
        clock.now += 1
        watcher.check()  # log unchanged: no poll
        assert client.polls == 1
        log.touch()
        clock.now += 0.5
        watcher.check()  # not time to look yet
        assert client.polls == 1
        clock.now += 0.5
        watcher.check()
        assert client.polls == 2
        assert changes[-1] == (DISCONNECTED, CONNECTED)

    def test_missing_log(self) -> None:
        client = FakeClient(DISCONNECTED)
        watcher, clock, log, _changes, _errors = make(client)
        log.missing = True
        watcher.check()
        for _step in range(5):
            clock.now += 1
            watcher.check()
        assert client.polls == 1
        log.missing = False  # appearing is a change too
        clock.now += 1
        watcher.check()
        assert client.polls == 2

    def test_poll_now(self) -> None:
        client = FakeClient(DISCONNECTED, CONNECTING)
        watcher, _clock, _log, changes, _errors = make(client)
        watcher.check()
        watcher.poll_now()
        watcher.check()
        assert client.polls == 2
        assert changes[-1][1] == CONNECTING

    def test_errors_are_reported_and_polling_goes_on(self) -> None:
        failure = GPCommandFailed("show --status", 1, "")
        client = FakeClient(failure, OSError("gone"), CONNECTED)
        watcher, clock, _log, changes, errors = make(client)
        assert watcher.check() == 1.0
        clock.now += 10
        watcher.check()
        clock.now += 10
        watcher.check()
        assert errors[0] is failure
        assert isinstance(errors[1], OSError)
        assert changes == [(None, CONNECTED)]

    def test_good_poll_after_error_is_reported(self) -> None:
        # The state did not change, but the frontend showed the error and must put it back (#40).
        client = FakeClient(DISCONNECTED, OSError("gone"), DISCONNECTED, DISCONNECTED)
        watcher, clock, _log, changes, errors = make(client, event_log=None)
        for _step in range(4):
            watcher.check()
            clock.now += 10
        assert len(errors) == 1
        assert changes == [(None, DISCONNECTED), (DISCONNECTED, DISCONNECTED)]

    def test_busy_is_not_an_error(self) -> None:
        busy = GPBusy("show --status", 1, "", "Unable to establish …")
        client = FakeClient(DISCONNECTED, busy, busy, CONNECTED)
        refusals: list[GPBusy] = []
        watcher, clock, _log, changes, errors = make(
            client, event_log=None, on_busy=refusals.append
        )
        assert watcher.check() == 10.0
        clock.now += 10
        assert watcher.check() == 1.5  # busy: poll often to see it end
        clock.now += 1.5
        watcher.check()
        clock.now += 1.5
        assert watcher.check() == 10.0
        assert errors == []
        assert refusals == [busy, busy]
        assert watcher.status == CONNECTED
        assert changes == [(None, DISCONNECTED), (DISCONNECTED, CONNECTED)]

    def test_busy_then_same_state_is_reported(self) -> None:
        busy = GPBusy("show --status", 1, "", "Unable to establish …")
        client = FakeClient(DISCONNECTED, busy, DISCONNECTED, DISCONNECTED)
        watcher, clock, _log, changes, _errors = make(client, event_log=None)
        for _step in range(4):
            watcher.check()
            clock.now += 10
        assert changes == [(None, DISCONNECTED), (DISCONNECTED, DISCONNECTED)]

    def test_other_user(self, caplog: pytest.LogCaptureFixture) -> None:
        # GlobalProtect runs for another user (#62): its own handler, slow polls, logged once.
        caplog.set_level("INFO", logger="pardus_gp")
        refused = OTHER_USER
        client = FakeClient(CONNECTING, refused, refused, DISCONNECTED)
        others: list[GPOtherUser] = []
        watcher, clock, _log, changes, errors = make(
            client, event_log=None, on_other_user=others.append
        )
        assert watcher.check() == 1.5  # connecting: fast
        clock.now += 1.5
        assert watcher.check() == 10.0  # lasts until ali logs out: slow
        clock.now += 10
        watcher.check()
        clock.now += 10
        watcher.check()
        assert others == [refused, refused]
        assert errors == []
        assert caplog.text.count("another user") == 1
        assert changes == [(None, CONNECTING), (CONNECTING, DISCONNECTED)]

    def test_other_user_then_same_state_is_reported(self) -> None:
        refused = OTHER_USER
        client = FakeClient(DISCONNECTED, refused, DISCONNECTED)
        watcher, clock, _log, changes, _errors = make(client, event_log=None, on_other_user=print)
        for _step in range(3):
            watcher.check()
            clock.now += 10
        assert changes == [(None, DISCONNECTED), (DISCONNECTED, DISCONNECTED)]

    def test_other_user_without_its_handler_is_an_error(self) -> None:
        refused = OTHER_USER
        watcher, _clock, _log, _changes, errors = make(FakeClient(refused), event_log=None)
        watcher.check()
        assert errors == [refused]

    def test_errors_without_handler(self) -> None:
        client = FakeClient(OSError("gone"))
        watcher = StatusWatcher(client, lambda old, new: None, event_log=None)  # type: ignore[arg-type]
        watcher.check()
        assert watcher.status is None

    def test_failing_handler_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        def broken(old: Status | None, new: Status) -> None:
            raise RuntimeError("bug in the UI")

        watcher = StatusWatcher(FakeClient(CONNECTED), broken, event_log=None)  # type: ignore[arg-type]
        watcher.check()
        assert watcher.status == CONNECTED
        assert "handler failed" in caplog.text

    def test_no_event_log(self) -> None:
        watcher, _clock, log, _changes, _errors = make(FakeClient(DISCONNECTED), event_log=None)
        assert watcher.check() == 10.0
        assert watcher._doorbell_rang() is False
        assert log.looks == 0

    @pytest.mark.parametrize("name", ["fast_interval", "slow_interval", "doorbell_interval"])
    @pytest.mark.parametrize("value", [0, -1, float("nan"), "1"])
    def test_bad_interval(self, name: str, value: object) -> None:
        with pytest.raises(ValueError, match="positive"):
            make(FakeClient(DISCONNECTED), **{name: value})


class TestThread:
    def test_start_poll_now_stop(self) -> None:
        seen = threading.Event()
        changes: Changes = []
        client = FakeClient(DISCONNECTED, CONNECTED)

        def on_change(old: Status | None, new: Status) -> None:
            changes.append((old, new))
            seen.set()

        with StatusWatcher(
            client,  # type: ignore[arg-type]
            on_change,
            event_log=None,
            slow_interval=3600,
        ) as watcher:
            assert seen.wait(5)
            alive = watcher.running  # a local, so mypy does not narrow the property
            assert alive
            with pytest.raises(RuntimeError, match="already running"):
                watcher.start()
            seen.clear()
            watcher.poll_now()
            assert seen.wait(5)
        assert not watcher.running
        assert [new for _old, new in changes] == [DISCONNECTED, CONNECTED]

    def test_stop_before_start(self) -> None:
        watcher = StatusWatcher(FakeClient(DISCONNECTED), lambda old, new: None)  # type: ignore[arg-type]
        watcher.stop()
        assert not watcher.running

    def test_default_event_log(self) -> None:
        watcher = StatusWatcher(FakeClient(DISCONNECTED), lambda old, new: None)  # type: ignore[arg-type]
        assert watcher.event_log == Path("/opt/paloaltonetworks/globalprotect/pan_gp_event.log")
