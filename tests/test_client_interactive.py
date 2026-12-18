# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for GlobalProtect's interactive commands: connect, disconnect, import_certificate, MFA."""

import contextlib
from pathlib import Path

import pytest

from fakes import (
    CLI_BUILD,
    FakeRunner,
    ScriptedInteractiveRunner,
    conversation,
    fixture,
    ui_build_runner,
)
from pardus_gp.auth import CertificateAuth, SAMLAuth, UsernameAuth
from pardus_gp.challenge import CONNECT_PROMPTS, Challenge, ChallengeKind
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPAuthError,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPCommandFailed,
    GPCommandUnavailable,
    GPNotConnected,
    GPOtherUser,
    GPPortalChanged,
    GPTimeout,
)
from pardus_gp.runner import PtyRunner

CLI_HELP = (
    "  connect --portal <gp-portal>\n  disconnect\n  import-certificate\n  remove-user\n"
    "  show --status\n"
)
# What follows the last answered prompt: the answer ends its line, then the client reports
# (#11, #18).
CONNECTED = "\nConnecting...\nConnected\n"
DISCONNECTED = "\nGlobalProtect Status: Disconnected\n"
REMOVE_USER = conversation(fixture("remove-user-yes", CLI_BUILD), "(y/n)?")


def remember(portal: str) -> None:
    """Write a pangpa.xml whose last-used portal is `portal` into the (test) home folder."""
    settings = Path.home() / ".GlobalProtect" / "pangpa.xml"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        f"<GlobalProtect><Settings><LastUrl>{portal}</LastUrl></Settings>"
        f"<Settings\\{portal}><username>ali</username></Settings\\{portal}></GlobalProtect>"
    )


def cli_client(steps: list[str], final: str = CONNECTED, **kwargs: object) -> GlobalProtect:
    return GlobalProtect(
        FakeRunner({"help": CLI_HELP}),
        interactive_runner=ScriptedInteractiveRunner(steps, final),
        **kwargs,  # type: ignore[arg-type]
    )


def scripted(client: GlobalProtect) -> ScriptedInteractiveRunner:
    runner = client.interactive_runner
    assert isinstance(runner, ScriptedInteractiveRunner)
    return runner


class Handler:
    """Records challenges and answers them from a list (None = cancel)."""

    def __init__(self, *answers: str | None) -> None:
        self.answers = list(answers)
        self.challenges: list[Challenge] = []

    def __call__(self, challenge: Challenge) -> str | None:
        self.challenges.append(challenge)
        return self.answers.pop(0)


