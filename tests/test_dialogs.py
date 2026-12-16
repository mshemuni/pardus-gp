# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.dialogs: asking from worker threads, shared by the TUI and the GUI."""

from collections.abc import Callable
from typing import Any

import pytest

from pardus_gp import dialogs


class TestDialogs:
    class Host:
        def __init__(self, running: bool) -> None:
            self.is_running = running
            self.screens: list[Any] = []

        def call_from_thread(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            return callback(*args, **kwargs)

        def push_screen(self, screen: Any, callback: Callable[[Any], None] | None = None) -> Any:
            self.screens.append(screen)
            return None

    def test_app_gone_gives_none(self) -> None:
        host = self.Host(running=False)
        assert dialogs.wait_for_dialog(host, lambda: "dialog") is None
        assert host.screens == ["dialog"]

    def test_terminal(self) -> None:
        host = self.Host(running=False)
        terminal = dialogs.DialogTerminal(host, lambda message, prompt, secret: (message, prompt))
        assert terminal.available() is False
        terminal.say("Hello")
        assert terminal.ask("Password: ", secret=True) is None
        assert host.screens == [("Hello", "Password:")]

    @pytest.mark.parametrize(
        ("question", "shown"),
        [
            ("Save it? [y/N] ", "Save it?"),
            ("Do you want to continue(y/n)?", "Do you want to continue"),
            ("Plain question?", "Plain question?"),
        ],
    )
    def test_strip_yes_no(self, question: str, shown: str) -> None:
        assert dialogs.strip_yes_no(question) == shown
