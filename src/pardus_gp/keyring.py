# SPDX-License-Identifier: GPL-3.0-or-later
"""Saved passwords in the system keyring (todo.md §8, #26).

Passwords the person chose to remember ("Remember password", CLI ``--remember``) are kept in the
Secret Service (GNOME Keyring on Pardus) through libsecret, never in a file of ours. MFA codes are
never saved. Each password is stored under the schema ``org.pardus.gp.Password`` with the
attributes ``portal`` and ``username``.

This module needs PyGObject and libsecret (Debian ``python3-gi``, ``gir1.2-secret-1``); they are
imported only when a keyring is first used, so the rest of the library stays dependency-free.

**No unlock prompts.** A locked or missing keyring counts as unavailable (`GPKeyringUnavailable`)
instead of opening an unlock dialog: over SSH nobody could answer it and the command would hang.
Callers then ask for the password every time.

Example::

    keyring = PasswordKeyring()
    keyring.save("vpn.example.com", "ali", "secret")
    keyring.lookup("vpn.example.com", "ali")       # "secret"
    keyring.forget("vpn.example.com")              # all users of that portal
"""

from collections.abc import Mapping
from typing import Any, Protocol

from pardus_gp.errors import GPKeyringUnavailable
from pardus_gp.i18n import _
from pardus_gp.utils import (
    KEYRING_COLLECTION_ALIAS,
    KEYRING_LABEL,
    KEYRING_PORTAL_ATTRIBUTE,
    KEYRING_SCHEMA_NAME,
    KEYRING_USERNAME_ATTRIBUTE,
    Checker,
)


class SecretStore(Protocol):
    """Where secrets are kept: `LibsecretStore` in real use; tests pass their own.

    Every method raises `GPKeyringUnavailable` if the store cannot be used.
    """

    def lookup(self, attributes: Mapping[str, str]) -> str | None:
        """Return the secret stored with exactly these `attributes`, or None."""
        ...

    def store(self, attributes: Mapping[str, str], label: str, secret: str) -> None:
        """Keep `secret` under `attributes` (replacing one already there), shown as `label`."""
        ...

    def clear(self, attributes: Mapping[str, str]) -> bool:
        """Delete every secret whose attributes include `attributes`; True if any was deleted."""
        ...


class LibsecretStore:
    """The Secret Service through libsecret (``gi.repository.Secret``), without unlock prompts."""

    def __init__(self) -> None:
        """Load libsecret and connect to the Secret Service.

        Raises:
            GPKeyringUnavailable: PyGObject or libsecret is missing, or there is no Secret Service.

        """
        try:
            import gi

            gi.require_version("Secret", "1")
            from gi.repository import GLib, Secret
        except (ImportError, ValueError) as error:
            raise GPKeyringUnavailable(
                _("PyGObject with libsecret is not installed (python3-gi, gir1.2-secret-1)")
            ) from error
        self._glib_error: type[Exception] = GLib.Error
        self._secret: Any = Secret
        self._schema = Secret.Schema.new(
            KEYRING_SCHEMA_NAME,
            Secret.SchemaFlags.NONE,
            {
                KEYRING_PORTAL_ATTRIBUTE: Secret.SchemaAttributeType.STRING,
                KEYRING_USERNAME_ATTRIBUTE: Secret.SchemaAttributeType.STRING,
            },
        )
        try:
            self._service = Secret.Service.get_sync(Secret.ServiceFlags.NONE, None)
        except GLib.Error as error:
            raise GPKeyringUnavailable(_("no Secret Service is running")) from error

    def _call(self, function: Any, *args: Any) -> Any:
        """Call a libsecret function; a D-Bus/GLib error means the keyring cannot be used."""
        try:
            return function(*args)
        except self._glib_error as error:
            raise GPKeyringUnavailable(_("the Secret Service refused the request")) from error

    def lookup(self, attributes: Mapping[str, str]) -> str | None:
        """Return the secret of an unlocked item with these attributes; locked items are skipped."""
        secret = self._secret
        items = self._call(
            self._service.search_sync,
            self._schema,
            dict(attributes),
            secret.SearchFlags.LOAD_SECRETS,  # without UNLOCK: never prompts
            None,
        )
        for item in items or []:
            value = item.get_secret()
            if value is not None:
                text: str = value.get_text()
                return text
        return None

    def store(self, attributes: Mapping[str, str], label: str, secret_text: str) -> None:
        """Keep the secret in the default keyring, which must exist and be unlocked."""
        secret = self._secret
        collection = self._call(
            secret.Collection.for_alias_sync,
            self._service,
            KEYRING_COLLECTION_ALIAS,
            secret.CollectionFlags.NONE,
            None,
        )
        if collection is None:
            raise GPKeyringUnavailable(_("there is no default keyring"))
        if collection.get_locked():
            raise GPKeyringUnavailable(_("the default keyring is locked"))
        value = secret.Value.new(secret_text, len(secret_text.encode()), "text/plain")
        self._call(
            secret.Item.create_sync,
            collection,
            self._schema,
            dict(attributes),
            label,
            value,
            secret.ItemCreateFlags.REPLACE,
            None,
        )

    def clear(self, attributes: Mapping[str, str]) -> bool:
        """Delete the unlocked items whose attributes include `attributes`."""
        items = self._call(
            self._service.search_sync,
            self._schema,
            dict(attributes),
            self._secret.SearchFlags.ALL,
            None,
        )
        deleted = False
        for item in items or []:
            if item.get_locked():
                continue
            self._call(item.delete_sync, None)
            deleted = True
        return deleted


