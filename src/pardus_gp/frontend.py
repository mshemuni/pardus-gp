# SPDX-License-Identifier: GPL-3.0-or-later
"""What the frontends share: asking questions, the login flow (#37) and the About text (#42).

A frontend gives a `Terminal` (where questions are asked); `TerminalAuth` and `challenge_handler`
answer the client's prompts through it, and `connect_flow` connects with saved passwords (#26).
Nothing here prints or draws: the CLI and TUI do that.
"""

import logging
from collections.abc import Callable
from typing import Protocol

from pardus_gp.auth import Authentication
from pardus_gp.challenge import Challenge, ChallengeHandler, ChallengeKind, Prompt, PromptKind
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPAuthError,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPKeyringUnavailable,
)
from pardus_gp.i18n import _
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.output import ActionDone
from pardus_gp.utils import APP_COPYRIGHT, APP_LICENSE, CONFIRM_YES, LOGGER_NAME

logger = logging.getLogger(f"{LOGGER_NAME}.frontend")


def about_lines(name: str, version: str) -> tuple[str, ...]:
    """Return the About text, one line each: `name` and `version`, what it is, copyright, license.

    The CLI prints it for ``--version`` (with its program name), the TUI and GUI show it in their
    About dialogs (with the app name).
    """
    return (
        f"{name} {version}",
        _("Connects to GlobalProtect VPNs through the GlobalProtect Linux client."),
        APP_COPYRIGHT,
        _("License: {license}").format(license=APP_LICENSE),
    )


class Terminal(Protocol):
    """Where questions are asked. `TtyTerminal` in real use; tests pass their own."""

    def available(self) -> bool:
        """Return True if questions can be asked."""
        ...

    def ask(self, prompt: str, *, secret: bool) -> str | None:
        """Ask `prompt` and return the answer (typed hidden if `secret`), or None if cancelled."""
        ...

    def say(self, text: str) -> None:
        """Show `text` (e.g. the message before a question)."""
        ...


def prompt_text(prompt: str) -> str:
    """Return `prompt` followed by one space, as shown before the answer."""
    return prompt.rstrip() + " "


class TerminalAuth(Authentication):
    """Answers the username and password prompts: from the command line, stdin or the terminal.

    A typed answer is kept, so a gateway that asks again after the portal (#19) gets the same one.
    Without a given password, `saved` (username -> password or None) is tried before asking: the
    password saved in the keyring (#26).
    """

    def __init__(
        self,
        terminal: Terminal,
        username: str | None = None,
        password: str | None = None,
        saved: Callable[[str], str | None] | None = None,
    ) -> None:
        """Use `username` and `password` if given; else `saved`, else ask on `terminal`."""
        self.terminal = terminal
        self.username = username
        self._password = password
        self._saved = saved
        self.from_keyring = False  # the password came from `saved`
        self.typed = False  # the password was typed at the terminal

    @property
    def password(self) -> str | None:
        """Return the password used so far, if any."""
        return self._password

    def respond(self, prompt: Prompt) -> str | None:
        """Answer a username or password prompt; other prompts are not ours (None)."""
        if prompt.kind is PromptKind.USERNAME:
            if self.username is None:
                self.username = self._ask(prompt, secret=False)
            return self.username
        if prompt.kind is PromptKind.PASSWORD:
            if self._password is None and self._saved is not None and self.username:
                self._password = self._saved(self.username)
                self.from_keyring = self._password is not None
            if self._password is None:
                self._password = self._ask(prompt, secret=True)
                self.typed = True
            return self._password
        return None

    def _ask(self, prompt: Prompt, *, secret: bool) -> str:
        """Ask `prompt` on the terminal.

        Raises:
            GPChallengeRequired: there is no terminal.
            GPChallengeCancelled: the person cancelled.

        """
        if not self.terminal.available():
            raise GPChallengeRequired(prompt.text)
        if prompt.message.strip():
            self.terminal.say(prompt.message.strip())
        answer = self.terminal.ask(prompt_text(prompt.text), secret=secret)
        if answer is None:
            raise GPChallengeCancelled(prompt.text)
        return answer

    def __repr__(self) -> str:
        """Show the username only."""
        return f"TerminalAuth(username={self.username!r})"