class TestConnect:
    def test_username_password_and_sms(self) -> None:
        client = cli_client(
            ["username: ", "Password: ", "Code sent by SMS to +90***12\nChallenge: "],
            connect_timeout=60,
        )
        handler = Handler("424242")
        result = client.connect(
            "vpn.example.com", auth=UsernameAuth("ali", "s3cret"), on_challenge=handler
        )
        runner = scripted(client)
        assert runner.calls == [
            (("connect", "--portal", "vpn.example.com", "--username", "ali"), 60)
        ]
        assert runner.answers == ["ali", "s3cret", "424242"]
        assert [c.kind for c in handler.challenges] == [ChallengeKind.SMS]
        assert handler.challenges[0].message == "Code sent by SMS to +90***12"
        assert result.stdout.endswith("Connected\n")

    def test_wrong_code_is_asked_again(self) -> None:
        client = cli_client(["Password: ", "OTP: ", "Wrong code\nOTP: "])
        handler = Handler("111111", "222222")
        client.connect("vpn.example.com", auth=UsernameAuth("ali", "pw"), on_challenge=handler)
        assert [c.message for c in handler.challenges] == ["", "Wrong code"]
        assert scripted(client).answers == ["pw", "111111", "222222"]

    def test_rejected_password(self) -> None:
        client = cli_client(["Password: ", "Login failed\nPassword: "])
        with pytest.raises(GPAuthError) as info:
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "wrong"))
        assert info.value.code == "auth_failed"

    @pytest.mark.parametrize(
        "header",
        [
            "vpn.example.com - Authentication Failed. Enter login credentials\n",  # same host
            "",  # no host named: all prompts count as one host
        ],
    )
    def test_rejected_by_the_same_host(self, header: str) -> None:
        client = cli_client(
            [
                "vpn.example.com - Enter login credentials\nUsername(ali): ",
                "Password: ",
                header + "Username(ali): ",
            ]
        )
        with pytest.raises(GPAuthError):
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "wrong"))
        assert scripted(client).answers == ["ali", "wrong"]

    def test_rejected_by_the_gateway(self) -> None:
        # The gateway may ask once after the portal (#19), but not twice.
        again = "gw.example.com - Authentication Failed. Enter login credentials\n"
        client = cli_client(
            [
                "vpn.example.com - Enter login credentials\nUsername: ",
                "Password: ",
                "Discovering network...\n" + again + "Username(ali): ",
                "Password: ",
                again + "Username(ali): ",
            ]
        )
        with pytest.raises(GPAuthError):
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "wrong"))
        assert scripted(client).answers == ["ali", "wrong", "ali", "wrong"]

    def test_no_handler(self) -> None:
        client = cli_client(["Password: ", "OTP: "])
        with pytest.raises(GPChallengeRequired) as info:
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "pw"))
        assert info.value.prompt == "OTP:"

    def test_cancelled(self) -> None:
        client = cli_client(["OTP: "])
        with pytest.raises(GPChallengeCancelled) as info:
            client.connect("vpn.example.com", on_challenge=Handler(None))
        assert info.value.code == "challenge_cancelled"

    def test_certificate_question_is_never_auto_accepted(self) -> None:
        client = cli_client(["The portal certificate is not trusted.\nContinue (y/n)? "])
        handler = Handler("n")
        client.connect("vpn.example.com", on_challenge=handler)
        assert handler.challenges[0].kind is ChallengeKind.CONFIRM
        assert scripted(client).answers == ["n"]

    def test_missing_credentials_go_to_the_handler(self) -> None:
        client = cli_client(["username: "])
        handler = Handler("ali")
        client.connect("vpn.example.com", on_challenge=handler)
        assert handler.challenges[0].kind is ChallengeKind.UNKNOWN

    def test_default_auth_and_gateway(self) -> None:
        client = cli_client(["username: "], auth=SAMLAuth("ali"))
        client.connect(gateway="gw.example.com")
        assert scripted(client).calls[0][0] == (
            "connect",
            "--gateway",
            "gw.example.com",
            "--username",
            "ali",
        )

    def test_portal_and_gateway(self) -> None:
        client = cli_client([])
        client.connect("vpn.example.com", gateway="10.0.0.1")
        assert scripted(client).calls[0][0] == (
            "connect",
            "--portal",
            "vpn.example.com",
            "--gateway",
            "10.0.0.1",
        )

    def test_certificate_auth_imports_first(self, tmp_path: Path) -> None:
        cert = tmp_path / "me.p12"
        cert.write_bytes(b"x")
        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(
                [],
                "Connected\n",
                by_command={
                    "import-certificate": (
                        ["Please input passcode: "],
                        "Import certificate is successful.\n",
                    )
                },
            ),
        )
        client.connect("vpn.example.com", auth=CertificateAuth(cert, "pw"))
        assert [call[0][0] for call in scripted(client).calls] == ["import-certificate", "connect"]
        assert scripted(client).answers == ["pw"]

    @pytest.mark.parametrize(
        ("portal", "gateway"), [(None, None), ("--evil", None), ("a b", None), (None, "")]
    )
    def test_bad_hosts(self, portal: str | None, gateway: str | None) -> None:
        with pytest.raises(ValueError):
            cli_client([]).connect(portal, gateway=gateway)

    def test_ui_build_cannot_connect(self) -> None:
        client = GlobalProtect(ui_build_runner(), interactive_runner=ScriptedInteractiveRunner([]))
        with pytest.raises(GPCommandUnavailable) as info:
            client.connect("vpn.example.com")
        assert info.value.command == "connect"
        assert scripted(client).calls == []

    def test_error_text_fails(self) -> None:
        # Recorded: the host is not a GlobalProtect portal; exit code 0, error only as text (#7).
        transcript = fixture("connect-untrusted-yes-not-gp", CLI_BUILD)
        question, rest = transcript.split("(y/n)?", 1)
        client = cli_client([question + "(y/n)?"], final=rest)
        with pytest.raises(GPCommandFailed) as info:
            client.connect("vpn.example.com", on_challenge=Handler("y"))
        assert info.value.returncode == 0
        assert info.value.reason == "Cannot connect to GlobalProtect Portal."
        assert scripted(client).answers == ["y"]

    def test_other_user(self) -> None:
        # Recorded as a second user (#62): refused at once, exit code 0; nothing to disconnect.
        client = cli_client([], final=fixture("show--status-other-user", CLI_BUILD))
        with pytest.raises(GPOtherUser) as info:
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "secret"))
        assert info.value.user == "pardus"
        assert [args[0] for args, _timeout in scripted(client).calls] == ["connect"]

    def test_stopped_after_certificate_question(self) -> None:
        # Recorded: "n" to the untrusted-certificate question; exit code 0, nothing after it (#9).
        transcript = fixture("connect-untrusted-no", CLI_BUILD)
        question, echo = transcript.split("(y/n)?", 1)
        client = cli_client([question + "(y/n)?"], final=echo)
        with pytest.raises(GPChallengeCancelled) as info:
            client.connect("portal.invalid", on_challenge=Handler("n"))
        assert info.value.prompt == "Do you want to continue(y/n)?"
        assert scripted(client).answers == ["n"]

    def test_stopped_after_question_without_echo(self) -> None:
        # The PtyRunner turns echo off: the output ends with the question itself.
        client = cli_client(["Do you want to continue(y/n)?"], final="")
        with pytest.raises(GPChallengeCancelled):
            client.connect("vpn.example.com", on_challenge=Handler("n"))

    def test_output_after_question_is_not_a_stop(self) -> None:
        # The client's result decides, not the answer text.
        client = cli_client(["Continue (y/n)? "], final="\nConnected\n")
        result = client.connect("vpn.example.com", on_challenge=Handler("n"))
        assert result.stdout.endswith("Connected\n")

    def test_real_login_remembered(self) -> None:
        # Recorded (terminal copy, #11): credentials remembered, only the OTP is asked, in Turkish.
        steps, final = conversation(
            fixture("connect-login-remembered-terminal", CLI_BUILD), "OTP Kodunu Giriniz:"
        )
        client = cli_client(steps, final=final)
        handler = Handler("123456")
        result = client.connect("vpn.example.com", on_challenge=handler)
        assert [c.kind for c in handler.challenges] == [ChallengeKind.OTP]
        assert handler.challenges[0].prompt == "OTP Kodunu Giriniz:"
        assert handler.challenges[0].message == (
            "Retrieving configuration...\nDiscovering network..."
        )
        assert result.stdout.endswith("Connected\n")

    @staticmethod
    def wrong_otp() -> tuple[list[str], str]:
        # Recorded (#11): after a wrong OTP the client prints this line, no newline.
        return conversation(
            fixture("connect-wrong-otp-terminal", CLI_BUILD),
            "OTP Kodunu Giriniz:",
            "Invalid username or password:",
        )

    @pytest.mark.parametrize("auth", [None, UsernameAuth("ali", "pw")])
    def test_real_wrong_otp_fails_the_login(self, auth: UsernameAuth | None) -> None:
        # #47: the line is never answered, so no password is sent in reply to a wrong code.
        steps, final = self.wrong_otp()
        client = cli_client(steps, final=final)
        handler = Handler("000000", "should not be asked")
        with pytest.raises(GPAuthError) as info:
            client.connect("vpn.example.com", auth=auth, on_challenge=handler)
        assert info.value.code == "auth_failed"
        assert "rejected the login" in str(info.value)
        assert [c.prompt for c in handler.challenges] == ["OTP Kodunu Giriniz:"]
        assert scripted(client).answers == ["000000"]

    def test_rejection_printed_at_the_end(self) -> None:
        # If the client prints the line and exits without waiting, it is the same failure.
        steps, _final = self.wrong_otp()
        client = cli_client(steps[:1], final="\nInvalid username or password\n")
        with pytest.raises(GPAuthError, match="rejected the login"):
            client.connect("vpn.example.com", on_challenge=Handler("000000"))

    def test_rejection_words_only(self) -> None:
        # Other "invalid" texts are not a rejected login.
        client = cli_client(["Invalid token, enter the code again: "], final="\nConnected\n")
        client.connect("vpn.example.com", on_challenge=Handler("123456"))

    def test_real_login_prompts(self) -> None:
        # Recorded (terminal copy, #11): the username prompt shows the previous user.
        steps, _ = conversation(
            fixture("connect-login-terminal", CLI_BUILD),
            "Username(pardus):",
            "Password:",
            "Username(ali):",
            "Password:",
            "OTP Kodunu Giriniz:",
        )
        prompts = [CONNECT_PROMPTS.detect(step) for step in steps]
        assert [(p.kind.name, p.text) for p in prompts if p is not None] == [
            ("USERNAME", "Username(pardus):"),
            ("PASSWORD", "Password:"),
            ("USERNAME", "Username(ali):"),
            ("PASSWORD", "Password:"),
            ("CHALLENGE", "OTP Kodunu Giriniz:"),
        ]
        assert prompts[2] is not None
        assert prompts[2].message.endswith(
            "gw.example.com - Authentication Failed. Enter login credentials"
        )

    def test_real_login_first_connect(self) -> None:
        # Recorded (terminal copy, #11): the gateway asks for the credentials again, then the OTP;
        # a second host asking is not a rejection (#19).
        steps, final = conversation(
            fixture("connect-login-terminal", CLI_BUILD),
            "Username(pardus):",
            "Password:",
            "Username(ali):",
            "Password:",
            "OTP Kodunu Giriniz:",
        )
        client = cli_client(steps, final=final)
        handler = Handler("123456")
        result = client.connect(
            "vpn.example.com", auth=UsernameAuth("ali", "s3cret"), on_challenge=handler
        )
        assert scripted(client).answers == ["ali", "s3cret", "ali", "s3cret", "123456"]
        assert result.stdout.endswith("Connected\n")

    def test_rejected_by_client(self) -> None:
        client = cli_client([], final=fixture("help"))
        with pytest.raises(GPCommandUnavailable):
            client.connect("vpn.example.com")

    @pytest.mark.parametrize("answer", ["12\n34", "12\r"])
    def test_multi_line_answer_refused(self, answer: str) -> None:
        with pytest.raises(ValueError, match="single line"):
            cli_client(["OTP: "]).connect("vpn.example.com", on_challenge=Handler(answer))

    def test_non_string_answer_refused(self) -> None:
        with pytest.raises(TypeError):
            cli_client(["OTP: "]).connect(
                "vpn.example.com",
                on_challenge=lambda challenge: 1234,  # type: ignore[arg-type,return-value]
            )


