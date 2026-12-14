# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.keyring (saved passwords, #26), with a stand-in for libsecret."""

import sys
import types
from collections.abc import Mapping
from typing import Any

import pytest

from pardus_gp.errors import GPKeyringUnavailable
from pardus_gp.keyring import LibsecretStore, PasswordKeyring


class MemoryStore:
    """A SecretStore in a dict; `available=False` behaves like a missing keyring."""

    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.items: dict[tuple[tuple[str, str], ...], tuple[str, str]] = {}

    def _check(self) -> None:
        if not self.available:
            raise GPKeyringUnavailable("no keyring here")

    def lookup(self, attributes: Mapping[str, str]) -> str | None:
        self._check()
        item = self.items.get(tuple(sorted(attributes.items())))
        return None if item is None else item[1]

    def store(self, attributes: Mapping[str, str], label: str, secret: str) -> None:
        self._check()
        self.items[tuple(sorted(attributes.items()))] = (label, secret)

    def clear(self, attributes: Mapping[str, str]) -> bool:
        self._check()
        wanted = set(attributes.items())
        doomed = [key for key in self.items if wanted <= set(key)]
        for key in doomed:
            del self.items[key]
        return bool(doomed)


class TestPasswordKeyring:
    def test_save_lookup_forget(self) -> None:
        store = MemoryStore()
        keyring = PasswordKeyring(store)
        keyring.save("VPN.example.com", "ali", "s3cret")
        assert keyring.lookup("vpn.example.com", "ali") == "s3cret"
        assert keyring.lookup("vpn.example.com", "veli") is None
        label = next(iter(store.items.values()))[0]
        assert label == "Pardus GP Client: ali@vpn.example.com"
        assert keyring.forget("vpn.example.com", "veli") is False
        assert keyring.forget("vpn.example.com") is True
        assert store.items == {}

    def test_replaces(self) -> None:
        keyring = PasswordKeyring(MemoryStore())
        keyring.save("vpn.example.com", "ali", "old")
        keyring.save("vpn.example.com", "ali", "new")
        assert keyring.lookup("vpn.example.com", "ali") == "new"

    def test_forget_one_user(self) -> None:
        keyring = PasswordKeyring(MemoryStore())
        keyring.save("vpn.example.com", "ali", "a")
        keyring.save("vpn.example.com", "veli", "v")
        assert keyring.forget("vpn.example.com", "ali") is True
        assert keyring.lookup("vpn.example.com", "veli") == "v"

    @pytest.mark.parametrize(
        ("portal", "username", "password"),
        [
            ("not a host", "ali", "pw"),
            ("vpn.example.com", "", "pw"),
            ("vpn.example.com", "ali", ""),
            ("vpn.example.com", "ali", "a\nb"),
        ],
    )
    def test_bad_values(self, portal: str, username: str, password: str) -> None:
        store = MemoryStore()
        with pytest.raises(ValueError):
            PasswordKeyring(store).save(portal, username, password)
        assert store.items == {}

    def test_unavailable(self) -> None:
        keyring = PasswordKeyring(MemoryStore(available=False))
        with pytest.raises(GPKeyringUnavailable, match="no keyring here") as info:
            keyring.lookup("vpn.example.com", "ali")
        assert info.value.code == "keyring_unavailable"

    def test_default_store_without_pygobject(self) -> None:
        # conftest makes `import gi` fail.
        with pytest.raises(GPKeyringUnavailable, match="python3-gi"):
            PasswordKeyring().lookup("vpn.example.com", "ali")


# ---------------------------------------------------------------- a stand-in for libsecret


class FakeGLibError(Exception):
    pass


class FakeValue:
    def __init__(self, text: str) -> None:
        self.text = text

    def get_text(self) -> str:
        return self.text


class FakeItem:
    def __init__(self, service: "FakeService", attributes: dict[str, str], secret: str) -> None:
        self.service = service
        self.attributes = attributes
        self.secret = secret
        self.locked = False

    def get_locked(self) -> bool:
        return self.locked

    def get_secret(self) -> FakeValue | None:
        return None if self.locked else FakeValue(self.secret)

    def delete_sync(self, cancellable: object) -> None:
        self.service.items.remove(self)


class FakeCollection:
    def __init__(self, locked: bool = False) -> None:
        self.locked = locked

    def get_locked(self) -> bool:
        return self.locked


class FakeService:
    def __init__(self) -> None:
        self.items: list[FakeItem] = []
        self.collection: FakeCollection | None = FakeCollection()
        self.fail = False
        self.search_flags: list[object] = []

    def search_sync(
        self, schema: object, attributes: dict[str, str], flags: object, cancellable: object
    ) -> list[FakeItem]:
        if self.fail:
            raise FakeGLibError("dbus")
        self.search_flags.append(flags)
        wanted = set(attributes.items())
        return [item for item in self.items if wanted <= set(item.attributes.items())]


