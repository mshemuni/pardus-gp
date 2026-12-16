# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's dark/light preference, for the ``system`` theme (todo.md §13, #39).

Read from the XDG desktop portal (``org.freedesktop.appearance`` / ``color-scheme``) over D-Bus
with PyGObject's Gio, which the keyring and the GUI use too. PyGObject is optional: without it,
without a session bus or without a portal there is no preference, and the frontends use light.
Nothing here raises.

Example::

    from pardus_gp.appearance import ColorSchemeMonitor, desktop_color_scheme, resolve_theme

    theme = resolve_theme("system", desktop_color_scheme())   # "dark" or "light"
    monitor = ColorSchemeMonitor(lambda scheme: print(resolve_theme("system", scheme)))
    monitor.start()   # follows the desktop until monitor.stop()
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

from pardus_gp.utils import (
    APPEARANCE_NAMESPACE,
    APPEARANCE_STOP_TIMEOUT,
    COLOR_SCHEME_KEY,
    COLOR_SCHEMES,
    LOGGER_NAME,
    PORTAL_BUS_NAME,
    PORTAL_CHANGED_SIGNAL,
    PORTAL_OBJECT_PATH,
    PORTAL_READ_METHODS,
    PORTAL_SETTINGS_INTERFACE,
    PORTAL_TIMEOUT_MS,
    SETTING_SYSTEM,
    THEME_LIGHT,
    THEMES,
)

logger = logging.getLogger(LOGGER_NAME)


def _gio() -> tuple[Any, Any] | None:
    """Return the ``(Gio, GLib)`` modules, or None without PyGObject."""
    try:
        from gi.repository import Gio, GLib
    except ImportError as error:
        logger.debug("no PyGObject, no desktop color scheme: %s", error)
        return None
    return Gio, GLib


def scheme_name(value: object) -> str | None:
    """Return ``"dark"`` or ``"light"`` for a ``color-scheme`` value, None for no preference."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return COLOR_SCHEMES.get(value)


def desktop_color_scheme() -> str | None:
    """Return the desktop's preference, ``"dark"`` or ``"light"``; None if there is none.

    None also when PyGObject, the session bus or the portal is missing (logged at debug level).
    """
    modules = _gio()
    if modules is None:
        return None
    gio, glib = modules
    try:
        bus = gio.bus_get_sync(gio.BusType.SESSION, None)
    except glib.Error as error:
        logger.debug("no session bus, no desktop color scheme: %s", error)
        return None
    for method in PORTAL_READ_METHODS:
        try:
            reply = bus.call_sync(
                PORTAL_BUS_NAME,
                PORTAL_OBJECT_PATH,
                PORTAL_SETTINGS_INTERFACE,
                method,
                glib.Variant("(ss)", (APPEARANCE_NAMESPACE, COLOR_SCHEME_KEY)),
                None,
                gio.DBusCallFlags.NONE,
                PORTAL_TIMEOUT_MS,
                None,
            )
        except glib.Error as error:
            logger.debug("portal %s failed: %s", method, error)
            continue
        # `unpack` opens nested variants too, so ReadOne's `(v)` and Read's `(v(v))` both give
        # the number.
        return scheme_name(reply.unpack()[0])
    return None


def resolve_theme(setting: str, desktop: str | None) -> str:
    """Return the theme to show, ``"dark"`` or ``"light"``.

    `setting` is a `[ui] theme` value (or ``--theme``); ``system`` takes the desktop's preference
    `desktop`, and light when there is none. An unknown value is treated as ``system``.
    """
    if setting in THEMES and setting != SETTING_SYSTEM:
        return setting
    return desktop or THEME_LIGHT


class ColorSchemeMonitor:
    """Calls `on_change` when the desktop's preference changes, from its own thread.

    It runs a GLib main loop in a daemon thread and listens to the portal's ``SettingChanged``
    signal. `on_change` gets ``"dark"``, ``"light"`` or None (no preference) and must hand the
    value over to its own thread (e.g. Textual's ``post_message``). Without PyGObject or a
    session bus, `start` returns False and nothing is watched.
    """

    def __init__(self, on_change: Callable[[str | None], None]) -> None:
        """Watch for `on_change`; call `start` to begin."""
        self.on_change = on_change
        self._thread: threading.Thread | None = None
        self._loop: Any = None
        self._context: Any = None
        self._glib: Any = None

    def start(self) -> bool:
        """Start watching; return False if it cannot (no PyGObject or session bus)."""
        if self._thread is not None:
            return True
        modules = _gio()
        if modules is None:
            return False
        gio, glib = modules
        try:
            bus = gio.bus_get_sync(gio.BusType.SESSION, None)
        except glib.Error as error:
            logger.debug("no session bus, not following the desktop color scheme: %s", error)
            return False
        self._glib = glib
        self._context = glib.MainContext.new()
        self._loop = glib.MainLoop.new(self._context, False)
        self._thread = threading.Thread(
            target=self._run, args=(bus, gio), name="pardus-gp-appearance", daemon=True
        )
        self._thread.start()
        return True

    def _run(self, bus: Any, gio: Any) -> None:
        """Subscribe in this thread's own main context and run its loop until `stop`."""
        self._context.push_thread_default()
        try:
            subscription = bus.signal_subscribe(
                PORTAL_BUS_NAME,
                PORTAL_SETTINGS_INTERFACE,
                PORTAL_CHANGED_SIGNAL,
                PORTAL_OBJECT_PATH,
                APPEARANCE_NAMESPACE,
                gio.DBusSignalFlags.NONE,
                self._signal,
            )
            self._loop.run()
            bus.signal_unsubscribe(subscription)
        finally:
            self._context.pop_thread_default()

    def _signal(self, *args: Any) -> None:
        """Handle ``SettingChanged(namespace, key, value)``; other keys are ignored."""
        namespace, key, value = args[-1].unpack()
        if namespace == APPEARANCE_NAMESPACE and key == COLOR_SCHEME_KEY:
            scheme = scheme_name(value)
            logger.debug("desktop color scheme changed: %s", scheme)
            try:
                self.on_change(scheme)
            except Exception:  # a broken callback must not end the loop
                logger.exception("color scheme callback failed")

    def stop(self, timeout: float = APPEARANCE_STOP_TIMEOUT) -> None:
        """Stop watching and wait up to `timeout` seconds for the thread."""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        # Quit from inside the loop: a quit before `run` began would be lost.
        source = self._glib.idle_source_new()
        source.set_callback(lambda *_args: self._loop.quit())
        source.attach(self._context)
        thread.join(timeout)