class PasswordKeyring:
    """Login passwords saved per portal and username."""

    def __init__(self, store: SecretStore | None = None) -> None:
        """Use `store`, or the system keyring (`LibsecretStore`), connected on first use."""
        self._store = store

    @property
    def store(self) -> SecretStore:
        """Return the store, connecting to the system keyring the first time.

        Raises:
            GPKeyringUnavailable: the system keyring cannot be used.

        """
        if self._store is None:
            self._store = LibsecretStore()
        return self._store

    @staticmethod
    def _attributes(portal: str, username: str | None = None) -> dict[str, str]:
        """Return the attributes for `portal` (case-insensitive) and, if given, `username`.

        Raises:
            ValueError: `portal` is not a host name, or `username` is empty.

        """
        if not Checker.is_host(portal):
            raise ValueError(_("Not a valid host name: {host!r}").format(host=portal))
        attributes = {KEYRING_PORTAL_ATTRIBUTE: portal.casefold()}
        if username is not None:
            if not isinstance(username, str) or not username:
                raise ValueError(_("{name} must not be empty").format(name="username"))
            attributes[KEYRING_USERNAME_ATTRIBUTE] = username
        return attributes

    def lookup(self, portal: str, username: str) -> str | None:
        """Return the saved password of `username` on `portal`, or None.

        Raises:
            ValueError: `portal` or `username` is not valid.
            GPKeyringUnavailable: the keyring cannot be used.

        """
        return self.store.lookup(self._attributes(portal, username))

    def save(self, portal: str, username: str, password: str) -> None:
        """Save `password` for `username` on `portal`, replacing an older one.

        Raises:
            ValueError: an argument is not valid (the password is empty or not one line).
            GPKeyringUnavailable: the keyring cannot be used (missing, locked, no service).

        """
        attributes = self._attributes(portal, username)
        if not isinstance(password, str) or not password:
            raise ValueError(_("{name} must not be empty").format(name="password"))
        if "\n" in password or "\r" in password:
            raise ValueError(_("An answer must be a single line"))
        label = KEYRING_LABEL.format(username=username, portal=attributes["portal"])
        self.store.store(attributes, label, password)

    def forget(self, portal: str, username: str | None = None) -> bool:
        """Delete the saved password of `username` on `portal`, or of every user if None.

        Returns True if something was deleted.

        Raises:
            ValueError: `portal` or `username` is not valid.
            GPKeyringUnavailable: the keyring cannot be used.

        """
        return self.store.clear(self._attributes(portal, username))
