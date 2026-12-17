# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.network: the gateway's DNS settings through NetworkManager (#60)."""

import logging
from collections.abc import Mapping
from pathlib import Path

import pytest

from fakes import (
    CLI_BUILD,
    NMCLI_SHOW_DNS,
    TUNNEL_DNS,
    TUNNEL_SUFFIXES,
    FakeRunner,
    ScriptedInteractiveRunner,
    cli_build_runner,
    fixture,
    nmcli_runner,
)
from pardus_gp import network as network_module
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import GPCommandFailed, GPNotInstalled, GPTimeout
from pardus_gp.models import CommandResult, ConnectionDetails, DnsSettings
from pardus_gp.network import NetworkManager, parse_gateway_dns, parse_nmcli_dns
from pardus_gp.parser import clean_output
from pardus_gp.runner import SubprocessRunner
from pardus_gp.utils import Checker

# The shape PanGPS wrote on the VM (2026-12-16), with documentation addresses. That gateway sent
# no DNS suffix, so the `search` line is as PanGPS's strings suggest (#60), not recorded.
RESOLV = """### Added by GlobalProtect ###
nameserver 10.0.0.53
nameserver 10.0.0.54

### Original Contents ###
nameserver 192.168.122.1
"""
RESOLV_WITH_SUFFIXES = """### Added by GlobalProtect ###
nameserver 10.0.0.53
nameserver 10.0.0.54
search corp.example lab.example

### Original Contents ###
search home.lan
nameserver 192.168.122.1
"""
MODIFY = "device modify gpd0 ipv4.dns 10.0.0.53,10.0.0.54 ipv4.dns-priority 50"
MODIFY_WITH_SUFFIXES = (
    "device modify gpd0 ipv4.dns 10.0.0.53,10.0.0.54 ipv4.dns-search corp.example,lab.example "
    "ipv4.dns-priority 50"
)
REAPPLIED = "Connection successfully reapplied to device 'gpd0'.\n"
BOTH = DnsSettings(TUNNEL_DNS, TUNNEL_SUFFIXES)


def resolv_file(tmp_path: Path, text: str = RESOLV) -> Path:
    path = tmp_path / "resolv.conf"
    path.write_text(text, encoding="utf-8")
    return path


def failed(args: str, returncode: int, stderr: str) -> CommandResult:
    return CommandResult(tuple(args.split()), returncode, stdout="", stderr=stderr)


class TestParseGatewayDns:
    def test_recorded_shape(self) -> None:
        # Only what PanGPS added, not the system's own after "Original Contents".
        assert parse_gateway_dns(RESOLV) == DnsSettings(TUNNEL_DNS)

    def test_suffixes(self) -> None:
        assert parse_gateway_dns(RESOLV_WITH_SUFFIXES) == BOTH

    @pytest.mark.parametrize(
        "line",
        [
            "search corp.example lab.example",
            "search corp.example,lab.example",
            "search\tcorp.example , lab.example  # from the gateway",
            "search corp.example\nsearch lab.example corp.example",
        ],
    )
    def test_suffix_forms(self, line: str) -> None:
        # PanGPS's exact form is not recorded: spaces and commas both separate.
        text = f"### Added by GlobalProtect ###\n{line}\n"
        assert parse_gateway_dns(text) == DnsSettings(suffixes=TUNNEL_SUFFIXES)

    def test_no_marker(self) -> None:
        assert parse_gateway_dns("nameserver 10.0.0.53\nsearch corp.example\n") == DnsSettings()
        assert parse_gateway_dns("") == DnsSettings()

    def test_no_original_contents(self) -> None:
        text = "### Added by GlobalProtect ###\nnameserver 10.0.0.53\n"
        assert parse_gateway_dns(text) == DnsSettings(("10.0.0.53",))

    def test_skips_duplicates_ipv6_comments_and_junk(self) -> None:
        text = (
            "### Added by GlobalProtect ###\n"
            "# nameserver 10.9.9.9\n"
            "nameserver fd00::53\n"
            "nameserver 10.0.0.53 # first\n"
            "  nameserver\t10.0.0.53\n"
            "nameserver 300.1.1.1\n"
            "nameserver --help\n"
            "nameserver 10.0.0.54\n"
            "search -bad corp.example a..b lab.example ~.\n"
        )
        assert parse_gateway_dns(text) == BOTH


class TestParseNmcliDns:
    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            # Recorded on the VM with a dummy tun device (NetworkManager 1.52.1).
            ("10.0.0.53 | 10.0.0.54\ncorp.example | lab.example\n", BOTH),
            ("10.0.0.53\n\n", DnsSettings(("10.0.0.53",))),
            ("\ncorp.example\n", DnsSettings(suffixes=("corp.example",))),
            ("\n\n", DnsSettings()),
            ("", DnsSettings()),
            ("nonsense\n-x\n", DnsSettings()),
        ],
    )
    def test_values(self, output: str, expected: DnsSettings) -> None:
        assert parse_nmcli_dns(output) == expected