def challenge_handler(terminal: Terminal) -> ChallengeHandler | None:
    """Return a handler that asks challenges on `terminal`, or None if there is no terminal.

    Yes/no questions are typed visibly; codes, passcodes and passphrases hidden.
    """
    if not terminal.available():
        return None

    def ask(challenge: Challenge) -> str | None:
        if challenge.message.strip():
            terminal.say(challenge.message.strip())
        secret = challenge.kind is not ChallengeKind.CONFIRM
        return terminal.ask(prompt_text(challenge.prompt), secret=secret)

    return ask


def last_portal(client: GlobalProtect) -> str | None:
    """Return the portal GlobalProtect used last, or None."""
    return next((known.address for known in client.known_portals() if known.is_last_used), None)


def saved_password(keyring: PasswordKeyring, host: str) -> Callable[[str], str | None]:
    """Return a lookup of passwords saved for `host`; a keyring that cannot be used gives None."""

    def lookup(username: str) -> str | None:
        try:
            return keyring.lookup(host, username)
        except (GPKeyringUnavailable, ValueError) as error:
            logger.debug("no saved password: %s", getattr(error, "code", "invalid"))
            return None

    return lookup


def confirm_on(terminal: Terminal, question: str) -> bool:
    """Ask a yes/no `question` on the terminal (it must be available); no answer is no."""
    return (terminal.ask(question, secret=False) or "").strip().casefold() == CONFIRM_YES


def connect_flow(
    client: GlobalProtect,
    keyring: PasswordKeyring,
    terminal: Terminal,
    *,
    portal: str | None,
    gateway: str | None = None,
    username: str | None = None,
    password: str | None = None,
    forget_saved: bool = False,
    remember: bool = False,
    on_challenge: ChallengeHandler | None = None,
    confirm: Callable[[str], bool] | None = None,
) -> ActionDone:
    """Connect, using and saving passwords in `keyring`; questions go to `terminal`.

    The password is `password`, else the one saved in the keyring, else asked. If a saved
    password is rejected, it is asked once more and the connect tried again (#26); then saving
    the new one is offered through `confirm` (by default a ``[y/N]`` question on `terminal`).
    With `remember` the password used is saved after a successful login. `on_challenge` answers
    MFA and other questions (by default `challenge_handler` on `terminal`).

    Raises:
        GPError: whatever `GlobalProtect.connect` raises.

    """
    target = portal if portal is not None else gateway
    if target is None:
        raise ValueError(_("Give a portal or a gateway to connect to"))
    if on_challenge is None:
        on_challenge = challenge_handler(terminal)
    auth = TerminalAuth(terminal, username, password, saved_password(keyring, target))
    try:
        client.connect(
            portal,
            gateway=gateway,
            auth=auth,
            on_challenge=on_challenge,
            forget_saved=forget_saved,
        )
    except GPAuthError as error:
        if type(error) is not GPAuthError or not auth.from_keyring:
            raise
        logger.info("saved password rejected; asking again")
        if terminal.available():
            terminal.say(_("The saved password was rejected; type it again."))
        auth = TerminalAuth(terminal, auth.username)
        client.connect(portal, gateway=gateway, auth=auth, on_challenge=on_challenge)
        if not remember and auth.typed:
            ask = (
                confirm if confirm is not None else lambda question: confirm_on(terminal, question)
            )
            remember = ask(_("Save the new password in the keyring? [y/N] "))
    message = _("Connected to {host}").format(host=target)
    remembered = False
    if remember:
        note, remembered = remember_password(keyring, target, auth)
        message = f"{message}\n{note}"
    return ActionDone("connect", message, target, {"remembered": remembered})


def remember_password(keyring: PasswordKeyring, host: str, auth: TerminalAuth) -> tuple[str, bool]:
    """Save the password `auth` used for `host`.

    Returns a note for the person and whether the password is saved now.
    """
    if auth.password is None or not auth.username or auth.from_keyring:
        if auth.from_keyring:
            return _("The password was already saved."), True
        return _("No password was asked, so none was saved."), False
    try:
        keyring.save(host, auth.username, auth.password)
    except GPKeyringUnavailable as error:
        logger.warning("password not saved: %s", error.code)
        return _("The password was not saved: {reason}").format(reason=error.reason), False
    logger.info("password saved for %s", host)
    return _("Password saved in the system keyring."), True
