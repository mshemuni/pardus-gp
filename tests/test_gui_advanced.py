# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.gui.advanced: the desktop app's Advanced page without GTK (#53)."""

from pathlib import Path

import pytest

from fakes import CLI_BUILD, FakeRunner, ScriptedInteractiveRunner, fixture
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPCommandFailed
from pardus_gp.gui.advanced import (
    AdvancedModel,
    Kind,
    node_label,
)
from pardus_gp.gui.model import Confirm, Question
from pardus_gp.keyring import PasswordKeyring
from pardus_gp.models import CommandResult, InfoNode
from pardus_gp.parser import clean_output
from test_cli import remember
from test_gui_model import Host
from test_keyring import MemoryStore

CONNECTED = "\nConnected\n"


def recorded(name: str) -> str:
    return clean_output(fixture(name, CLI_BUILD))


OUTPUTS: dict[str, str | CommandResult | BaseException] = {
    "help": recorded("help"),
    "show --version": recorded("show--version"),
    "show --status": "GlobalProtect status: Connected\n",
    "show --details": recorded("show--details-connected-terminal"),
    "show --statistics": recorded("show--statistics-connected-terminal"),
    "show --host-state": recorded("show--host-state-report"),
    "show --manual-gateway": recorded("show--manual-gateway-one"),
    "show --notification": recorded("show--notification"),
    "show --welcome-page": recorded("show--welcome-page"),
    "show --error": recorded("show--error-none"),
    "show --gp-dir": recorded("show--gp-dir"),
    "show --ssl-only": recorded("show--ssl-only"),
    "resubmit-hip": recorded("resubmit-hip"),
    "collect-log": recorded("collect-log"),
    "set-log --level dump": recorded("set-log--level-debug"),
    "set-preferred-gateway --name GW_EXAMPLE": "Preferred gateway set.\n",  # not recorded yet
    "set-config --ssl-only yes": "\n",
}


def make_model(
    outputs: dict[str, str | CommandResult | BaseException] | None = None,
    *,
    by_command: dict[str, tuple[list[str], str]] | None = None,
    keyring: PasswordKeyring | None = None,
) -> tuple[AdvancedModel, FakeRunner, ScriptedInteractiveRunner]:
    runner = FakeRunner({**OUTPUTS, **(outputs or {})})
    interactive = ScriptedInteractiveRunner([], CONNECTED, by_command=by_command)
    client = GlobalProtect(runner, interactive_runner=interactive, session_wait=0.5)
    model = AdvancedModel(client, keyring or PasswordKeyring(MemoryStore()))
    return model, runner, interactive


def calls(runner: FakeRunner) -> list[str]:
    return [" ".join(args) for args, _timeout in runner.calls]


class TestItems:
    def test_views_then_actions_as_in_the_tui(self) -> None:
        model, _, _ = make_model()
        assert [item.id for item in model.views] == [
            "details",
            "statistics",
            "host-state",
            "gateways",
            "notifications",
            "welcome-page",
            "last-error",
            "directories",
            "about",
        ]
        assert [item.id for item in model.actions] == [
            "ssl-only",
            "rediscover",
            "resubmit-hip",
            "client-log",
            "collect-log",
            "import-certificate",
            "remove-user",
        ]
        assert model.item("ssl-only").reads  # shows the setting, changed by buttons
        assert all(item.help and item.choices for item in model.actions if not item.reads)
        assert [value for _label, value in model.item("client-log").choices] == ["debug", "dump"]

    def test_read_when_first_shown(self) -> None:
        model, _, _ = make_model()
        assert model.current == "details"
        assert model.show("statistics") is True
        assert model.show("statistics") is False  # read once; F5 reads again
        assert model.can_refresh
        assert model.show("rediscover") is False  # an action: nothing to read
        assert not model.can_refresh


class TestViews:
    @pytest.mark.parametrize(
        ("item", "expected"),
        [
            ("details", "Assigned address: 10.0.0.5"),
            ("statistics", "Bytes"),
            ("notifications", "No notifications."),
            ("welcome-page", "No welcome page."),
            ("last-error", "No error remembered."),
            ("directories", "User directory:"),
            ("about", "GlobalProtect 6.2.8-1057"),
        ],
    )
    def test_text_views(self, item: str, expected: str) -> None:
        model, _, _ = make_model()
        read = model.read(item)
        assert expected in read.text
        assert not read.error

    def test_error_is_the_text(self) -> None:
        failure = GPCommandFailed("show --statistics", 1, "", reason="boom")
        model, _, _ = make_model({"show --statistics": failure})
        read = model.read("statistics")
        assert read.error
        assert "boom" in read.text

    def test_host_state_tree(self) -> None:
        model, _, _ = make_model()
        read = model.read("host-state")
        labels = [node_label(node) for node in read.nodes]
        assert any(label.startswith("generate-time: ") for label in labels)
        assert any(node.children for node in read.nodes)  # a branch

    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            (recorded("show--host-state"), "No host information has been collected."),
            (GPCommandFailed("show --host-state", 1, "", "boom"), "boom"),
        ],
    )
    def test_host_state_without_report(self, output: str | BaseException, expected: str) -> None:
        model, _, _ = make_model({"show --host-state": output})
        read = model.read("host-state")
        assert expected in read.text
        assert read.nodes == ()

    def test_node_label(self) -> None:
        assert node_label(InfoNode("os", "Linux")) == "os: Linux"
        assert node_label(InfoNode("network", children=(InfoNode("x"),))) == "network"

    def test_gateways(self) -> None:
        model, _, _ = make_model()
        read = model.read("gateways")
        assert [gateway.name for gateway in read.gateways] == ["GW_EXAMPLE"]
        assert "GW_EXAMPLE" in read.labels[0]

    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            ("Name  Address  Preferred\n---\n", "No manual gateways."),
            (GPCommandFailed("show --manual-gateway", 1, "", "boom"), "boom"),
        ],
    )
    def test_no_gateways(self, output: str | BaseException, expected: str) -> None:
        model, _, _ = make_model({"show --manual-gateway": output})
        read = model.read("gateways")
        assert expected in read.text
        assert read.gateways == ()

    def test_ssl_only_locked(self) -> None:
        model, _, _ = make_model()
        read = model.read("ssl-only")
        assert "does not allow" in read.text
        assert (read.can_turn_on, read.can_turn_off) == (False, False)

    @pytest.mark.parametrize(
        ("output", "on", "off"), [("no\n", True, False), ("yes\n", False, True)]
    )
    def test_ssl_only_changeable(self, output: str, on: bool, off: bool) -> None:
        model, _, _ = make_model({"show --ssl-only": output})
        read = model.read("ssl-only")
        assert (read.can_turn_on, read.can_turn_off) == (on, off)