class TestFailedConnectIsDisconnected:
    """A connect that stops once the client started is followed by a disconnect (#30)."""

    def make(self, steps: list[str], disconnect_final: str = DISCONNECTED) -> GlobalProtect:
        return GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(
                steps, CONNECTED, by_command={"disconnect": ([], disconnect_final)}
            ),
        )

    def commands(self, client: GlobalProtect) -> list[str]:
        return [call[0][0] for call in scripted(client).calls]

    def test_no_handler(self) -> None:
        client = self.make(["OTP: "])
        with pytest.raises(GPChallengeRequired):
            client.connect("vpn.example.com")
        assert self.commands(client) == ["connect", "disconnect"]

    def test_cancelled(self) -> None:
        client = self.make(["OTP: "])
        with pytest.raises(GPChallengeCancelled):
            client.connect("vpn.example.com", on_challenge=Handler(None))
        assert self.commands(client) == ["connect", "disconnect"]

    def test_wrong_otp(self) -> None:
        # #47: the rejected login leaves the agent half-way ("Discovering network..."): clean up.
        client = self.make(["OTP Kodunu Giriniz: ", "\nInvalid username or password:"])
        with pytest.raises(GPAuthError):
            client.connect("vpn.example.com", on_challenge=Handler("000000"))
        assert self.commands(client) == ["connect", "disconnect"]

    def test_rejected_credentials(self) -> None:
        client = self.make(["Password: ", "Password: "])
        with pytest.raises(GPAuthError):
            client.connect("vpn.example.com", auth=UsernameAuth("ali", "wrong"))
        assert self.commands(client) == ["connect", "disconnect"]

    def test_interrupted(self) -> None:
        def interrupt(challenge: Challenge) -> str:
            raise KeyboardInterrupt

        client = self.make(["OTP: "])
        with pytest.raises(KeyboardInterrupt):
            client.connect("vpn.example.com", on_challenge=interrupt)
        assert self.commands(client) == ["connect", "disconnect"]

    def test_timeout(self) -> None:
        class TimingOut(ScriptedInteractiveRunner):
            def run_interactive(self, args, **kwargs):  # type: ignore[no-untyped-def]
                if args[0] == "connect":
                    self.calls.append((tuple(args), kwargs["timeout"]))
                    raise GPTimeout("connect", kwargs["timeout"])
                return super().run_interactive(args, **kwargs)

        runner = TimingOut([], DISCONNECTED)
        client = GlobalProtect(FakeRunner({"help": CLI_HELP}), interactive_runner=runner)
        with pytest.raises(GPTimeout):
            client.connect("vpn.example.com")
        assert [call[0][0] for call in runner.calls] == ["connect", "disconnect"]

    @pytest.mark.parametrize(
        "disconnect_final",
        [
            "Configuration was not downloaded, cannot be disconnected.\n",  # not connected
            "\nError: something\n",  # failed
            "",  # no Disconnected line
        ],
    )
    def test_cleanup_failure_keeps_the_original_error(self, disconnect_final: str) -> None:
        client = self.make(["OTP: "], disconnect_final)
        with pytest.raises(GPChallengeRequired):
            client.connect("vpn.example.com")

    def test_cleanup_passcode_is_not_asked(self) -> None:
        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(
                ["OTP: "], CONNECTED, by_command={"disconnect": (["Passcode: "], DISCONNECTED)}
            ),
        )
        handler = Handler(None)
        with pytest.raises(GPChallengeCancelled):
            client.connect("vpn.example.com", on_challenge=handler)
        assert [c.prompt for c in handler.challenges] == ["OTP:"]

    def test_cleanup_os_error(self) -> None:
        class Broken(ScriptedInteractiveRunner):
            def run_interactive(self, args, **kwargs):  # type: ignore[no-untyped-def]
                if args[0] == "disconnect":
                    raise PermissionError("denied")
                return super().run_interactive(args, **kwargs)

        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}), interactive_runner=Broken(["OTP: "], CONNECTED)
        )
        with pytest.raises(GPChallengeRequired):
            client.connect("vpn.example.com")

    @pytest.mark.parametrize(
        "final", [CONNECTED, "\nError: Cannot connect to GlobalProtect Portal.\n"]
    )
    def test_not_after_success_or_client_error(self, final: str) -> None:
        client = cli_client([], final=final)
        with contextlib.suppress(GPCommandFailed):
            client.connect("vpn.example.com")
        assert self.commands(client) == ["connect"]

    def test_not_before_the_client_starts(self) -> None:
        remember("old.example.com")
        client = self.make([])
        with pytest.raises(GPPortalChanged):
            client.connect("vpn.example.com")
        assert self.commands(client) == []


