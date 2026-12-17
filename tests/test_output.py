# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.output (format_result)."""

import json
from pathlib import Path

import pytest

from pardus_gp import format_result
from pardus_gp.errors import GPNotAllowed
from pardus_gp.models import (
    ConnectionDetails,
    ConnectionState,
    Directories,
    HostState,
    InfoNode,
    KnownPortal,
    ManualGateway,
    SslOnlySetting,
    Statistics,
    Status,
    Version,
)
from pardus_gp.output import (
    AboutReport,
    ActionDone,
    ErrorReport,
    GatewayList,
    LastError,
    Notifications,
    SettingsReport,
    SettingValue,
    WelcomePage,
    to_data,
    to_text,
)
from pardus_gp.utils import ANSI_RESET

VERSION = Version(6, 2, 8, 1057)
PORTALS = (
    KnownPortal("vpn.example.com", "ali", is_last_used=True),
    KnownPortal("other.example.com"),
)


@pytest.mark.parametrize(
    ("result", "text"),
    [
        (Status(ConnectionState.DISCONNECTED, "Disconnected"), "Status: Disconnected"),
        (Status(ConnectionState.DISCONNECTED, ""), "Status: Disconnected"),
        (
            Status(ConnectionState.DISCONNECTED, "OnDemand mode."),
            "Status: Disconnected (OnDemand mode.)",
        ),
        (Status(ConnectionState.UNKNOWN, "Odd"), "Status: Unknown (Odd)"),
        (
            Status(ConnectionState.CONNECTING, "Discovering network..."),
            "Status: Connecting (Discovering network...)",
        ),
        (Status(ConnectionState.CONNECTING, "Connecting..."), "Status: Connecting"),
        (SslOnlySetting(enabled=True), "SSL only: on"),
        (
            SslOnlySetting(enabled=False, changeable=False),
            "SSL only: off (the portal does not allow changing it)",
        ),
        (
            ActionDone("connect", "Connected to vpn.example.com", "vpn.example.com"),
            "Connected to vpn.example.com",
        ),
        (LastError("Invalid portal address"), "Invalid portal address"),
        (LastError(None), "No error remembered."),
        (
            AboutReport("0.1.0", VERSION),
            "pardus-gp 0.1.0\nGlobalProtect 6.2.8-1057\n"
            "Connects to GlobalProtect VPNs through the GlobalProtect Linux client.\n"
            "© TÜBİTAK BİLGEM\nLicense: GPL-3.0-or-later",
        ),
        (
            AboutReport("0.1.0", None, "GlobalProtect is not installed"),
            "pardus-gp 0.1.0\nGlobalProtect: version unknown (GlobalProtect is not installed)\n"
            "Connects to GlobalProtect VPNs through the GlobalProtect Linux client.\n"
            "© TÜBİTAK BİLGEM\nLicense: GPL-3.0-or-later",
        ),
        (ErrorReport("usage", "bad"), "bad"),
        (PORTALS, "* vpn.example.com (user ali)\n  other.example.com"),
        ((), "No known portals."),
        (
            SettingsReport(Path("/s.ini"), {"theme": "dark", "language": "tr"}),
            "theme = dark\nlanguage = tr\n(file: /s.ini)",
        ),
        (SettingValue("theme", "dark"), "dark"),
    ],
)
def test_text(result: object, text: str) -> None:
    assert format_result(result) == text  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("result", "data"),
    [
        (
            Status(ConnectionState.CONNECTED, "Connected"),
            {"type": "status", "state": "connected", "text": "Connected"},
        ),
        (
            SslOnlySetting(enabled=False, changeable=False),
            {"type": "ssl_only", "enabled": False, "changeable": False},
        ),
        (
            ActionDone("disconnect", "Disconnected"),
            {"type": "done", "action": "disconnect", "target": None},
        ),
        (LastError(None), {"type": "last_error", "message": None}),
        (
            AboutReport("0.1.0", VERSION),
            {
                "type": "about",
                "pardus_gp": "0.1.0",
                "client": "6.2.8-1057",
                "client_error": None,
                "copyright": "© TÜBİTAK BİLGEM",
                "license": "GPL-3.0-or-later",
            },
        ),
        (
            AboutReport("0.1.0", None, "busy"),
            {
                "type": "about",
                "pardus_gp": "0.1.0",
                "client": None,
                "client_error": "busy",
                "copyright": "© TÜBİTAK BİLGEM",
                "license": "GPL-3.0-or-later",
            },
        ),
        (
            ErrorReport("usage", "bad"),
            {"type": "error", "error": {"code": "usage", "message": "bad"}},
        ),
        (
            PORTALS,
            {
                "type": "portals",
                "portals": [
                    {"address": "vpn.example.com", "username": "ali", "is_last_used": True},
                    {"address": "other.example.com", "username": None, "is_last_used": False},
                ],
            },
        ),
        ([], {"type": "portals", "portals": []}),
        (
            SettingsReport(Path("/s.ini"), {"theme": "dark"}),
            {"type": "settings", "path": "/s.ini", "settings": {"theme": "dark"}},
        ),
        (
            SettingValue("theme", "dark"),
            {"type": "setting", "name": "theme", "value": "dark"},
        ),
    ],
)
def test_machine_readable(result: object, data: dict[str, object]) -> None:
    assert to_data(result) == {"schema": 1, **data}  # type: ignore[arg-type]
    text = format_result(result, machine_readable=True, color=True)  # type: ignore[arg-type]
    assert json.loads(text) == {"schema": 1, **data}
    assert "\x1b" not in text