class TestActions:
    @pytest.mark.parametrize(
        ("item", "value", "question", "command", "message"),
        [
            (
                "resubmit-hip",
                "",
                "Send the HIP report again?",
                "resubmit-hip",
                "HIP report sent.",
            ),
            (
                "client-log",
                "dump",
                "Set GlobalProtect's log level to dump?",
                "set-log --level dump",
                "GlobalProtect's log level is now dump.",
            ),
            (
                "collect-log",
                "",
                "Save a support archive?",
                "collect-log",
                "Support archive saved: /home/pardus/.GlobalProtect/GlobalProtectLogs.tgz",
            ),
            (
                "gateways",
                "GW_EXAMPLE",
                "Make GW_EXAMPLE the preferred gateway?",
                "set-preferred-gateway --name GW_EXAMPLE",
                "Preferred gateway: GW_EXAMPLE",
            ),
            (
                "ssl-only",
                "on",
                "Turn SSL only on?",
                "set-config --ssl-only yes",
                "SSL only turned on",
            ),
        ],
    )
    def test_ask_then_run(
        self, item: str, value: str, question: str, command: str, message: str
    ) -> None:
        model, runner, _ = make_model()
        request = model.request(item, value)
        assert request.question == Confirm("", question)
        assert request.busy.endswith("…")
        assert request.reload is (item in ("gateways", "ssl-only"))
        outcome = model.run(request, Host([]))
        assert outcome.message.startswith(message)
        assert not outcome.error
        assert command in calls(runner)

    def test_ssl_only_off_question(self) -> None:
        model, _, _ = make_model()
        assert model.request("ssl-only", "off").question.question == "Turn SSL only off?"

    def test_action_error(self) -> None:
        failure = GPCommandFailed("resubmit-hip", 1, "", reason="boom")
        model, _, _ = make_model({"resubmit-hip": failure})
        outcome = model.run(model.request("resubmit-hip"), Host([]))
        assert outcome.error
        assert "boom" in outcome.message

    def test_rediscover_asks_for_the_otp(self) -> None:
        model, _, interactive = make_model(
            by_command={"rediscover-network": (["OTP: "], CONNECTED)}
        )
        request = model.request("rediscover")
        assert request.question.question == "Drop the tunnel and connect again?"
        host = Host(["123456"])
        outcome = model.run(request, host)
        assert outcome.message == "Connected again after rediscovering the network."
        assert isinstance(host.asked[0], Question)
        assert interactive.answers == ["123456"]

    def test_remove_saved_credentials(self) -> None:
        remember("vpn.example.com")
        keyring = PasswordKeyring(MemoryStore())
        keyring.save("vpn.example.com", "ali", "secret")
        removed: tuple[list[str], str] = ([], "Saved user credentials removed successfully\n")
        model, _, _ = make_model(keyring=keyring, by_command={"remove-user": removed})
        request = model.request("remove-user")
        assert request.question.question == "Clear the saved credentials and disconnect?"
        outcome = model.run(request, Host([]))
        assert outcome.message == "Saved credentials cleared."
        assert keyring.lookup("vpn.example.com", "ali") is None

    def test_import_certificate(self, tmp_path: Path) -> None:
        certificate = tmp_path / "me.p12"
        certificate.write_bytes(b"not really")
        imported = (["Passphrase: "], "Import certificate is successful\n")
        model, _, _ = make_model(by_command={"import-certificate": imported})
        assert model.check_certificate("  ") == "Type the certificate file to import."
        assert model.check_certificate(str(certificate)) is None
        missing = model.run(model.request("import-certificate", str(tmp_path / "no.p12")), Host([]))
        assert missing.error
        request = model.request("import-certificate", f" {certificate} ")
        assert request.question.question == f"Import the certificate {certificate}?"
        host = Host(["pass"])
        outcome = model.run(request, host)
        assert outcome.message == "Certificate imported."
        assert isinstance(host.asked[0], Question) and host.asked[0].secret

    def test_every_item_kind_is_drawn(self) -> None:
        model, _, _ = make_model()
        assert {item.kind for item in model.items} == set(Kind)