class TestConnectResult:
    @pytest.mark.parametrize("final", ["", "\nConnecting...\n", "\nDiscovering network...\n"])
    def test_ended_without_connected(self, final: str) -> None:
        client = cli_client(["OTP: "], final=final)
        with pytest.raises(GPCommandFailed) as info:
            client.connect("vpn.example.com", on_challenge=Handler("123456"))
        assert info.value.reason is None
        assert "123456" not in str(info.value)

    def test_error_line_wins(self) -> None:
        client = cli_client([], final="Error: Cannot connect to GlobalProtect Portal.\n")
        with pytest.raises(GPCommandFailed) as info:
            client.connect("vpn.example.com")
        assert info.value.reason == "Cannot connect to GlobalProtect Portal."


class TestDisconnect:
    def test_plain(self) -> None:
        client = cli_client([], DISCONNECTED)
        client.disconnect()
        assert scripted(client).calls == [(("disconnect",), client.timeout)]

    def test_reason_and_ticket_on_command_line(self) -> None:
        client = cli_client([], DISCONNECTED)
        client.disconnect(reason="working offline", ticket="INC-42")
        assert scripted(client).calls[0][0] == (
            "disconnect",
            "--reason",
            "working offline",
            "--ticket",
            "INC-42",
        )

    def test_passcode_answers_the_prompt_never_argv(self) -> None:
        client = cli_client(["Please enter passcode: "], DISCONNECTED)
        client.disconnect(passcode="s3cret")
        runner = scripted(client)
        assert runner.calls[0][0] == ("disconnect",)
        assert runner.prompts[0].kind.name == "PASSPHRASE"
        assert runner.answers == ["s3cret"]

    def test_rejected_passcode(self) -> None:
        client = cli_client(["Passcode: ", "Wrong passcode\nPasscode: "], DISCONNECTED)
        with pytest.raises(GPAuthError):
            client.disconnect(passcode="wrong")

    def test_passcode_asked_without_one_goes_to_handler(self) -> None:
        client = cli_client(["Passcode: "], DISCONNECTED)
        handler = Handler("s3cret")
        client.disconnect(on_challenge=handler)
        assert handler.challenges[0].prompt == "Passcode:"
        assert scripted(client).answers == ["s3cret"]

    def test_other_questions_go_to_handler(self) -> None:
        client = cli_client(["Reason: "], DISCONNECTED)
        handler = Handler("travel")
        client.disconnect(passcode="pw", on_challenge=handler)
        assert scripted(client).answers == ["travel"]

    @pytest.mark.parametrize(
        "final", ["", "\nGlobalProtect Status: Connected\n", "\nGlobalProtect Status: Odd\n"]
    )
    def test_not_reported_disconnected(self, final: str) -> None:
        with pytest.raises(GPCommandFailed):
            cli_client([], final).disconnect()

    def test_reported_disconnected_after_spinner(self) -> None:
        cli_client([], "\r    \rGlobalProtect Status: Disconnected   \n").disconnect()

    def test_nothing_connected(self) -> None:
        # The recorded output without a downloaded configuration (#17).
        client = cli_client([], fixture("disconnect", CLI_BUILD))
        with pytest.raises(GPNotConnected):
            client.disconnect()

    @pytest.mark.parametrize("value", ["", "  ", "--passcode", "a\nb", "a\rb", "a\0b"])
    @pytest.mark.parametrize("option", ["reason", "ticket"])
    def test_bad_option_value(self, option: str, value: str) -> None:
        client = cli_client([], DISCONNECTED)
        with pytest.raises(ValueError, match=f"--{option}"):
            client.disconnect(**{option: value})  # type: ignore[arg-type]
        assert scripted(client).calls == []

    @pytest.mark.parametrize("option", ["reason", "ticket", "passcode"])
    def test_non_string_refused(self, option: str) -> None:
        with pytest.raises(TypeError, match=option):
            cli_client([], DISCONNECTED).disconnect(**{option: 42})  # type: ignore[arg-type]

    @pytest.mark.parametrize("passcode", ["", "a\nb"])
    def test_bad_passcode(self, passcode: str) -> None:
        client = cli_client([], DISCONNECTED)
        with pytest.raises(ValueError):
            client.disconnect(passcode=passcode)
        assert scripted(client).calls == []

    def test_unavailable_on_ui_build(self) -> None:
        client = GlobalProtect(
            ui_build_runner(), interactive_runner=ScriptedInteractiveRunner([], "")
        )
        with pytest.raises(GPCommandUnavailable):
            client.disconnect()
        assert scripted(client).calls == []


