# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs of the desktop app, and asking them from worker threads (#51).

`GtkDialogHost` is the GUI's `pardus_gp.dialogs.DialogHost`: worker threads hand it a
`Question` or `Confirm` and wait; it shows the matching libadwaita dialog on the main loop.
"""

import logging
import queue
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402 - after require_version

from pardus_gp.gui.model import Confirm, Question  # noqa: E402
from pardus_gp.i18n import _  # noqa: E402
from pardus_gp.utils import DIALOG_POLL_SECONDS, LOGGER_NAME  # noqa: E402

logger = logging.getLogger(f"{LOGGER_NAME}.gui")

Answer = Callable[[Any], None]


def show_question(parent: Gtk.Widget | None, question: Question, answer: Answer) -> None:
    """Ask `question` for text; `answer` gets the text, or None if cancelled."""
    dialog = Adw.AlertDialog(heading=question.prompt, body=question.message)
    entry: Gtk.Entry | Gtk.PasswordEntry
    if question.secret:
        entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
    else:
        entry = Gtk.Entry(activates_default=True)
    dialog.set_extra_child(entry)
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("ok", _("OK"))
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")
    dialog.set_close_response("cancel")

    def responded(_dialog: Adw.AlertDialog, response: str) -> None:
        answer(entry.get_text() if response == "ok" else None)

    dialog.connect("response", responded)
    dialog.present(parent)
    dialog.set_focus(entry)


def show_confirm(parent: Gtk.Widget | None, confirm: Confirm, answer: Answer) -> None:
    """Ask `confirm` with Yes and No (No is the default); `answer` gets True, False or None."""
    dialog = Adw.AlertDialog(heading=confirm.question, body=confirm.message)
    dialog.add_response("no", _("No"))
    dialog.add_response("yes", _("Yes"))
    dialog.set_default_response("no")
    dialog.set_close_response("cancel")  # Escape: no answer, which counts as No

    def responded(_dialog: Adw.AlertDialog, response: str) -> None:
        answer({"yes": True, "no": False}.get(response))

    dialog.connect("response", responded)
    dialog.present(parent)


def show_dialog(parent: Gtk.Widget | None, spec: object, answer: Answer) -> None:
    """Show the dialog for `spec` (a `Question` or a `Confirm`)."""
    if isinstance(spec, Question):
        show_question(parent, spec, answer)
    elif isinstance(spec, Confirm):
        show_confirm(parent, spec, answer)
    else:
        raise TypeError(f"no dialog for {spec!r}")


class GtkDialogHost:
    """Lets worker threads run code on the main loop and ask in dialogs there."""

    def __init__(self, parent: Callable[[], Gtk.Widget | None]) -> None:
        """Put dialogs over `parent()` (the main window, once there is one)."""
        self.parent = parent
        self.is_running = False  # set while the app runs; waiting workers give up after

    def call_from_thread(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run `callback` on the main loop and return its result (None if the app stopped)."""
        results: queue.Queue[Any] = queue.Queue(maxsize=1)

        def run() -> bool:
            try:
                results.put(callback(*args, **kwargs))
            except Exception:  # keep the waiting worker from waiting forever
                logger.exception("main-loop call failed")
                results.put(None)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(run)
        while True:
            try:
                return results.get(timeout=DIALOG_POLL_SECONDS)
            except queue.Empty:
                if not self.is_running:
                    return None

    def push_screen(self, screen: Any, callback: Answer | None = None) -> None:
        """Show the dialog for `screen` (a `Question` or `Confirm`); `callback` gets the answer."""
        show_dialog(self.parent(), screen, callback or (lambda _answer: None))