class TestCheckers:
    @pytest.mark.parametrize("value", ["10.0.0.53", "192.0.2.1", "255.255.255.255"])
    def test_ipv4(self, value: str) -> None:
        assert Checker.is_ipv4(value)

    @pytest.mark.parametrize(
        "value", ["fd00::53", "10.0.0", "10.0.0.256", "", " 10.0.0.1", 10, None]
    )
    def test_not_ipv4(self, value: object) -> None:
        assert not Checker.is_ipv4(value)

    @pytest.mark.parametrize("value", ["corp.example", "example", "a-b.c_d.example.", "x1.y2"])
    def test_domain(self, value: str) -> None:
        assert Checker.is_domain(value)

    @pytest.mark.parametrize(
        "value", ["", "-x.example", "x-.example", "a..b", ".example", "~.", "a b", "a,b", None]
    )
    def test_not_domain(self, value: object) -> None:
        assert not Checker.is_domain(value)


class TestDnsSettings:
    def test_is_empty(self) -> None:
        assert DnsSettings().is_empty
        assert not DnsSettings(servers=TUNNEL_DNS).is_empty
        assert not DnsSettings(suffixes=TUNNEL_SUFFIXES).is_empty


class TestGatewayDns:
    def test_reads_the_file(self, tmp_path: Path) -> None:
        nm = NetworkManager(FakeRunner({}), resolv_path=resolv_file(tmp_path, RESOLV_WITH_SUFFIXES))
        assert nm.gateway_dns() == BOTH

    def test_missing_file(self, tmp_path: Path) -> None:
        nm = NetworkManager(FakeRunner({}), resolv_path=tmp_path / "nope")
        assert nm.gateway_dns() == DnsSettings()

    def test_too_large(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(network_module, "GP_RESOLV_MAX_BYTES", 10)
        nm = NetworkManager(FakeRunner({}), resolv_path=resolv_file(tmp_path))
        assert nm.gateway_dns() == DnsSettings()

    def test_not_utf8(self, tmp_path: Path) -> None:
        path = tmp_path / "resolv.conf"
        path.write_bytes(b"\xff\xfe" + RESOLV.encode())
        assert NetworkManager(FakeRunner({}), resolv_path=path).gateway_dns() == DnsSettings(
            TUNNEL_DNS
        )


class TestApply:
    def test_servers(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        runner = nmcli_runner({MODIFY: REAPPLIED})
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path))
        with caplog.at_level(logging.INFO, logger="pardus_gp"):
            assert nm.apply_gateway_dns() == DnsSettings(TUNNEL_DNS)
        assert runner.calls == [(tuple(MODIFY.split()), 10.0)]
        assert "gateway DNS applied to gpd0: servers 10.0.0.53, 10.0.0.54, suffixes -" in (
            caplog.text
        )

    def test_servers_and_suffixes(self, tmp_path: Path) -> None:
        runner = nmcli_runner({MODIFY_WITH_SUFFIXES: REAPPLIED})
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path, RESOLV_WITH_SUFFIXES))
        assert nm.apply_gateway_dns() == BOTH
        assert runner.calls == [(tuple(MODIFY_WITH_SUFFIXES.split()), 10.0)]

    def test_suffixes_only(self, tmp_path: Path) -> None:
        modify = "device modify gpd0 ipv4.dns-search corp.example ipv4.dns-priority 50"
        runner = nmcli_runner({modify: REAPPLIED})
        text = "### Added by GlobalProtect ###\nsearch corp.example\n"
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path, text))
        assert nm.apply_gateway_dns() == DnsSettings(suffixes=("corp.example",))
        assert runner.calls == [(tuple(modify.split()), 10.0)]

    def test_nothing_runs_nothing(self, tmp_path: Path) -> None:
        runner = nmcli_runner()
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path, "nameserver 10.0.0.1\n"))
        assert nm.apply_gateway_dns() == DnsSettings()
        assert runner.calls == []

    def test_refused(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        # Recorded on the VM over SSH (2026-12-17): NetworkManager asks for authentication.
        refusal = (
            "Error: Reapplying connection to device 'gpd0' (/org/freedesktop/NetworkManager/"
            "Devices/5) failed: org.freedesktop.NetworkManager.network-control request failed: "
            "not authorized\n"
        )
        runner = nmcli_runner({MODIFY: failed(MODIFY, 6, refusal)})
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path))
        with caplog.at_level(logging.WARNING, logger="pardus_gp"):
            assert nm.apply_gateway_dns() == DnsSettings()
        assert f"nmcli {MODIFY} failed (exit 6)" in caplog.text
        assert "not authorized" in caplog.text

    @pytest.mark.parametrize(
        "error", [GPNotInstalled("/usr/bin/nmcli"), GPTimeout("device modify gpd0", 10), OSError()]
    )
    def test_runner_errors(
        self, tmp_path: Path, error: Exception, caplog: pytest.LogCaptureFixture
    ) -> None:
        runner = FakeRunner({MODIFY: error})
        nm = NetworkManager(runner, resolv_path=resolv_file(tmp_path))
        with caplog.at_level(logging.WARNING, logger="pardus_gp"):
            assert nm.apply_gateway_dns() == DnsSettings()
        assert f"nmcli {MODIFY} failed" in caplog.text

    def test_without_nmcli(self, tmp_path: Path) -> None:
        # The default runner, with conftest's missing nmcli.
        assert NetworkManager(resolv_path=resolv_file(tmp_path)).apply_gateway_dns() == (
            DnsSettings()
        )


