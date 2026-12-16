# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask questions from worker threads: the library's prompts as dialogs (TUI #37, GUI #51).

`GlobalProtect.connect` blocks in a worker thread and calls back when GlobalProtect asks
something. These helpers open a dialog on the app's own thread and wait for the answer. They
need no UI toolkit: each frontend passes a `DialogHost` (Textual's `App` is one; the GUI has its
own) and builds its own dialogs.
"""

import queue
from collections.abc import Callable
from typing import Any, Protocol

from pardus_gp.challenge import Challenge, ChallengeHandler, ChallengeKind
from pardus_gp.utils import CONFIRM_NO, CONFIRM_YES, DIALOG_POLL_SECONDS, YES_NO_HINT_PATTERN


class DialogHost(Protocol):
    """What the helpers need from the app: Textual's `App` has all of it, the GUI builds one."""

    @property
    def is_running(self) -> bool:
        """Return True while the app runs."""
        ...

    def call_from_thread(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run `callback` on the app's thread and return its result."""
        ...

    def push_screen(self, screen: Any, callback: Callable[[Any], None] | None = None) -> Any:
        """Show `screen`; `callback` gets its result when it closes."""
        ...


def wait_for_dialog(host: DialogHost, make_screen: Callable[[], Any]) -> Any:
    """Show the dialog `make_screen()` and return its result; None if the app stops first.

    Call it from a worker thread, never from the app's thread (it would wait for itself).
    """
    answers: queue.Queue[Any] = queue.Queue(maxsize=1)
    host.call_from_thread(lambda: host.push_screen(make_screen(), answers.put))
    while True:
        try:
            return answers.get(timeout=DIALOG_POLL_SECONDS)
        except queue.Empty:
            if not host.is_running:
                return None


def strip_yes_no(question: str) -> str:
    """Return `question` without a trailing ``[y/N]`` or ``(y/n)?`` hint."""
    return YES_NO_HINT_PATTERN.sub("", question).strip()


class DialogTerminal:
    """A `pardus_gp.frontend.Terminal` that asks in dialogs: used from worker threads.

    `say` keeps the text and shows it above the next question.
    """

    def __init__(self, host: DialogHost, make_question: Callable[[str, str, bool], Any]) -> None:
        """Ask on `host`; `make_question(message, prompt, secret)` builds the dialog."""
        self.host = host
        self.make_question = make_question
        self._said: list[str] = []

    def available(self) -> bool:
        """Return True while the app runs."""
        return self.host.is_running

    def say(self, text: str) -> None:
        """Keep `text` for the next question."""
        self._said.append(text)

    def ask(self, prompt: str, *, secret: bool) -> str | None:
        """Ask `prompt` in a dialog; None if cancelled."""
        message = "\n".join(self._said)
        self._said.clear()
        answer = wait_for_dialog(
            self.host, lambda: self.make_question(message, prompt.strip(), secret)
        )
        return answer if isinstance(answer, str) else None


def dialog_challenge_handler(
    host: DialogHost,
    make_question: Callable[[str, str, bool], Any],
    make_confirm: Callable[[str, str], Any],
) -> ChallengeHandler:
    """Return an `on_challenge` handler: Yes/No for yes/no questions, hidden input otherwise."""

    def ask(challenge: Challenge) -> str | None:
        message = challenge.message.strip()
        if challenge.kind is ChallengeKind.CONFIRM:
            yes = wait_for_dialog(
                host, lambda: make_confirm(message, strip_yes_no(challenge.prompt))
            )
            return None if yes is None else (CONFIRM_YES if yes else CONFIRM_NO)
        answer = wait_for_dialog(
            host, lambda: make_question(message, challenge.prompt.strip(), True)
        )
        return answer if isinstance(answer, str) else None

    return ask


def dialog_confirm(
    host: DialogHost, make_confirm: Callable[[str, str], Any]
) -> Callable[[str], bool]:
    """Return a ``confirm(question) -> bool`` that asks with Yes/No; cancelling is no."""

    def confirm(question: str) -> bool:
        return wait_for_dialog(host, lambda: make_confirm("", strip_yes_no(question))) is True

    return confirm
