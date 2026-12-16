# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.appearance, with a fake PyGObject (#39)."""

import sys
import threading
import types
from collections.abc import Callable
from typing import Any

import pytest

from pardus_gp.appearance import (
    ColorSchemeMonitor,
    desktop_color_scheme,
    resolve_theme,
    scheme_name,
)


class GLibError(Exception):
    pass


class Variant:
    def __init__(self, signature: str, value: Any) -> None:
        self.signature = signature
        self.value = value

    def unpack(self) -> Any:
        return self.value


class MainLoop:
    def __init__(self) -> None:
        self.done = threading.Event()

    @classmethod
    def new(cls, _context: object, _running: bool) -> "MainLoop":
        return cls()

    def run(self) -> None:
        self.done.wait(5)

    def quit(self) -> None:
        self.done.set()


class Context:
    pushed = 0

    @classmethod
    def new(cls) -> "Context":
        return cls()

    def push_thread_default(self) -> None:
        Context.pushed += 1

    def pop_thread_default(self) -> None:
        Context.pushed -= 1


class Source:
    def set_callback(self, callback: Callable[..., object]) -> None:
        self.callback = callback

    def attach(self, _context: object) -> None:
        self.callback()  # the loop would run it


class Bus:
    def __init__(self, replies: dict[str, object]) -> None:
        self.replies = replies
        self.calls: list[str] = []
        self.handler: Callable[..., None] | None = None
        self.subscribed = threading.Event()
        self.unsubscribed = False

    def call_sync(self, *args: Any) -> Variant:
        method = args[3]
        self.calls.append(method)
        reply = self.replies.get(method, GLibError("no such method"))
        if isinstance(reply, Exception):
            raise reply
        return Variant("(v)", (reply,))

    def signal_subscribe(self, *args: Any) -> int:
        self.handler = args[-1]
        self.subscribed.set()
        return 7

    def signal_unsubscribe(self, subscription: int) -> None:
        assert subscription == 7
        self.unsubscribed = True

    def emit(self, namespace: str, key: str, value: object) -> None:
        assert self.handler is not None
        self.handler(
            None,
            "sender",
            "/path",
            "iface",
            "SettingChanged",
            Variant("(ssv)", (namespace, key, value)),
        )


def install(monkeypatch: pytest.MonkeyPatch, bus: Bus | Exception) -> None:
    def bus_get_sync(_type: object, _cancellable: object) -> Bus:
        if isinstance(bus, Exception):
            raise bus
        return bus

    gio = types.SimpleNamespace(
        bus_get_sync=bus_get_sync,
        BusType=types.SimpleNamespace(SESSION=1),
        DBusCallFlags=types.SimpleNamespace(NONE=0),
        DBusSignalFlags=types.SimpleNamespace(NONE=0),
    )
    glib = types.SimpleNamespace(
        Error=GLibError,
        Variant=Variant,
        MainContext=Context,
        MainLoop=MainLoop,
        idle_source_new=Source,
    )
    gi = types.ModuleType("gi")
    repository = types.ModuleType("gi.repository")
    repository.Gio = gio  # type: ignore[attr-defined]
    repository.GLib = glib  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)


class TestSchemeName:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(1, "dark"), (2, "light"), (0, None), (5, None), (True, None), ("1", None), (None, None)],
    )
    def test_values(self, value: object, expected: str | None) -> None:
        assert scheme_name(value) == expected


class TestResolveTheme:
    @pytest.mark.parametrize(
        ("setting", "desktop", "expected"),
        [
            ("system", "dark", "dark"),
            ("system", "light", "light"),
            ("system", None, "light"),
            ("light", "dark", "light"),
            ("dark", None, "dark"),
            ("odd", "dark", "dark"),
        ],
    )
    def test_resolve(self, setting: str, desktop: str | None, expected: str) -> None:
        assert resolve_theme(setting, desktop) == expected


class TestDesktopColorScheme:
    def test_without_pygobject(self) -> None:
        assert desktop_color_scheme() is None  # conftest hides gi

    def test_no_session_bus(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install(monkeypatch, GLibError("no bus"))
        assert desktop_color_scheme() is None

    def test_read_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({"ReadOne": 1})
        install(monkeypatch, bus)
        assert desktop_color_scheme() == "dark"
        assert bus.calls == ["ReadOne"]

    def test_old_portal_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({"Read": 2})
        install(monkeypatch, bus)
        assert desktop_color_scheme() == "light"
        assert bus.calls == ["ReadOne", "Read"]

    def test_no_preference(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install(monkeypatch, Bus({"ReadOne": 0}))
        assert desktop_color_scheme() is None

    def test_no_portal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({})
        install(monkeypatch, bus)
        assert desktop_color_scheme() is None
        assert bus.calls == ["ReadOne", "Read"]


class TestColorSchemeMonitor:
    def test_without_pygobject(self) -> None:
        monitor = ColorSchemeMonitor(print)
        assert monitor.start() is False
        monitor.stop()

    def test_no_session_bus(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install(monkeypatch, GLibError("no bus"))
        assert ColorSchemeMonitor(print).start() is False

    def test_follows_changes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({})
        install(monkeypatch, bus)
        seen: list[str | None] = []
        monitor = ColorSchemeMonitor(seen.append)
        assert monitor.start() is True
        assert monitor.start() is True  # once
        assert bus.subscribed.wait(5)
        bus.emit("org.freedesktop.appearance", "color-scheme", 1)
        bus.emit("org.freedesktop.appearance", "accent-color", (1.0, 0.0, 0.0))
        bus.emit("org.freedesktop.appearance", "color-scheme", 0)
        monitor.stop()
        assert seen == ["dark", None]
        assert bus.unsubscribed
        assert Context.pushed == 0
        monitor.stop()  # twice is fine

    def test_broken_callback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({})
        install(monkeypatch, bus)

        def broken(_scheme: str | None) -> None:
            raise RuntimeError("boom")

        monitor = ColorSchemeMonitor(broken)
        monitor.start()
        assert bus.subscribed.wait(5)
        bus.emit("org.freedesktop.appearance", "color-scheme", 2)  # logged, not raised
        monitor.stop()
        assert bus.unsubscribed