class TestDnsInUse:
    def test_reads_nmcli(self) -> None:
        runner = nmcli_runner()
        assert NetworkManager(runner).dns_in_use() == BOTH
        assert runner.calls == [(tuple(NMCLI_SHOW_DNS.split()), 10.0)]

    def test_none(self) -> None:
        assert NetworkManager(nmcli_runner(dns=(), suffixes=())).dns_in_use() == DnsSettings()

    def test_no_device(self, caplog: pytest.LogCaptureFixture) -> None:
        # Recorded on the VM: "Error: Device 'nosuch0' not found.", exit 10.
        missing = failed(NMCLI_SHOW_DNS, 10, "Error: Device 'gpd0' not found.\n")
        with caplog.at_level(logging.WARNING, logger="pardus_gp"):
            assert NetworkManager(FakeRunner({NMCLI_SHOW_DNS: missing})).dns_in_use() == (
                DnsSettings()
            )
        assert caplog.text == ""  # expected while disconnected: debug only

    def test_without_nmcli(self) -> None:
        assert NetworkManager().dns_in_use() == DnsSettings()


class TestDefaults:
    def test_runs_nmcli_by_default(self) -> None:
        nm = NetworkManager()
        assert isinstance(nm.runner, SubprocessRunner)
        assert nm.device == "gpd0"

    @pytest.mark.parametrize("timeout", [0, -1, float("nan")])
    def test_bad_timeout(self, timeout: float) -> None:
        with pytest.raises(ValueError, match="Timeout"):
            NetworkManager(timeout=timeout)

    def test_client_has_one(self) -> None:
        assert isinstance(GlobalProtect(FakeRunner({})).network, NetworkManager)


# ---------------------------------------------------------------- the client (#60)

CONNECTED_STATUS = "GlobalProtect status: Connected\n"


def client(
    tmp_path: Path,
    final: str = "Connected\n",
    nmcli: Mapping[str, str | CommandResult] | None = None,
) -> GlobalProtect:
    runner = cli_build_runner()
    runner.outputs["show --status"] = CONNECTED_STATUS
    runner.outputs["show --details"] = clean_output(
        fixture("show--details-connected-terminal", CLI_BUILD)
    )
    return GlobalProtect(
        runner,
        interactive_runner=ScriptedInteractiveRunner([], final),
        network=NetworkManager(
            nmcli_runner(nmcli), resolv_path=resolv_file(tmp_path, RESOLV_WITH_SUFFIXES)
        ),
    )


def nmcli_calls(gp: GlobalProtect) -> list[str]:
    runner = gp.network.runner
    assert isinstance(runner, FakeRunner)
    return [" ".join(args) for args, _timeout in runner.calls]


class TestClient:
    def test_connect_applies(self, tmp_path: Path) -> None:
        gp = client(tmp_path, nmcli={MODIFY_WITH_SUFFIXES: REAPPLIED})
        gp.connect("vpn.example.com")
        assert nmcli_calls(gp) == [MODIFY_WITH_SUFFIXES]

    def test_connect_stays_up_when_refused(self, tmp_path: Path) -> None:
        refused = failed(MODIFY_WITH_SUFFIXES, 6, "not authorized\n")
        gp = client(tmp_path, nmcli={MODIFY_WITH_SUFFIXES: refused})
        assert "Connected" in gp.connect("vpn.example.com").stdout

    def test_failed_connect_applies_nothing(self, tmp_path: Path) -> None:
        gp = client(tmp_path, final="Discovering network...\n")
        with pytest.raises(GPCommandFailed):
            gp.connect("vpn.example.com")
        assert nmcli_calls(gp) == []

    def test_rediscover_applies(self, tmp_path: Path) -> None:
        gp = client(tmp_path, nmcli={MODIFY_WITH_SUFFIXES: REAPPLIED})
        gp.rediscover_network()
        assert nmcli_calls(gp) == [MODIFY_WITH_SUFFIXES]

    def test_details_while_connected(self, tmp_path: Path) -> None:
        details = client(tmp_path).details()
        assert details.assigned_ip == "10.0.0.5"
        assert (details.dns_servers, details.dns_suffixes) == (TUNNEL_DNS, TUNNEL_SUFFIXES)

    def test_details_while_disconnected(self, tmp_path: Path) -> None:
        gp = client(tmp_path)
        runner = gp.runner
        assert isinstance(runner, FakeRunner)
        runner.outputs["show --details"] = clean_output(fixture("show--details", CLI_BUILD))
        details = gp.details()
        assert details == ConnectionDetails(fields=details.fields)
        assert nmcli_calls(gp) == []  # no tunnel device to ask about