class TestPortalChange:
    """A portal other than the remembered one would get its saved password (#21)."""

    def make(self, remove_final: str | None = None) -> GlobalProtect:
        steps, final = REMOVE_USER
        runner = ScriptedInteractiveRunner(
            [],
            "Connected\n",
            by_command={"remove-user": (steps, final if remove_final is None else remove_final)},
        )
        return GlobalProtect(FakeRunner({"help": CLI_HELP}), interactive_runner=runner)

    def commands(self, client: GlobalProtect) -> list[str]:
        return [call[0][0] for call in scripted(client).calls]

    def test_other_portal_is_refused(self) -> None:
        remember("a.example.com")
        client = self.make()
        with pytest.raises(GPPortalChanged) as caught:
            client.connect("b.example.com", auth=UsernameAuth("veli", "pw"))
        assert (caught.value.portal, caught.value.remembered) == ("b.example.com", "a.example.com")
        assert scripted(client).calls == []

    @pytest.mark.parametrize("portal", ["a.example.com", "A.Example.COM"])
    def test_remembered_portal_connects(self, portal: str) -> None:
        remember("a.example.com")
        client = self.make()
        client.connect(portal)
        assert self.commands(client) == ["connect"]

    def test_nothing_remembered_connects(self) -> None:
        client = self.make()
        client.connect("b.example.com")
        assert self.commands(client) == ["connect"]

    def test_no_last_used_portal_connects(self) -> None:
        settings = Path.home() / ".GlobalProtect" / "pangpa.xml"
        settings.parent.mkdir(parents=True)
        settings.write_text("<Settings\\a.example.com><username/></Settings\\a.example.com>")
        client = self.make()
        client.connect("b.example.com")
        assert self.commands(client) == ["connect"]

    def test_gateway_only_is_not_checked(self) -> None:
        remember("a.example.com")
        client = self.make()
        client.connect(gateway="gw.example.com")
        assert self.commands(client) == ["connect"]

    def test_forget_saved_removes_user_first(self) -> None:
        remember("a.example.com")
        client = self.make()
        client.connect("b.example.com", forget_saved=True)
        assert self.commands(client) == ["remove-user", "connect"]
        assert scripted(client).answers == ["y"]

    def test_forget_saved_not_needed_for_the_same_portal(self) -> None:
        remember("a.example.com")
        client = self.make()
        client.connect("a.example.com", forget_saved=True)
        assert self.commands(client) == ["connect"]

    def test_failed_remove_user_stops_the_connect(self) -> None:
        remember("a.example.com")
        client = self.make(remove_final="Something else happened.\n")
        with pytest.raises(GPCommandFailed):
            client.connect("b.example.com", forget_saved=True)
        assert self.commands(client) == ["remove-user"]

    def test_forget_saved_must_be_bool(self) -> None:
        with pytest.raises(TypeError, match="forget_saved"):
            self.make().connect("b.example.com", forget_saved="yes")  # type: ignore[arg-type]


