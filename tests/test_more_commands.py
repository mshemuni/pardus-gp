# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the commands added in #27: parsers and client methods, with recorded output."""

from pathlib import Path

import pytest

from fakes import (
    CLI_BUILD,
    FakeRunner,
    ScriptedInteractiveRunner,
    cli_build_runner,
    conversation,
    fixture,
    ui_build_runner,
)
from pardus_gp.auth import UsernameAuth
from pardus_gp.challenge import Challenge
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPCommandFailed,
    GPCommandUnavailable,
    GPNotConnected,
    GPParseError,
    GPTimeout,
)
from pardus_gp.models import (
    ConnectionDetails,
    Directories,
    HostState,
    InfoNode,
    ManualGateway,
    Statistics,
)
from pardus_gp.parser import (
    find_support_file,
    parse_details,
    parse_directories,
    parse_host_state,
    parse_labels,
    parse_manual_gateways,
    parse_notifications,
    parse_statistics,
    parse_welcome_page,
)
from pardus_gp.utils import COLLECT_LOG_TIMEOUT

CONNECTED_STATUS = "GlobalProtect status: Connected\n"


def cli(**outputs: str | BaseException) -> GlobalProtect:
    """Return a CLI-build client; `outputs` keys use ``_`` for spaces and ``__`` for ``--``."""
    runner = cli_build_runner()
    for key, output in outputs.items():
        runner.outputs[key.replace("__", " --").replace("_", "-")] = output
    return GlobalProtect(runner)


def runner_of(client: GlobalProtect) -> FakeRunner:
    runner = client.runner
    assert isinstance(runner, FakeRunner)
    return runner


# ---------------------------------------------------------------- parsers


class TestDetails:
    def test_disconnected(self) -> None:
        details = parse_details(fixture("show--details", CLI_BUILD))
        assert details == ConnectionDetails(fields=details.fields)
        assert list(details.fields) == [
            "Gateway Name",
            "Gateway Description",
            "Assigned IP Address",
            "Gateway IP Address",
            "Gateway Location",
            "Protocol",
            "Uptime(sec)",
        ]

    def test_connected(self) -> None:
        # Recorded while connected (terminal copy, #34): the location stays empty.
        details = parse_details(fixture("show--details-connected-terminal", CLI_BUILD))
        assert details == ConnectionDetails(
            gateway_name="vpn.example.com",
            gateway_description="SOME_DESCRIPTION",
            assigned_ip="10.0.0.5",
            gateway_ip="192.0.2.10",
            gateway_location=None,
            protocol="IPSec",
            uptime=12,
            fields=details.fields,
        )

    def test_unknown_label(self) -> None:
        output = (
            "Gateway Name: GW_EXAMPLE\nGateway Description: Main\n"
            "Assigned IP Address: 10.0.0.5\nGateway IP Address: 192.0.2.1\n"
            "Gateway Location: Ankara\nProtocol: IPSec\nUptime(sec): 3725\nNew Label: x\n"
        )
        details = parse_details(output)
        assert details.gateway_name == "GW_EXAMPLE"
        assert details.assigned_ip == "10.0.0.5"
        assert details.protocol == "IPSec"
        assert details.uptime == 3725
        assert details.fields["New Label"] == "x"

    def test_odd_uptime(self) -> None:
        assert parse_details("Uptime(sec): soon\n").uptime is None

    def test_nothing_known(self) -> None:
        with pytest.raises(GPParseError):
            parse_details("Hello\n")

    def test_labels(self) -> None:
        assert parse_labels("  A: 1 \nno colon\nB:\n") == {"A": "1", "B": ""}


class TestStatistics:
    def test_disconnected(self) -> None:
        stats = parse_statistics(fixture("show--statistics", CLI_BUILD))
        assert stats == Statistics(fields=stats.fields)

    def test_connected(self) -> None:
        # Recorded while connected (terminal copy, #34), 12 s after connecting: all zero.
        output = fixture("show--statistics-connected-terminal", CLI_BUILD)
        assert parse_statistics(output) == Statistics(0, 0, 0, 0, 0, 0, parse_labels(output))

    def test_numbers(self) -> None:
        output = (
            "Bytes In: 1,234\nBytes Out: 99\nPackets In: 3\nPacket Out: 4\n"
            "Packet In Error: 0\nPacket Out Error: 1\n"
        )
        assert parse_statistics(output) == Statistics(1234, 99, 3, 4, 0, 1, parse_labels(output))

    def test_nothing_known(self) -> None:
        with pytest.raises(GPParseError):
            parse_statistics("")


