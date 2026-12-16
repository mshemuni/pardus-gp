# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's dark/light preference, for the ``system`` theme (todo.md §13, #39).

Read from the XDG desktop portal (``org.freedesktop.appearance`` / ``color-scheme``) over D-Bus
with PyGObject's Gio, which the keyring and the GUI use too. XFCE leaves the portal at "no
preference", so then XFCE's GTK theme name decides (``pardus-xfce-dark`` is dark, #46).
PyGObject is optional: without it, without a session bus or without either source there is no
preference, and the frontends use light.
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
    DARK_THEME_NAME_PATTERN,
    LOGGER_NAME,
    PORTAL_BUS_NAME,
    PORTAL_CHANGED_SIGNAL,
    PORTAL_OBJECT_PATH,
    PORTAL_READ_METHODS,
    PORTAL_SETTINGS_INTERFACE,
    PORTAL_TIMEOUT_MS,
    SETTING_SYSTEM,
    THEME_DARK,
    THEME_LIGHT,
    THEMES,
    XFCONF_BUS_NAME,
    XFCONF_CHANGED_SIGNAL,
    XFCONF_CHANNEL,
    XFCONF_GET_METHOD,
    XFCONF_INTERFACE,
    XFCONF_OBJECT_PATH,
    XFCONF_THEME_PROPERTY,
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


def _session_bus(gio: Any, glib: Any) -> Any:
    """Return the session bus, or None without one."""
    try:
        return gio.bus_get_sync(gio.BusType.SESSION, None)
    except glib.Error as error:
        logger.debug("no session bus, no desktop color scheme: %s", error)
        return None


def _call(bus: Any, gio: Any, glib: Any, target: tuple[str, str, str, str], *args: str) -> Any:
    """Call a D-Bus method with string arguments; return its unpacked first value or None."""
    name, path, interface, method = target
    try:
        reply = bus.call_sync(
            name,
            path,
            interface,
            method,
            glib.Variant(f"({'s' * len(args)})", args),
            None,
            gio.DBusCallFlags.NONE,
            PORTAL_TIMEOUT_MS,
            None,
        )
    except glib.Error as error:
        logger.debug("%s.%s failed: %s", interface, method, error)
        return None
    # `unpack` opens nested variants too: ReadOne's `(v)` and Read's `(v(v))` give the number.
    return reply.unpack()[0]


def _portal_scheme(bus: Any, gio: Any, glib: Any) -> str | None:
    """Return the portal's ``color-scheme`` as dark/light, None for no preference or no portal."""
    for method in PORTAL_READ_METHODS:
        target = (PORTAL_BUS_NAME, PORTAL_OBJECT_PATH, PORTAL_SETTINGS_INTERFACE, method)
        value = _call(bus, gio, glib, target, APPEARANCE_NAMESPACE, COLOR_SCHEME_KEY)
        if value is not None:
            return scheme_name(value)
    return None


def theme_name_scheme(name: object) -> str | None:
    """Return dark or light for a GTK theme name (dark if it has a "dark" part); None if unset."""
    if not isinstance(name, str) or not name.strip():
        return None
    return THEME_DARK if DARK_THEME_NAME_PATTERN.search(name) else THEME_LIGHT


def _xfce_scheme(bus: Any, gio: Any, glib: Any) -> str | None:
    """Return dark or light from XFCE's GTK theme (#46); None outside XFCE."""
    target = (XFCONF_BUS_NAME, XFCONF_OBJECT_PATH, XFCONF_INTERFACE, XFCONF_GET_METHOD)
    return theme_name_scheme(_call(bus, gio, glib, target, XFCONF_CHANNEL, XFCONF_THEME_PROPERTY))


def _scheme_on(bus: Any, gio: Any, glib: Any) -> str | None:
    """Return the portal's preference, else XFCE's theme (XFCE leaves the portal at 0)."""
    return _portal_scheme(bus, gio, glib) or _xfce_scheme(bus, gio, glib)


def desktop_color_scheme() -> str | None:
    """Return the desktop's preference, ``"dark"`` or ``"light"``; None if there is none.

    The portal's ``color-scheme`` first; when it has none (XFCE), the GTK theme XFCE uses. None
    also when PyGObject, the session bus or both are missing (logged at debug level).
    """
    modules = _gio()
    if modules is None:
        return None
    gio, glib = modules
    bus = _session_bus(gio, glib)
    return None if bus is None else _scheme_on(bus, gio, glib)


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
    and XFCE's ``PropertyChanged`` signals; on either it reads the preference again, as
    `desktop_color_scheme` does. `on_change` gets ``"dark"``, ``"light"`` or None (no
    preference) and must hand the value over to its own thread (e.g. Textual's
    ``post_message``). Without PyGObject or a session bus, `start` returns False.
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
        bus = _session_bus(gio, glib)
        if bus is None:
            return False
        self._glib = glib
        self._context = glib.MainContext.new()
        self._loop = glib.MainLoop.new(self._context, False)
        self._thread = threading.Thread(
            target=self._run, args=(bus, gio, glib), name="pardus-gp-appearance", daemon=True
        )
        self._thread.start()
        return True

    def _run(self, bus: Any, gio: Any, glib: Any) -> None:
        """Subscribe in this thread's own main context and run its loop until `stop`."""
        self._context.push_thread_default()

        def changed(*args: Any) -> None:
            self._signal(bus, gio, glib, args[-1].unpack())

        try:
            subscriptions = [
                bus.signal_subscribe(
                    PORTAL_BUS_NAME,
                    PORTAL_SETTINGS_INTERFACE,
                    PORTAL_CHANGED_SIGNAL,
                    PORTAL_OBJECT_PATH,
                    APPEARANCE_NAMESPACE,
                    gio.DBusSignalFlags.NONE,
                    changed,
                ),
                bus.signal_subscribe(
                    XFCONF_BUS_NAME,
                    XFCONF_INTERFACE,
                    XFCONF_CHANGED_SIGNAL,
                    XFCONF_OBJECT_PATH,
                    XFCONF_CHANNEL,
                    gio.DBusSignalFlags.NONE,
                    changed,
                ),
            ]
            self._loop.run()
            for subscription in subscriptions:
                bus.signal_unsubscribe(subscription)
        finally:
            self._context.pop_thread_default()

    def _signal(self, bus: Any, gio: Any, glib: Any, params: tuple[Any, ...]) -> None:
        """Handle a portal ``color-scheme`` or XFCE theme change; other keys are ignored."""
        group, key = params[0], params[1]
        if (group, key) not in {
            (APPEARANCE_NAMESPACE, COLOR_SCHEME_KEY),
            (XFCONF_CHANNEL, XFCONF_THEME_PROPERTY),
        }:
            return
        scheme = _scheme_on(bus, gio, glib)  # read again: the other source may decide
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