def fake_gi(service: FakeService | None, *, no_secret: bool = False) -> types.ModuleType:
    """Build modules `gi` and `gi.repository` that behave like PyGObject with libsecret."""
    gi = types.ModuleType("gi")

    def require_version(name: str, version: str) -> None:
        if no_secret:
            raise ValueError("Namespace Secret not available")

    gi.require_version = require_version  # type: ignore[attr-defined]
    flags = types.SimpleNamespace(NONE="none", LOAD_SECRETS="load", ALL="all", REPLACE="replace")

    def get_sync(flag: object, cancellable: object) -> FakeService:
        if service is None:
            raise FakeGLibError("no service")
        return service

    def for_alias_sync(
        svc: FakeService, alias: str, flag: object, cancellable: object
    ) -> FakeCollection | None:
        assert alias == "default"
        return svc.collection

    def create_sync(
        collection: FakeCollection,
        schema: object,
        attributes: dict[str, str],
        label: str,
        value: FakeValue,
        flag: object,
        cancellable: object,
    ) -> None:
        assert service is not None
        assert flag == "replace"
        service.items = [i for i in service.items if i.attributes != attributes]
        service.items.append(FakeItem(service, attributes, value.text))

    secret: Any = types.SimpleNamespace(
        Schema=types.SimpleNamespace(new=lambda name, flag, attrs: ("schema", name, attrs)),
        SchemaFlags=flags,
        SchemaAttributeType=types.SimpleNamespace(STRING="string"),
        Service=types.SimpleNamespace(get_sync=get_sync),
        ServiceFlags=flags,
        SearchFlags=flags,
        Collection=types.SimpleNamespace(for_alias_sync=for_alias_sync),
        CollectionFlags=flags,
        Value=types.SimpleNamespace(new=lambda text, length, kind: FakeValue(text)),
        Item=types.SimpleNamespace(create_sync=create_sync),
        ItemCreateFlags=flags,
    )
    repository = types.ModuleType("gi.repository")
    repository.GLib = types.SimpleNamespace(Error=FakeGLibError)  # type: ignore[attr-defined]
    repository.Secret = secret  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    return gi


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    gi = fake_gi(service)
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", gi.repository)
    return service


class TestLibsecretStore:
    def test_round_trip(self, service: FakeService) -> None:
        keyring = PasswordKeyring(LibsecretStore())
        keyring.save("vpn.example.com", "ali", "s3cret")
        assert keyring.lookup("vpn.example.com", "ali") == "s3cret"
        assert keyring.forget("vpn.example.com") is True
        assert keyring.forget("vpn.example.com") is False

    def test_lookup_never_unlocks(self, service: FakeService) -> None:
        store = LibsecretStore()
        store.store({"portal": "p", "username": "u"}, "label", "pw")
        service.items[0].locked = True
        assert store.lookup({"portal": "p", "username": "u"}) is None
        assert service.search_flags == ["load"]  # LOAD_SECRETS without UNLOCK

    def test_clear_skips_locked(self, service: FakeService) -> None:
        store = LibsecretStore()
        store.store({"portal": "p", "username": "u"}, "label", "pw")
        service.items[0].locked = True
        assert store.clear({"portal": "p"}) is False
        assert len(service.items) == 1

    def test_no_default_keyring(self, service: FakeService) -> None:
        service.collection = None
        with pytest.raises(GPKeyringUnavailable, match="no default keyring"):
            LibsecretStore().store({"portal": "p"}, "label", "pw")

    def test_locked_keyring(self, service: FakeService) -> None:
        service.collection = FakeCollection(locked=True)
        with pytest.raises(GPKeyringUnavailable, match="locked"):
            LibsecretStore().store({"portal": "p"}, "label", "pw")

    def test_dbus_error(self, service: FakeService) -> None:
        store = LibsecretStore()
        service.fail = True
        with pytest.raises(GPKeyringUnavailable, match="refused"):
            store.lookup({"portal": "p"})

    def test_no_service(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gi = fake_gi(None)
        monkeypatch.setitem(sys.modules, "gi", gi)
        monkeypatch.setitem(sys.modules, "gi.repository", gi.repository)
        with pytest.raises(GPKeyringUnavailable, match="no Secret Service"):
            LibsecretStore()

    def test_no_libsecret(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gi = fake_gi(FakeService(), no_secret=True)
        monkeypatch.setitem(sys.modules, "gi", gi)
        with pytest.raises(GPKeyringUnavailable, match=r"gir1\.2-secret-1"):
            LibsecretStore()

    def test_empty_search(self, service: FakeService) -> None:
        assert LibsecretStore().lookup({"portal": "nothing"}) is None