class TestHostState:
    def test_not_available(self) -> None:
        assert parse_host_state(fixture("show--host-state", CLI_BUILD)) is None

    def test_report(self) -> None:
        state = parse_host_state(fixture("show--host-state-report", CLI_BUILD))
        assert state is not None
        assert [node.name for node in state.report] == ["generate-time", "categories"]
        assert state.report[0].value == "12/14/2026 14:32:01"
        assert state.find("host-name") == InfoNode("host-name", "host.example.com")
        assert state.find("anti-malware") == InfoNode("anti-malware", None, (InfoNode("list", ""),))
        drives = state.find("drives")
        assert drives is not None
        assert [entry.children[0].value for entry in drives.children] == ["/", "All"]
        assert state.find("nothing") is None

    def test_nesting(self) -> None:
        output = "a\n  b: 1\n    c: 2\n  d\ne: 3\n"
        assert parse_host_state(output) == HostState(
            (
                InfoNode("a", None, (InfoNode("b", "1", (InfoNode("c", "2"),)), InfoNode("d"))),
                InfoNode("e", "3"),
            )
        )

    def test_empty(self) -> None:
        with pytest.raises(GPParseError):
            parse_host_state("\n\n")


class TestSimpleShows:
    def test_notifications(self) -> None:
        assert parse_notifications(fixture("show--notification", CLI_BUILD)) == ()
        assert parse_notifications(" One\n\nTwo \n") == ("One", "Two")

    def test_welcome_page(self) -> None:
        assert parse_welcome_page(fixture("show--welcome-page", CLI_BUILD)) is None
        assert parse_welcome_page(" Hello \n") == "Hello"
        assert parse_welcome_page("   ") is None

    def test_directories(self) -> None:
        assert parse_directories(fixture("show--gp-dir", CLI_BUILD)) == Directories(
            Path("/opt/paloaltonetworks/globalprotect"), Path("/home/pardus/.GlobalProtect")
        )
        with pytest.raises(GPParseError):
            parse_directories("GlobalProtect Working Directory: /opt\n")

    def test_support_file(self) -> None:
        assert find_support_file(fixture("collect-log", CLI_BUILD)) == Path(
            "/home/pardus/.GlobalProtect/GlobalProtectLogs.tgz"
        )
        assert find_support_file("Collection Complete\n") is None


class TestManualGateways:
    def test_empty(self) -> None:
        assert parse_manual_gateways(fixture("show--manual-gateway", CLI_BUILD)) == ()

    def test_one(self) -> None:
        assert parse_manual_gateways(fixture("show--manual-gateway-one", CLI_BUILD)) == (
            ManualGateway("GW_EXAMPLE", "ssl-vpn.example.gov.tr"),
        )

    def test_connected(self) -> None:
        # Recorded while connected (terminal copy, #34): the Preferred column is empty.
        output = fixture("show--manual-gateway-connected-terminal", CLI_BUILD)
        assert parse_manual_gateways(output) == (
            ManualGateway("SOME_DESCRIPTION", "vpn.example.com", preferred=False),
        )

    def test_preferred_and_spaces(self) -> None:
        output = (
            "Name                Address            Preferred\n"
            "-------------------------------------------------\n"
            "Main Office         gw1.example.com    yes\n"
            "Backup              gw2.example.com    no\n"
            "Half                                   yes\n"
            "\n"
        )
        assert parse_manual_gateways(output) == (
            ManualGateway("Main Office", "gw1.example.com", preferred=True),
            ManualGateway("Backup", "gw2.example.com", preferred=False),
        )

    def test_no_header(self) -> None:
        with pytest.raises(GPParseError):
            parse_manual_gateways("nothing\n")


# ---------------------------------------------------------------- client


