# SPDX-License-Identifier: GPL-3.0-or-later
"""How to log in: `Authentication` and its subclasses (todo.md §8).

The portal decides which credentials it needs; the CLI asks for them during ``connect``. An
`Authentication` answers those fixed prompts (username, password, certificate passphrase).
Everything else (MFA codes, yes/no questions) goes to the ``on_challenge`` handler.

Secrets are never shown: ``repr()`` masks them, and they are sent to the CLI through the
pseudo-terminal, never on the command line.
"""

from abc import ABC
from pathlib import Path
from typing import TYPE_CHECKING

from pardus_gp.challenge import Prompt, PromptKind
from pardus_gp.i18n import _
from pardus_gp.utils import SECRET_MASK

if TYPE_CHECKING:
    from pardus_gp.client import GlobalProtect


class Authentication(ABC):  # noqa: B024 - every method has a working default
    """Base class: answers credential prompts during a command. Subclass to add a method."""

    username: str | None = None

    def prepare(self, client: "GlobalProtect") -> None:  # noqa: B027 - optional hook
        """Do one-time setup before ``connect`` (e.g. import a certificate). Default: nothing."""

    def connect_args(self) -> list[str]:
        """Return extra ``connect`` arguments, e.g. ``["--username", "ali"]``."""
        return ["--username", self.username] if self.username else []

    def respond(self, prompt: Prompt) -> str | None:
        """Return the answer to `prompt`, or None if this method does not answer it."""
        if prompt.kind is PromptKind.USERNAME and self.username:
            return self.username
        return None

    def __repr__(self) -> str:
        """Show the class and username only; secrets are masked."""
        return f"{type(self).__name__}(username={self.username!r})"


def _check_text(value: object, name: str, *, required: bool) -> None:
    """Raise if `value` is not a (non-empty, when `required`) string or None."""
    if value is None and not required:
        return
    if not isinstance(value, str):
        raise TypeError(_("{name} must be a string").format(name=name))
    if not value:
        raise ValueError(_("{name} must not be empty").format(name=name))


class UsernameAuth(Authentication):
    """Username and password."""

    def __init__(self, username: str, password: str) -> None:
        """Log in as `username` with `password`.

        Raises:
            TypeError: an argument is not a string.
            ValueError: an argument is empty.

        """
        _check_text(username, "username", required=True)
        _check_text(password, "password", required=True)
        self.username = username
        self._password = password

    def respond(self, prompt: Prompt) -> str | None:
        """Answer the username and password prompts."""
        if prompt.kind is PromptKind.PASSWORD:
            return self._password
        return super().respond(prompt)

    def __repr__(self) -> str:
        """Show the username; mask the password."""
        return f"UsernameAuth(username={self.username!r}, password={SECRET_MASK!r})"


class CertificateAuth(Authentication):
    """A client certificate (``.p12``), imported before connecting."""

    def __init__(
        self, cert_path: str | Path, passphrase: str | None = None, username: str | None = None
    ) -> None:
        """Log in with the certificate at `cert_path`, protected by `passphrase` (if any).

        Raises:
            TypeError: an argument has the wrong type.
            ValueError: an argument is empty.

        """
        if not isinstance(cert_path, str | Path):
            raise TypeError(_("{name} must be a string").format(name="cert_path"))
        _check_text(str(cert_path), "cert_path", required=True)
        _check_text(passphrase, "passphrase", required=False)
        _check_text(username, "username", required=False)
        self.cert_path = Path(cert_path)
        self._passphrase = passphrase
        self.username = username

    def prepare(self, client: "GlobalProtect") -> None:
        """Import the certificate with ``globalprotect import-certificate``."""
        client.import_certificate(self.cert_path, self._passphrase)

    def respond(self, prompt: Prompt) -> str | None:
        """Answer the certificate passphrase prompt (and the username prompt)."""
        if prompt.kind is PromptKind.PASSPHRASE and self._passphrase is not None:
            return self._passphrase
        return super().respond(prompt)

    def __repr__(self) -> str:
        """Show the path and username; mask the passphrase."""
        passphrase = None if self._passphrase is None else SECRET_MASK
        return (
            f"CertificateAuth(cert_path={str(self.cert_path)!r}, passphrase={passphrase!r}, "
            f"username={self.username!r})"
        )


class SAMLAuth(Authentication):
    """SAML single sign-on: the CLI opens Firefox and the person logs in there.

    Needs GlobalProtect 6.2.1+ (we require 6.2.8) and Firefox. ``connect`` then waits until the
    browser login finishes or the timeout passes.
    """

    def __init__(self, username: str | None = None) -> None:
        """Optionally pre-fill `username`.

        Raises:
            TypeError: `username` is not a string.
            ValueError: `username` is empty.

        """
        _check_text(username, "username", required=False)
        self.username = username


class PasscodeAnswer(Authentication):
    """Answers the passcode prompt of ``disconnect`` (an administrator's disable passcode, #13).

    Not a login method: `GlobalProtect.disconnect` builds one from its ``passcode`` argument.
    """

    def __init__(self, passcode: str) -> None:
        """Answer passcode prompts with `passcode`.

        Raises:
            TypeError: `passcode` is not a string.
            ValueError: `passcode` is empty or not on one line.

        """
        _check_text(passcode, "passcode", required=True)
        if "\n" in passcode or "\r" in passcode:
            raise ValueError(_("An answer must be a single line"))
        self._passcode = passcode

    def respond(self, prompt: Prompt) -> str | None:
        """Answer the passcode prompt only."""
        if prompt.kind is PromptKind.PASSPHRASE:
            return self._passcode
        return None

    def __repr__(self) -> str:
        """Mask the passcode."""
        return f"PasscodeAnswer(passcode={SECRET_MASK!r})"
