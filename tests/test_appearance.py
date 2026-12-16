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
    theme_name_scheme,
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
        self.handlers: dict[str, Callable[..., None]] = {}
        self.subscribed = threading.Event()
        self.unsubscribed: list[int] = []

    def call_sync(self, *args: Any) -> Variant:
        method = args[3]
        self.calls.append(method)
        reply = self.replies.get(method, GLibError("no such method"))
        if isinstance(reply, Exception):
            raise reply
        return Variant("(v)", (reply,))

    def signal_subscribe(self, *args: Any) -> int:
        self.handlers[args[2]] = args[-1]  # by signal name
        if len(self.handlers) == 2:
            self.subscribed.set()
        return len(self.handlers)

    def signal_unsubscribe(self, subscription: int) -> None:
        self.unsubscribed.append(subscription)

    def emit(self, signal: str, group: str, key: str, value: object) -> None:
        params = Variant("(ssv)", (group, key, value))
        self.handlers[signal](None, "sender", "/path", "iface", signal, params)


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
        assert bus.calls == ["ReadOne", "Read", "GetProperty"]

    @pytest.mark.parametrize(
        ("theme", "expected"),
        [("pardus-xfce-dark", "dark"), ("pardus-xfce", "light"), ("", None)],
    )
    def test_xfce(self, monkeypatch: pytest.MonkeyPatch, theme: str, expected: str | None) -> None:
        # XFCE leaves the portal at 0 (#46): its GTK theme decides.
        install(monkeypatch, Bus({"ReadOne": 0, "GetProperty": theme}))
        assert desktop_color_scheme() == expected

    def test_portal_before_xfce(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({"ReadOne": 2, "GetProperty": "pardus-xfce-dark"})
        install(monkeypatch, bus)
        assert desktop_color_scheme() == "light"
        assert bus.calls == ["ReadOne"]


class TestThemeNameScheme:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("pardus-xfce-dark", "dark"),
            ("pardus-xfce-dark-default-hdpi", "dark"),
            ("Adwaita-dark", "dark"),
            ("Arc-Dark", "dark"),
            ("Breeze_Dark", "dark"),
            ("Darkroom", "light"),
            ("pardus-xfce", "light"),
            ("Adwaita", "light"),
            ("  ", None),
            (None, None),
            (3, None),
        ],
    )
    def test_names(self, name: object, expected: str | None) -> None:
        assert theme_name_scheme(name) == expected


class TestColorSchemeMonitor:
    def test_without_pygobject(self) -> None:
        monitor = ColorSchemeMonitor(print)
        assert monitor.start() is False
        monitor.stop()

    def test_no_session_bus(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install(monkeypatch, GLibError("no bus"))
        assert ColorSchemeMonitor(print).start() is False

    def test_follows_changes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({"ReadOne": 1})
        install(monkeypatch, bus)
        seen: list[str | None] = []
        monitor = ColorSchemeMonitor(seen.append)
        assert monitor.start() is True
        assert monitor.start() is True  # once
        assert bus.subscribed.wait(5)
        bus.emit("SettingChanged", "org.freedesktop.appearance", "color-scheme", 1)
        bus.emit("SettingChanged", "org.freedesktop.appearance", "accent-color", (1.0, 0.0, 0.0))
        bus.replies = {"ReadOne": 0}
        bus.emit("SettingChanged", "org.freedesktop.appearance", "color-scheme", 0)
        monitor.stop()
        assert seen == ["dark", None]  # read again on each change; other keys ignored
        assert sorted(bus.unsubscribed) == [1, 2]
        assert Context.pushed == 0
        monitor.stop()  # twice is fine

    def test_follows_xfce(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({"ReadOne": 0, "GetProperty": "pardus-xfce-dark"})
        install(monkeypatch, bus)
        seen: list[str | None] = []
        monitor = ColorSchemeMonitor(seen.append)
        monitor.start()
        assert bus.subscribed.wait(5)
        bus.replies["GetProperty"] = "pardus-xfce"
        bus.emit("PropertyChanged", "xsettings", "/Net/ThemeName", "pardus-xfce")
        bus.emit("PropertyChanged", "xsettings", "/Net/IconThemeName", "x")  # ignored
        bus.replies["GetProperty"] = "pardus-xfce-dark"
        bus.emit("PropertyChanged", "xsettings", "/Net/ThemeName", "pardus-xfce-dark")
        monitor.stop()
        assert seen == ["light", "dark"]

    def test_broken_callback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = Bus({})
        install(monkeypatch, bus)

        def broken(_scheme: str | None) -> None:
            raise RuntimeError("boom")

        monitor = ColorSchemeMonitor(broken)
        monitor.start()
        assert bus.subscribed.wait(5)
        bus.emit(
            "SettingChanged", "org.freedesktop.appearance", "color-scheme", 2
        )  # logged, not raised
        monitor.stop()
        assert sorted(bus.unsubscribed) == [1, 2]