class TestShowMethods:
    def test_recorded(self) -> None:
        client = cli(
            show__details=fixture("show--details", CLI_BUILD),
            show__statistics=fixture("show--statistics", CLI_BUILD),
            show__host_state=fixture("show--host-state", CLI_BUILD),
            show__notification=fixture("show--notification", CLI_BUILD),
            show__welcome_page=fixture("show--welcome-page", CLI_BUILD),
            show__manual_gateway=fixture("show--manual-gateway-one", CLI_BUILD),
            show__gp_dir=fixture("show--gp-dir", CLI_BUILD),
        )
        assert client.details().uptime is None
        assert client.statistics().bytes_in is None
        assert client.host_state() is None
        assert client.notifications() == ()
        assert client.welcome_page() is None
        assert client.manual_gateways()[0].name == "GW_EXAMPLE"
        assert client.directories().user == Path("/home/pardus/.GlobalProtect")

    def test_host_state_category(self) -> None:
        client = cli()
        runner_of(client).outputs["show --host-state host-info"] = fixture(
            "show--host-state-report", CLI_BUILD
        )
        state = client.host_state("host-info")
        assert state is not None
        assert state.find("os-vendor") == InfoNode("os-vendor", "Linux")

    def test_bad_category(self) -> None:
        with pytest.raises(ValueError, match="host-state category"):
            cli().host_state("everything")

    @pytest.mark.parametrize(
        "method",
        ["details", "statistics", "host_state", "notifications", "welcome_page", "directories"],
    )
    def test_ui_build(self, method: str) -> None:
        with pytest.raises(GPCommandUnavailable):
            getattr(GlobalProtect(ui_build_runner()), method)()


class TestCollectLog:
    def test_recorded(self) -> None:
        client = cli(collect_log=fixture("collect-log", CLI_BUILD))
        assert client.collect_log() == Path("/home/pardus/.GlobalProtect/GlobalProtectLogs.tgz")
        assert runner_of(client).calls[-1] == (("collect-log",), COLLECT_LOG_TIMEOUT)

    def test_no_path(self) -> None:
        with pytest.raises(GPCommandFailed):
            cli(collect_log="Start collecting...\n").collect_log()


class TestResubmitHip:
    def test_recorded(self) -> None:
        client = cli(resubmit_hip=fixture("resubmit-hip", CLI_BUILD))
        assert "successful" in client.resubmit_hip().stdout

    def test_other_text(self) -> None:
        with pytest.raises(GPCommandFailed):
            cli(resubmit_hip="Something else\n").resubmit_hip()

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).resubmit_hip()


class TestSetLog:
    @pytest.mark.parametrize("level", ["debug", "dump"])
    def test_level(self, level: str) -> None:
        client = cli()
        runner_of(client).outputs[f"set-log --level {level}"] = fixture(
            "set-log--level-debug", CLI_BUILD
        )  # recorded while connected (#35); dump is assumed to answer the same
        client.set_log(level)
        assert runner_of(client).calls[-1][0] == ("set-log", "--level", level)

    def test_no_success_text(self) -> None:
        client = cli()
        runner_of(client).outputs["set-log --level debug"] = "Something else.\n"
        with pytest.raises(GPCommandFailed):
            client.set_log("debug")

    def test_bad_level(self) -> None:
        with pytest.raises(ValueError, match="log level"):
            cli().set_log("info")

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).set_log("debug")


class TestPreferredGateway:
    @pytest.mark.parametrize(
        ("name", "reason"),
        [
            ("set-preferred-gateway--name", "Invalid response from PanGPA."),
            ("set-preferred-gateway--name-connected", "Invalid response from PanGPA."),
            ("set-preferred-gateway", "Cannot find gateway name info, please try again..."),
        ],
    )
    def test_recorded_failures(self, name: str, reason: str) -> None:
        client = cli()
        runner_of(client).outputs["set-preferred-gateway --name GW_EXAMPLE"] = fixture(
            name, CLI_BUILD
        )
        with pytest.raises(GPCommandFailed) as info:
            client.set_preferred_gateway("GW_EXAMPLE")
        assert info.value.reason == reason

    def test_success_shape(self) -> None:
        client = cli()
        runner_of(client).outputs["set-preferred-gateway --name GW_EXAMPLE"] = "\n"
        client.set_preferred_gateway("GW_EXAMPLE")

    @pytest.mark.parametrize(("value", "error"), [(1, TypeError), ("-x", ValueError)])
    def test_bad_name(self, value: object, error: type[Exception]) -> None:
        with pytest.raises(error):
            cli().set_preferred_gateway(value)  # type: ignore[arg-type]

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).set_preferred_gateway("GW")


