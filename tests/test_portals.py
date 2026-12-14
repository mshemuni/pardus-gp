# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.portals (portals GlobalProtect remembers)."""

import logging
from pathlib import Path

import pytest

from fakes import UI_BUILD, ui_build_runner
from pardus_gp.client import GlobalProtect
from pardus_gp.models import KnownPortal
from pardus_gp.portals import default_settings_path, parse_known_portals, read_known_portals
from pardus_gp.utils import GP_AGENT_SETTINGS_MAX_BYTES

EXPECTED = (
    KnownPortal("ssl-vpn.example.org", "ali", is_last_used=True),
    KnownPortal("vpn.example.com"),
    KnownPortal("portal.example.net", "ayse"),
)


def section(portal: str, body: str = "") -> str:
    return f"<Settings\\{portal}>{body}</Settings\\{portal}>\n"


class TestParse:
    def test_recorded_layout(self) -> None:
        assert (
            parse_known_portals((UI_BUILD / "pangpa.xml").read_text(encoding="utf-8")) == EXPECTED
        )

    @pytest.mark.parametrize("text", ["", "garbage", "<GlobalProtect></GlobalProtect>"])
    def test_nothing_known(self, text: str) -> None:
        assert parse_known_portals(text) == ()

    def test_last_url_without_section(self) -> None:
        text = "<LastUrl> vpn.example.com </LastUrl>" + section("a.example.com")
        assert parse_known_portals(text) == (
            KnownPortal("vpn.example.com", is_last_used=True),
            KnownPortal("a.example.com"),
        )

    def test_no_last_url(self) -> None:
        text = section("a.example.com") + section("b.example.com", "<username>x</username>")
        assert parse_known_portals(text) == (
            KnownPortal("a.example.com"),
            KnownPortal("b.example.com", "x"),
        )

    def test_escaped_username(self) -> None:
        text = section("a.example.com", "<username>DOMAIN\\ali &amp; co</username>")
        assert parse_known_portals(text)[0].username == "DOMAIN\\ali & co"

    @pytest.mark.parametrize("portal", ["-evil", "--gateway"])
    def test_option_like_entries_skipped(self, portal: str) -> None:
        text = f"<LastUrl>{portal}</LastUrl>" + section(portal) + section("ok.example.com")
        assert parse_known_portals(text) == (KnownPortal("ok.example.com"),)

    def test_duplicates_keep_first(self) -> None:
        text = section("a.example.com", "<username>one</username>") + section(
            "a.example.com", "<username>two</username>"
        )
        assert parse_known_portals(text) == (KnownPortal("a.example.com", "one"),)

    def test_unclosed_section_ignored(self) -> None:
        text = "<Settings\\a.example.com><username>x</username>" + section("b.example.com")
        assert parse_known_portals(text) == (KnownPortal("b.example.com"),)

    def test_portal_with_port(self) -> None:
        assert parse_known_portals(section("vpn.example.com:4443")) == (
            KnownPortal("vpn.example.com:4443"),
        )


class TestRead:
    def test_file(self) -> None:
        assert read_known_portals(UI_BUILD / "pangpa.xml") == EXPECTED

    def test_default_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        assert default_settings_path() == tmp_path / ".GlobalProtect" / "pangpa.xml"
        assert read_known_portals() == ()
        default_settings_path().parent.mkdir()
        default_settings_path().write_bytes((UI_BUILD / "pangpa.xml").read_bytes())
        assert read_known_portals() == EXPECTED

    def test_missing_file(self, tmp_path: Path) -> None:
        assert read_known_portals(tmp_path / "missing.xml") == ()

    def test_directory(self, tmp_path: Path) -> None:
        assert read_known_portals(tmp_path) == ()

    def test_too_large(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        path = tmp_path / "pangpa.xml"
        path.write_bytes(b" " * (GP_AGENT_SETTINGS_MAX_BYTES + 1))
        with caplog.at_level(logging.WARNING):
            assert read_known_portals(path) == ()
        assert "too large" in caplog.text

    def test_bad_encoding(self, tmp_path: Path) -> None:
        path = tmp_path / "pangpa.xml"
        path.write_bytes(b"\xff\xfe" + section("a.example.com").encode())
        assert read_known_portals(path) == (KnownPortal("a.example.com"),)

    def test_never_written(self, tmp_path: Path) -> None:
        path = tmp_path / "pangpa.xml"
        path.write_text(section("a.example.com"))
        before = path.stat().st_mtime_ns, path.read_bytes()
        read_known_portals(path)
        assert (path.stat().st_mtime_ns, path.read_bytes()) == before


def test_client_method() -> None:
    client = GlobalProtect(ui_build_runner())
    assert client.known_portals(UI_BUILD / "pangpa.xml") == EXPECTED