def test_json_keeps_non_ascii() -> None:
    text = format_result(LastError("Bağlantı yok"), machine_readable=True)
    assert "Bağlantı" in text


class TestColor:
    def test_connected_is_painted(self) -> None:
        text = to_text(Status(ConnectionState.CONNECTED, "Connected"), color=True)
        assert text == f"Status: \x1b[32mConnected{ANSI_RESET}"

    def test_state_without_color(self) -> None:
        text = to_text(Status(ConnectionState.DISCONNECTED, "Disconnected"), color=True)
        assert "\x1b" not in text

    def test_off_by_default(self) -> None:
        assert "\x1b" not in to_text(Status(ConnectionState.CONNECTED, "Connected"))


@pytest.mark.parametrize("result", [42, "text", [1, 2], (PORTALS[0], 1)])
def test_unknown_type(result: object) -> None:
    with pytest.raises(TypeError, match="Cannot show"):
        to_data(result)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Cannot show"):
        to_text(result)  # type: ignore[arg-type]


def test_error_report_from_error() -> None:
    report = ErrorReport.from_error(GPNotAllowed("ssl-only"))
    assert report.code == "not_allowed"
    assert "ssl-only" in report.message


def test_translated(locale_dir: object) -> None:
    from pardus_gp import set_language

    set_language("tr", localedir=locale_dir)  # type: ignore[arg-type]
    assert format_result(Status(ConnectionState.CONNECTED, "Connected")) == "Durum: Bağlı"
    data = to_data(Status(ConnectionState.CONNECTED, "Connected"))
    assert data["state"] == "connected"


class TestMoreResults:
    """Results of the commands added in #27."""

    def test_details(self) -> None:
        details = ConnectionDetails(gateway_name="GW", protocol="IPSec", uptime=3725)
        text = format_result(details)
        assert "Gateway:          GW" in text
        assert "Uptime:           1:02:05" in text
        assert "Assigned address: -" in text
        assert "DNS servers:      -" in text
        assert "DNS suffixes:     -" in text
        data = json.loads(format_result(details, machine_readable=True))
        assert data["type"] == "details"
        assert data["uptime"] == 3725
        assert data["dns_servers"] == data["dns_suffixes"] == []
        assert "fields" not in data

    def test_details_dns(self) -> None:
        # Read from NetworkManager, not from `show --details` (#60).
        details = ConnectionDetails(
            assigned_ip="10.0.0.5",
            dns_servers=("10.0.0.53", "10.0.0.54"),
            dns_suffixes=("corp.example",),
        )
        text = format_result(details)
        assert "DNS servers:      10.0.0.53, 10.0.0.54" in text
        assert "DNS suffixes:     corp.example" in text
        data = json.loads(format_result(details, machine_readable=True))
        assert data["dns_servers"] == ["10.0.0.53", "10.0.0.54"]
        assert data["dns_suffixes"] == ["corp.example"]

    def test_statistics(self) -> None:
        stats = Statistics(bytes_in=10, bytes_out=20)
        assert "Bytes sent:       20" in format_result(stats)
        assert format_result(ConnectionDetails()) == "No connection details (not connected)."
        assert json.loads(format_result(stats, machine_readable=True))["bytes_in"] == 10

    def test_host_state(self) -> None:
        state = HostState((InfoNode("a", None, (InfoNode("b", "1"), InfoNode("list", ""))),))
        assert format_result(state) == "a\n    b: 1\n    list:"

    def test_lists(self) -> None:
        assert format_result(Notifications(("one", "two"))) == "one\ntwo"
        assert json.loads(format_result(Notifications(()), machine_readable=True)) == {
            "schema": 1,
            "type": "notifications",
            "notifications": [],
        }
        assert format_result(WelcomePage("Hi")) == "Hi"
        assert json.loads(format_result(WelcomePage(None), machine_readable=True))["text"] is None
        assert format_result(Notifications(())) == "No notifications."
        gateways = GatewayList((ManualGateway("GW", "gw.example.com", preferred=True),))
        assert format_result(gateways) == "* GW (gw.example.com)"
        assert json.loads(format_result(gateways, machine_readable=True))["gateways"] == [
            {"name": "GW", "address": "gw.example.com", "preferred": True}
        ]
        dirs = Directories(Path("/opt/gp"), Path("/home/u/.GlobalProtect"))
        assert json.loads(format_result(dirs, machine_readable=True))["user"] == (
            "/home/u/.GlobalProtect"
        )