class TestLaunchUi:
    def test_cli_build_rejects(self) -> None:
        client = cli(launch_ui=fixture("launch-ui", CLI_BUILD))
        runner_of(client).outputs["launch-ui --recover"] = fixture("launch-ui--recover", CLI_BUILD)
        with pytest.raises(GPCommandUnavailable):
            client.launch_ui()
        with pytest.raises(GPCommandUnavailable):
            client.launch_ui(recover=True)

    def test_ui_build(self) -> None:
        runner = ui_build_runner()
        runner.outputs["launch-ui"] = ""
        GlobalProtect(runner).launch_ui()

    def test_bad_recover(self) -> None:
        with pytest.raises(TypeError):
            cli().launch_ui(recover="yes")  # type: ignore[arg-type]


class TestRediscoverNetwork:
    def client(
        self, status: str, steps: list[str] | None = None, final: str = "Connected\n"
    ) -> GlobalProtect:
        runner = cli_build_runner()
        runner.outputs["show --status"] = status
        runner.outputs["disconnect"] = "GlobalProtect Status: Disconnected\n"
        return GlobalProtect(
            runner,
            interactive_runner=ScriptedInteractiveRunner(
                steps or [],
                final,
                by_command={"disconnect": ([], "GlobalProtect Status: Disconnected\n")},
            ),
        )

    def test_refused_while_disconnected(self) -> None:
        # Recorded (#27): while disconnected it never ends and leaves "Discovering network...".
        client = self.client(fixture("show--status", CLI_BUILD))
        with pytest.raises(GPNotConnected, match="Disconnected"):
            client.rediscover_network()
        runner = client.interactive_runner
        assert isinstance(runner, ScriptedInteractiveRunner)
        assert runner.calls == []

    def test_connected(self) -> None:
        client = self.client(CONNECTED_STATUS, final="Discovering network...\nConnected\n")
        assert "Connected" in client.rediscover_network().stdout

    def test_recorded_otp(self) -> None:
        # Recorded while connected (terminal copy, #34): it disconnects, then asks only the OTP.
        steps, final = conversation(
            fixture("rediscover-network-terminal", CLI_BUILD), "OTP Kodunu Giriniz:"
        )
        client = self.client(CONNECTED_STATUS, steps, final)
        challenges: list[Challenge] = []

        def answer(challenge: Challenge) -> str:
            challenges.append(challenge)
            return "123456"

        result = client.rediscover_network(on_challenge=answer)
        assert result.stdout.endswith("Connected\n")
        assert [challenge.prompt for challenge in challenges] == ["OTP Kodunu Giriniz:"]
        runner = client.interactive_runner
        assert isinstance(runner, ScriptedInteractiveRunner)
        assert runner.answers == ["123456"]

    def test_asks_like_connect(self) -> None:
        client = self.client(CONNECTED_STATUS, ["username: ", "Password: "], "\nConnected\n")
        client.rediscover_network(auth=UsernameAuth("ali", "pw"))
        runner = client.interactive_runner
        assert isinstance(runner, ScriptedInteractiveRunner)
        assert runner.answers == ["ali", "pw"]

    def test_no_connected_line(self) -> None:
        with pytest.raises(GPCommandFailed):
            self.client(CONNECTED_STATUS, final="Discovering network...\n").rediscover_network()

    def test_timeout_disconnects(self) -> None:
        client = self.client(CONNECTED_STATUS)
        runner = client.interactive_runner
        assert isinstance(runner, ScriptedInteractiveRunner)
        runner.by_command["rediscover-network"] = ([], "")

        def boom(*args: object, **kwargs: object) -> None:
            raise GPTimeout("rediscover-network", 1.0)

        original = runner.run_interactive

        def run(args, **kwargs):  # type: ignore[no-untyped-def]
            if args[0] == "rediscover-network":
                boom()
            return original(args, **kwargs)

        runner.run_interactive = run  # type: ignore[method-assign]
        with pytest.raises(GPTimeout):
            client.rediscover_network()
        assert [call[0][0] for call in runner.calls] == ["disconnect"]

    def test_ui_build(self) -> None:
        with pytest.raises(GPCommandUnavailable):
            GlobalProtect(ui_build_runner()).rediscover_network()
