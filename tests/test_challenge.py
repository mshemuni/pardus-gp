# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.challenge (prompt detection and challenges)."""

import pytest

from pardus_gp.challenge import (
    CERTIFICATE_PROMPTS,
    CONNECT_PROMPTS,
    Challenge,
    ChallengeKind,
    Prompt,
    PromptKind,
    PromptPatterns,
)


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("username:", PromptKind.USERNAME),
        ("User name: ", PromptKind.USERNAME),
        ("Login:", PromptKind.USERNAME),
        ("Password:", PromptKind.PASSWORD),
        ("One-time password:", PromptKind.CHALLENGE),
        ("OTP:", PromptKind.CHALLENGE),
        ("Challenge:", PromptKind.CHALLENGE),
        ("Enter passcode:", PromptKind.CHALLENGE),
        ("Enter the verification code:", PromptKind.CHALLENGE),
        ("Token:", PromptKind.CHALLENGE),
        ("PIN:", PromptKind.CHALLENGE),
        ("Do you want to continue(y/n)?", PromptKind.CONFIRM),
        ("Trust this certificate [y/n]:", PromptKind.CONFIRM),
        ("Something else?", PromptKind.UNKNOWN),
        # Turkish (#20); only the OTP prompt is recorded on a real portal (#11).
        ("OTP Kodunu Giriniz:", PromptKind.CHALLENGE),
        ("Kullanıcı adı:", PromptKind.USERNAME),
        ("KULLANICI ADI:", PromptKind.USERNAME),
        ("Kullanici adi:", PromptKind.USERNAME),
        ("Parola:", PromptKind.PASSWORD),
        ("Şifrenizi giriniz:", PromptKind.PASSWORD),
        ("Sifre:", PromptKind.PASSWORD),
        ("Kullanıcı şifresi:", PromptKind.PASSWORD),
        ("Tek kullanımlık şifre:", PromptKind.CHALLENGE),
        ("Doğrulama kodu:", PromptKind.CHALLENGE),
        ("DOĞRULAMA KODU:", PromptKind.CHALLENGE),
        ("Kodu giriniz:", PromptKind.CHALLENGE),
        ("Devam edilsin mi?", PromptKind.UNKNOWN),
    ],
)
def test_connect_prompts(line: str, kind: PromptKind) -> None:
    prompt = CONNECT_PROMPTS.detect(f"some output\n{line}")
    assert prompt is not None
    assert prompt.kind is kind
    assert prompt.text == line.strip()


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("Please input passcode:", PromptKind.PASSPHRASE),
        ("Password:", PromptKind.PASSPHRASE),
        ("Overwrite (y/n)?", PromptKind.CONFIRM),
        ("Path:", PromptKind.UNKNOWN),
    ],
)
def test_certificate_prompts(line: str, kind: PromptKind) -> None:
    prompt = CERTIFICATE_PROMPTS.detect(line)
    assert prompt is not None
    assert prompt.kind is kind


class TestDetect:
    @pytest.mark.parametrize("pending", ["", "   \n", "Connecting...", "Connected\n", "done.\n"])
    def test_not_a_prompt(self, pending: str) -> None:
        assert CONNECT_PROMPTS.detect(pending) is None

    def test_message_and_line_endings(self) -> None:
        prompt = CONNECT_PROMPTS.detect("line one\r\nEnter the code sent to +90***12\r\nOTP: ")
        assert prompt == Prompt(
            PromptKind.CHALLENGE, "OTP:", "line one\nEnter the code sent to +90***12"
        )

    def test_prompt_on_its_own_line(self) -> None:
        prompt = CONNECT_PROMPTS.detect("Password:\n")
        assert prompt is not None
        assert prompt.kind is PromptKind.PASSWORD

    def test_bare_carriage_returns(self) -> None:
        prompt = CONNECT_PROMPTS.detect("progress 50%\rprogress 100%\rPassword:")
        assert prompt is not None
        assert prompt.message == "progress 50%\nprogress 100%"


class TestPromptPatterns:
    def test_custom_rules_and_order(self) -> None:
        patterns = PromptPatterns([("PASSWORD", r"şifre"), (PromptKind.CHALLENGE, r"kod")])
        assert patterns.classify("Şifre:") is PromptKind.PASSWORD
        assert patterns.classify("Doğrulama kodu:") is PromptKind.CHALLENGE
        assert patterns.classify("Kullanıcı:") is PromptKind.UNKNOWN

    def test_unknown_kind_name(self) -> None:
        with pytest.raises(ValueError, match="Unknown prompt kind"):
            PromptPatterns([("NOPE", "x")])

    def test_invalid_regex(self) -> None:
        with pytest.raises(ValueError, match="Invalid prompt pattern"):
            PromptPatterns([("PASSWORD", "(")])


class TestChallengeFromPrompt:
    def test_sms(self) -> None:
        prompt = Prompt(PromptKind.CHALLENGE, "Challenge:", "Code sent by SMS to +90***12")
        assert Challenge.from_prompt(prompt) == Challenge(
            ChallengeKind.SMS, "Challenge:", "Code sent by SMS to +90***12"
        )

    @pytest.mark.parametrize(
        "message", ["Kodunuz +90***12 numaralı telefona gönderildi", "Kısa mesaj ile gelen kod"]
    )
    def test_sms_turkish(self, message: str) -> None:
        prompt = Prompt(PromptKind.CHALLENGE, "Doğrulama kodu:", message)
        assert Challenge.from_prompt(prompt).kind is ChallengeKind.SMS

    def test_otp(self) -> None:
        prompt = Prompt(PromptKind.CHALLENGE, "OTP:", "Open your authenticator app")
        assert Challenge.from_prompt(prompt).kind is ChallengeKind.OTP

    def test_confirm(self) -> None:
        prompt = Prompt(PromptKind.CONFIRM, "Trust it (y/n)?")
        assert Challenge.from_prompt(prompt).kind is ChallengeKind.CONFIRM

    @pytest.mark.parametrize("kind", [PromptKind.UNKNOWN, PromptKind.PASSWORD])
    def test_other(self, kind: PromptKind) -> None:
        assert Challenge.from_prompt(Prompt(kind, "X:")).kind is ChallengeKind.UNKNOWN
