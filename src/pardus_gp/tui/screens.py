# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs of the terminal app (#37).

A question (hidden for secrets), a yes/no question, a busy notice that blocks the main screen
while GlobalProtect works, and the About dialog (#42).
"""

from collections.abc import Callable, Sequence
from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, LoadingIndicator, Static

from pardus_gp.i18n import _


class QuestionScreen(ModalScreen[str | None]):
    """Asks one thing: a username, a password, an MFA code. Escape or Cancel gives None."""

    DEFAULT_CSS = """
    QuestionScreen { align: center middle; }
    QuestionScreen > Vertical {
        width: 64; height: auto; padding: 1 2; border: thick $primary; background: $surface;
    }
    QuestionScreen .buttons { height: auto; margin-top: 1; align-horizontal: right; }
    QuestionScreen Button { margin-left: 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", show=False)]

    def __init__(self, message: str, prompt: str, *, secret: bool) -> None:
        """Show `message` (may be empty) above `prompt`; `secret` hides what is typed."""
        super().__init__()
        self.message = message
        self.prompt = prompt
        self.secret = secret

    def compose(self) -> ComposeResult:
        """Build the dialog."""
        with Vertical():
            if self.message:
                yield Static(self.message, id="message", markup=False)
            yield Label(self.prompt, id="prompt", markup=False)
            yield Input(password=self.secret, id="answer")
            with Horizontal(classes="buttons"):
                yield Button(_("OK"), variant="primary", id="ok")
                yield Button(_("Cancel"), id="cancel")

    def on_mount(self) -> None:
        """Put the cursor in the answer field."""
        self.query_one("#answer", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter answers."""
        event.stop()
        self.dismiss(event.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """OK answers, Cancel cancels."""
        event.stop()
        if event.button.id == "ok":
            self.dismiss(self.query_one("#answer", Input).value)
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        """Escape cancels."""
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool | None]):
    """A yes/no question. Y/N keys or buttons; Escape gives None (cancelled)."""

    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen > Vertical {
        width: 64; height: auto; padding: 1 2; border: thick $warning; background: $surface;
    }
    ConfirmScreen .buttons { height: auto; margin-top: 1; align-horizontal: right; }
    ConfirmScreen Button { margin-left: 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("y", "answer(True)", show=False),
        Binding("n", "answer(False)", show=False),
        Binding("escape", "cancel", show=False),
    ]

    def __init__(self, message: str, question: str) -> None:
        """Show `message` (may be empty) above `question`."""
        super().__init__()
        self.message = message
        self.question = question

    def compose(self) -> ComposeResult:
        """Build the dialog."""
        with Vertical():
            if self.message:
                yield Static(self.message, id="message", markup=False)
            yield Label(self.question, id="question", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(_("Yes"), variant="primary", id="yes")
                yield Button(_("No"), id="no")

    def on_mount(self) -> None:
        """Focus No, the safe answer."""
        self.query_one("#no", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Yes or No answers."""
        event.stop()
        self.dismiss(event.button.id == "yes")

    def action_answer(self, yes: bool) -> None:
        """Y or N answers."""
        self.dismiss(yes)

    def action_cancel(self) -> None:
        """Escape cancels."""
        self.dismiss(None)


class BusyScreen(ModalScreen[None]):
    """Covers the main screen while GlobalProtect works, so nothing on it can be used.

    It has no buttons and Escape does nothing; the app closes it when GlobalProtect is done.
    Questions asked meanwhile open on top of it. Ctrl+Q still quits.
    """

    DEFAULT_CSS = """
    BusyScreen { align: center middle; }
    BusyScreen > Vertical {
        width: 48; height: auto; padding: 1 2; border: thick $secondary; background: $surface;
    }
    BusyScreen #busy-message { width: 100%; content-align: center middle; }
    BusyScreen LoadingIndicator { height: 1; margin-top: 1; }
    """
    # The app's own keys do not reach this screen (seen with Textual 2.1.2): bind them here too.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+q", "app.quit", show=False),
        Binding("f1", "app.about", show=False),
    ]

    def __init__(self, message: str, on_resume: Callable[[], None] | None = None) -> None:
        """Show `message`, e.g. "Connecting…"; `on_resume()` runs when a dialog above closes."""
        super().__init__()
        self.message = message
        self.on_resume = on_resume

    def compose(self) -> ComposeResult:
        """Build the notice."""
        with Vertical():
            yield Static(self.message, id="busy-message", markup=False)
            yield LoadingIndicator()

    def on_screen_resume(self) -> None:
        """Let the app check whether it is still busy, now that a dialog above closed."""
        if self.on_resume is not None:
            self.on_resume()

    def set_message(self, message: str) -> None:
        """Show `message` instead."""
        self.message = message
        if self.is_mounted:
            self.query_one("#busy-message", Static).update(message)


class AboutScreen(ModalScreen[None]):
    """The About dialog (#42): name and version, what it is, copyright and license.

    OK, Enter or Escape closes it.
    """

    DEFAULT_CSS = """
    AboutScreen { align: center middle; }
    AboutScreen > Vertical {
        width: 64; height: auto; padding: 1 2; border: thick $primary; background: $surface;
    }
    AboutScreen #about-name { text-style: bold; }
    AboutScreen #about-copyright { margin-top: 1; }
    AboutScreen .buttons { height: auto; margin-top: 1; align-horizontal: right; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "close", show=False)]

    def __init__(self, lines: Sequence[str]) -> None:
        """Show `lines`: name and version, description, copyright, license."""
        super().__init__()
        self.lines = tuple(lines)

    def compose(self) -> ComposeResult:
        """Build the dialog."""
        name, description, copyright_line, license_line = self.lines
        with Vertical():
            yield Static(name, id="about-name", markup=False)
            yield Static(description, id="about-description", markup=False)
            yield Static(copyright_line, id="about-copyright", markup=False)
            yield Static(license_line, id="about-license", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(_("OK"), variant="primary", id="about-ok")

    def on_mount(self) -> None:
        """Focus OK, so Enter closes."""
        self.query_one("#about-ok", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """OK closes."""
        event.stop()
        self.dismiss(None)

    def action_close(self) -> None:
        """Escape closes."""
        self.dismiss(None)
