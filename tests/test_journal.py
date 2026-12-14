# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.journal (logging to the systemd journal, #25)."""

import io
import logging
import os
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from fakes import FakeRunner, ScriptedInteractiveRunner
from pardus_gp.auth import UsernameAuth
from pardus_gp.cli import main
from pardus_gp.client import GlobalProtect
from pardus_gp.journal import journal_handler, level_number, log_to_journal
from pardus_gp.settings import Settings, save_settings

LOGGER = logging.getLogger("pardus_gp")


@pytest.fixture
def journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    """A stand-in for the journal's syslog socket; also made the default one."""
    path = tmp_path / "log"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(str(path))
    server.settimeout(2)
    monkeypatch.setattr("pardus_gp.journal.JOURNAL_SOCKET", path)
    yield server
    server.close()


def received(server: socket.socket) -> list[str]:
    """Return every message waiting on `server`."""
    messages = []
    server.setblocking(False)
    try:
        while True:
            messages.append(server.recv(65536).decode())
    except BlockingIOError:
        pass
    return messages


@pytest.mark.parametrize(
    ("name", "level"),
    [("warning", logging.WARNING), ("info", logging.INFO), ("debug", logging.DEBUG)],
)
def test_level_number(name: str, level: int) -> None:
    assert level_number(name) == level


@pytest.mark.parametrize("name", ["WARNING", "error", ""])
def test_bad_level(name: str) -> None:
    with pytest.raises(ValueError, match="Not a log level"):
        level_number(name)


def test_no_journal(tmp_path: Path) -> None:
    assert journal_handler(tmp_path / "none") is None
    assert journal_handler() is None  # tests point the default at a missing socket


def test_not_a_socket(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("")
    assert journal_handler(path) is None


class TestToJournal:
    def test_tagged_messages(self, journal: socket.socket) -> None:
        with log_to_journal("info"):
            logging.getLogger("pardus_gp.cli").info("hello %s", "world")
            LOGGER.debug("not at info")
        messages = received(journal)
        assert len(messages) == 1
        # <14> = facility user (1) * 8 + priority info (6)
        assert messages[0] == f"<14>pardus-gp[{os.getpid()}]: pardus_gp.cli: hello world\x00"

    def test_warning_priority(self, journal: socket.socket) -> None:
        with log_to_journal("warning"):
            LOGGER.info("not at warning")
            LOGGER.warning("careful")
        assert [m[:4] for m in received(journal)] == ["<12>"]

    def test_restores_the_logger(self, journal: socket.socket) -> None:
        before = (LOGGER.level, LOGGER.propagate, list(LOGGER.handlers))
        with log_to_journal("debug") as handler:
            assert handler in LOGGER.handlers
            assert LOGGER.propagate is False
        assert (LOGGER.level, LOGGER.propagate, list(LOGGER.handlers)) == before

    def test_restores_after_an_error(self, journal: socket.socket) -> None:
        before = list(LOGGER.handlers)
        with pytest.raises(RuntimeError), log_to_journal("info"):
            raise RuntimeError
        assert LOGGER.handlers == before

    def test_bad_level(self) -> None:
        with pytest.raises(ValueError), log_to_journal("loud"):
            pass


class TestWithoutJournal:
    def test_fallback_stream(self) -> None:
        stream = io.StringIO()
        with log_to_journal("debug", fallback=stream, fallback_level="info"):
            LOGGER.info("shown")
            LOGGER.debug("hidden")
        assert stream.getvalue() == "pardus-gp: INFO: pardus_gp: shown\n"

    def test_fallback_level_defaults_to_level(self) -> None:
        stream = io.StringIO()
        with log_to_journal("debug", fallback=stream):
            LOGGER.debug("shown")
        assert "shown" in stream.getvalue()

    def test_silent_without_fallback(self, capsys: pytest.CaptureFixture[str]) -> None:
        with log_to_journal("info") as handler:
            LOGGER.warning("nobody hears this")
        assert isinstance(handler, logging.NullHandler)
        assert capsys.readouterr().err == ""


class TestCli:
    def client(self) -> GlobalProtect:
        return GlobalProtect(
            FakeRunner({"show --status": "GlobalProtect status: Disconnected\n"}),
            interactive_runner=ScriptedInteractiveRunner([]),
        )

    def test_journal(self, journal: socket.socket, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["--log-level", "debug", "status"], client=self.client()) == 0
        text = "".join(received(journal))
        assert "pardus_gp.cli: command: status" in text
        assert "pardus_gp: status: disconnected" in text
        assert capsys.readouterr().err == ""

    def test_level_from_settings(
        self, journal: socket.socket, capsys: pytest.CaptureFixture[str]
    ) -> None:
        save_settings(Settings(log_level="debug"))
        main(["status"], client=self.client())
        assert "command: status" in "".join(received(journal))

    def test_default_level_is_info(self, journal: socket.socket) -> None:
        main(["status"], client=self.client())
        assert received(journal) == []  # only debug lines for a status

    def test_stderr_when_asked_without_journal(self, capsys: pytest.CaptureFixture[str]) -> None:
        main(["--log-level", "debug", "status"], client=self.client())
        assert "pardus-gp: DEBUG: pardus_gp.cli: command: status" in capsys.readouterr().err

    def test_quiet_without_journal(self, capsys: pytest.CaptureFixture[str]) -> None:
        main(["-m", "status"], client=GlobalProtect(FakeRunner({}, default="")))
        assert capsys.readouterr().err == ""

    def test_failure_is_logged(self, journal: socket.socket) -> None:
        main(["status"], client=GlobalProtect(FakeRunner({}, default="Cannot parse your input.")))
        assert any("status failed: command_unavailable" in m for m in received(journal))

    def test_bad_log_level(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["--log-level", "loud", "status"]) == 2
        assert "--log-level" in capsys.readouterr().err


def test_secrets_are_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = GlobalProtect(
        FakeRunner({"help": "  connect --portal <gp-portal>\n  disconnect\n"}),
        interactive_runner=ScriptedInteractiveRunner(
            ["username: ", "Password: ", "OTP: "], "\nConnecting...\nConnected\n"
        ),
    )
    with caplog.at_level(logging.DEBUG, logger="pardus_gp"):
        client.connect(
            "vpn.example.com",
            auth=UsernameAuth("ali", "pw-SECRET"),
            on_challenge=lambda challenge: "OTP-123456",
        )
    assert "connected to vpn.example.com" in caplog.text
    assert "pw-SECRET" not in caplog.text
    assert "OTP-123456" not in caplog.text
