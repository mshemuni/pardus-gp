# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.auth."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from pardus_gp.auth import (
    Authentication,
    CertificateAuth,
    PasscodeAnswer,
    SAMLAuth,
    UsernameAuth,
)
from pardus_gp.challenge import Prompt, PromptKind


def ask(kind: PromptKind) -> Prompt:
    return Prompt(kind, f"{kind.value}:")


class TestUsernameAuth:
    def test_answers(self) -> None:
        auth = UsernameAuth("ali", "s3cret")
        assert auth.respond(ask(PromptKind.USERNAME)) == "ali"
        assert auth.respond(ask(PromptKind.PASSWORD)) == "s3cret"
        assert auth.respond(ask(PromptKind.CHALLENGE)) is None
        assert auth.respond(ask(PromptKind.CONFIRM)) is None
        assert auth.connect_args() == ["--username", "ali"]

    def test_repr_masks_password(self) -> None:
        assert "s3cret" not in repr(UsernameAuth("ali", "s3cret"))
        assert repr(UsernameAuth("ali", "s3cret")) == "UsernameAuth(username='ali', password='***')"
        assert "s3cret" not in str(UsernameAuth("ali", "s3cret"))

    @pytest.mark.parametrize(("username", "password"), [("", "x"), ("ali", "")])
    def test_empty(self, username: str, password: str) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            UsernameAuth(username, password)

    def test_wrong_type(self) -> None:
        with pytest.raises(TypeError, match="password must be a string"):
            UsernameAuth("ali", 1234)  # type: ignore[arg-type]


class TestCertificateAuth:
    def test_answers(self, tmp_path: Path) -> None:
        auth = CertificateAuth(tmp_path / "me.p12", "pw", username="ali")
        assert auth.respond(ask(PromptKind.PASSPHRASE)) == "pw"
        assert auth.respond(ask(PromptKind.USERNAME)) == "ali"
        assert auth.respond(ask(PromptKind.PASSWORD)) is None
        assert auth.connect_args() == ["--username", "ali"]

    def test_no_passphrase(self) -> None:
        auth = CertificateAuth("me.p12")
        assert auth.respond(ask(PromptKind.PASSPHRASE)) is None
        assert auth.respond(ask(PromptKind.USERNAME)) is None
        assert auth.connect_args() == []

    def test_prepare_imports(self) -> None:
        client = Mock()
        CertificateAuth("me.p12", "pw").prepare(client)
        client.import_certificate.assert_called_once_with(Path("me.p12"), "pw")

    def test_repr_masks_passphrase(self) -> None:
        assert repr(CertificateAuth("me.p12", "pw")) == (
            "CertificateAuth(cert_path='me.p12', passphrase='***', username=None)"
        )
        assert "passphrase=None" in repr(CertificateAuth("me.p12"))

    @pytest.mark.parametrize("path", [None, 12])
    def test_bad_path_type(self, path: object) -> None:
        with pytest.raises(TypeError):
            CertificateAuth(path)  # type: ignore[arg-type]

    def test_empty_passphrase(self) -> None:
        with pytest.raises(ValueError, match="passphrase"):
            CertificateAuth("me.p12", "")


class TestSAMLAuth:
    def test_answers_username_only(self) -> None:
        auth = SAMLAuth("ali")
        assert auth.respond(ask(PromptKind.USERNAME)) == "ali"
        assert auth.respond(ask(PromptKind.PASSWORD)) is None
        assert auth.connect_args() == ["--username", "ali"]
        assert repr(auth) == "SAMLAuth(username='ali')"

    def test_no_username(self) -> None:
        assert SAMLAuth().connect_args() == []

    def test_prepare_does_nothing(self) -> None:
        client = Mock()
        SAMLAuth().prepare(client)
        assert client.mock_calls == []


def test_base_class_is_usable_for_subclasses() -> None:
    class TokenAuth(Authentication):
        def respond(self, prompt: Prompt) -> str | None:
            return "tok" if prompt.kind is PromptKind.CHALLENGE else super().respond(prompt)

    auth = TokenAuth()
    assert auth.respond(ask(PromptKind.CHALLENGE)) == "tok"
    assert auth.respond(ask(PromptKind.USERNAME)) is None


class TestPasscodeAnswer:
    def test_answers_only_the_passcode(self) -> None:
        answer = PasscodeAnswer("s3cret")
        assert answer.respond(ask(PromptKind.PASSPHRASE)) == "s3cret"
        assert answer.respond(ask(PromptKind.USERNAME)) is None
        assert answer.respond(ask(PromptKind.CHALLENGE)) is None
        assert answer.connect_args() == []

    def test_repr_masks_the_passcode(self) -> None:
        assert "s3cret" not in repr(PasscodeAnswer("s3cret"))
