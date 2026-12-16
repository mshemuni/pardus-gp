# SPDX-License-Identifier: GPL-3.0-or-later
"""What the command line and the apps share: questions, the login flow (#37) and actions (#38).

A frontend gives a `Terminal` (where questions are asked); `TerminalAuth` and `challenge_handler`
answer the client's prompts through it, and `connect_flow` connects with saved passwords (#26).
Nothing here prints or draws: the CLI, TUI and GUI do that.
"""

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from pardus_gp.auth import Authentication
from pardus_gp.challenge import Challenge, ChallengeHandler, ChallengeKind, Prompt, PromptKind
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPAuthError,
    GPBusy,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPKeyringUnavailable,
)
from pardus_gp.i18n import _
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.output import ActionDone
from pardus_gp.utils import BUSY_RETRIES, BUSY_RETRY_SECONDS, CONFIRM_YES, LOGGER_NAME

logger = logging.getLogger(f"{LOGGER_NAME}.frontend")


def when_free[T](call: Callable[[], T]) -> T:
    """Run `call`; if GlobalProtect is busy (e.g. our own status poll), try again a few times.

    `GPBusy` means nothing was run, so trying again is safe. The apps' Advanced pages use it.
    """
    for _attempt in range(BUSY_RETRIES - 1):
        try:
            return call()
        except GPBusy:
            time.sleep(BUSY_RETRY_SECONDS)
    return call()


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


# ---------------------------------------------------------------- actions (#38)
# What the CLI commands and the TUI's Advanced screen do, so both say the same. Each runs one
# library call and returns what to tell the person; errors are raised as they are.


def remove_saved_credentials(
    client: GlobalProtect, keyring: PasswordKeyring, on_challenge: ChallengeHandler | None
) -> ActionDone:
    """Clear GlobalProtect's saved credentials (it also disconnects) and ours for its portal."""
    portal = last_portal(client)
    client.remove_user(on_challenge=on_challenge)
    if portal is not None:  # our own saved passwords for that portal go too (todo.md §8)
        try:
            keyring.forget(portal)
        except (GPKeyringUnavailable, ValueError) as error:
            logger.debug("keyring not cleared: %s", getattr(error, "code", "invalid"))
    return ActionDone("remove_user", _("Saved credentials cleared."))


def import_certificate(
    client: GlobalProtect, path: str | Path, on_challenge: ChallengeHandler | None
) -> ActionDone:
    """Import a client certificate; its passphrase, if asked, goes to `on_challenge`."""
    client.import_certificate(path, on_challenge=on_challenge)
    return ActionDone("import_certificate", _("Certificate imported."), str(path))


def set_ssl_only(client: GlobalProtect, enabled: bool) -> ActionDone:
    """Turn SSL-only on or off."""
    client.set_config(ssl_only=enabled)
    message = _("SSL only turned on") if enabled else _("SSL only turned off")
    return ActionDone("ssl_only", message, "on" if enabled else "off")


def prefer_gateway(client: GlobalProtect, name: str) -> ActionDone:
    """Mark the manual gateway `name` as preferred."""
    client.set_preferred_gateway(name)
    return ActionDone("prefer_gateway", _("Preferred gateway: {name}").format(name=name), name)


def rediscover(
    client: GlobalProtect, auth: Authentication | None, on_challenge: ChallengeHandler | None
) -> ActionDone:
    """Drop the tunnel and connect again to the best gateway (only while connected)."""
    client.rediscover_network(auth=auth, on_challenge=on_challenge)
    return ActionDone("rediscover", _("Connected again after rediscovering the network."))


def resubmit_hip(client: GlobalProtect) -> ActionDone:
    """Send the host information (HIP report) again."""
    client.resubmit_hip()
    return ActionDone("resubmit_hip", _("HIP report sent."))


def collect_log(client: GlobalProtect) -> ActionDone:
    """Save GlobalProtect's support archive and say where, with a privacy note."""
    path = client.collect_log()
    return ActionDone(
        "collect_log",
        _(
            "Support archive saved: {path}\nIt contains logs and details of this computer; share "
            "it only with your help desk."
        ).format(path=path),
        str(path),
    )


def set_client_log(client: GlobalProtect, level: str) -> ActionDone:
    """Set GlobalProtect's own log level (``debug`` or ``dump``)."""
    client.set_log(level)
    return ActionDone(
        "client_log",
        _("GlobalProtect's log level is now {level}.").format(level=level),
        level,
    )