class TestRemoveUser:
    def test_recorded(self) -> None:
        steps, final = REMOVE_USER
        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(steps, final),
        )
        result = client.remove_user()
        assert scripted(client).calls[0][0] == ("remove-user",)
        assert scripted(client).prompts[0].kind.name == "CONFIRM"
        assert "removed successfully" in result.stdout

    def test_other_question_goes_to_handler(self) -> None:
        client = GlobalProtect(
            FakeRunner({"help": CLI_HELP}),
            interactive_runner=ScriptedInteractiveRunner(
                ["Passcode: "], "Saved user credentials removed successfully.\n"
            ),
        )
        handler = Handler("1234")
        client.remove_user(on_challenge=handler)
        assert handler.challenges[0].prompt == "Passcode:"

    def test_unavailable_on_ui_build(self) -> None:
        client = GlobalProtect(
            ui_build_runner(), interactive_runner=ScriptedInteractiveRunner([], "")
        )
        with pytest.raises(GPCommandUnavailable):
            client.remove_user()
        assert scripted(client).calls == []


class TestImportCertificate:
    def make(self, steps: list[str], final: str) -> GlobalProtect:
        return GlobalProtect(
            ui_build_runner(), interactive_runner=ScriptedInteractiveRunner(steps, final)
        )

    def test_success(self, tmp_path: Path) -> None:
        cert = tmp_path / "me.p12"
        cert.write_bytes(b"x")
        client = self.make(["Please input passcode: "], "Import certificate is successful.\n")
        client.import_certificate(cert, "pw")
        assert scripted(client).calls[0][0] == ("import-certificate", "--location", str(cert))
        assert scripted(client).answers == ["pw"]

    def test_passphrase_asked_from_handler(self, tmp_path: Path) -> None:
        cert = tmp_path / "me.p12"
        cert.write_bytes(b"x")
        client = self.make(["Please input passcode: "], "Import certificate is successful.\n")
        handler = Handler("pw")
        client.import_certificate(cert, on_challenge=handler)
        assert handler.challenges[0].prompt == "Please input passcode:"

    def test_failure(self, tmp_path: Path) -> None:
        cert = tmp_path / "me.p12"
        cert.write_bytes(b"x")
        client = self.make(["Please input passcode: "], "Wrong passcode.\n")
        with pytest.raises(GPCommandFailed):
            client.import_certificate(cert, "bad")

    def test_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="Certificate file not found"):
            self.make([], "").import_certificate(tmp_path / "missing.p12")


def test_default_interactive_runner() -> None:
    assert isinstance(GlobalProtect().interactive_runner, PtyRunner)


def test_bad_connect_timeout() -> None:
    with pytest.raises(ValueError, match="Timeout"):
        GlobalProtect(connect_timeout=0)


def test_connect_patterns_are_used() -> None:
    client = cli_client(["Password: "])
    client.connect("vpn.example.com", auth=UsernameAuth("ali", "pw"))
    assert scripted(client).prompts[0].kind.name == "PASSWORD"
    assert CONNECT_PROMPTS.detect("Password: ") is not None


def test_auto_confirm_answers_yes() -> None:
    # For commands the caller already confirmed (e.g. remove_user), yes/no questions get "y".
    client = cli_client(["Do you want to continue(y/n)? "])
    client._interact(
        ["remove-user"],
        auth=None,
        on_challenge=None,
        patterns=CONNECT_PROMPTS,
        timeout=5,
        auto_confirm=True,
    )
    assert scripted(client).answers == ["y"]
