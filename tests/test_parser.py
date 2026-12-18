# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.parser, using real recorded output."""

import pytest

from fakes import CLI_BUILD, fixture
from pardus_gp.errors import GPParseError
from pardus_gp.models import CommandSpec, ConnectionState, SslOnlySetting, Status, Version
from pardus_gp.parser import (
    clean_output,
    find_busy,
    find_error,
    find_login_host,
    find_not_connected,
    find_other_user,
    find_set_failure,
    find_usage_error,
    is_unavailable,
    parse_command_line,
    parse_commands,
    parse_ssl_only,
    parse_status,
    parse_version,
    reports_connected,
)


class TestCleanOutput:
    def test_spinner_clear(self) -> None:
        # Recorded bytes: "\r" + 71 spaces + "\r" before the text (#4).
        raw = fixture("show--status", CLI_BUILD)
        assert raw.startswith("\r" + " " * 71 + "\r")
        assert clean_output(raw) == "GlobalProtect status: Disconnected\n"

    def test_connect_transcript(self) -> None:
        cleaned = clean_output(fixture("connect-untrusted-no", CLI_BUILD))
        assert "\r" not in cleaned
        assert cleaned.startswith("Retrieving configuration...\n\nThere is a problem")
        assert cleaned.endswith("Do you want to continue(y/n)?n\n")

    @pytest.mark.parametrize(
        ("raw", "shown"),
        [
            ("", ""),
            ("plain  \ntext\n", "plain  \ntext\n"),  # no "\r": unchanged, blanks kept
            ("a\r\nb\r\n", "a\nb\n"),
            ("old text\rnew", "new text"),  # overwrites only what is written
            ("10%\r50%\r100%\n", "100%\n"),
            ("done\r", "done"),
            ("\r  \r\none\r\r\n", "\none\n"),
        ],
    )
    def test_overwrites(self, raw: str, shown: str) -> None:
        assert clean_output(raw) == shown

    @pytest.mark.parametrize(
        "name", ["show--status", "show--status-connected", "show--details", "show--version"]
    )
    def test_fixtures_have_no_carriage_return_left(self, name: str) -> None:
        assert "\r" not in clean_output(fixture(name, CLI_BUILD))

    def test_help_underline(self) -> None:
        # Recorded: "help" underlines words with ESC[4m … ESC[0m even into a pipe (#5).
        raw = fixture("help", CLI_BUILD)
        assert "\x1b[4mCOMMAND\x1b[0m" in raw
        cleaned = clean_output(raw)
        assert "\x1b" not in cleaned
        assert cleaned.startswith("Usage: globalprotect [COMMAND] [OPTIONS] [args...] \n")
        assert "\nCOMMAND: Specifies the action to perform." in cleaned

    @pytest.mark.parametrize(
        ("raw", "shown"),
        [
            ("\x1b[1;31mError\x1b[m: x\n", "Error: x\n"),  # CSI with parameters, empty reset
            ("\x1b[2K\rdone\n", "done\n"),  # erase line, then carriage return
            ("\x1b]0;title\x07text", "text"),  # OSC ended by BEL
            ("\x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\", "link"),  # OSC ended by ST
            ("\x1b(Bplain\x1b=", "plain"),  # two-byte escapes
            ("50%\r\x1b[32m100%\x1b[0m\n", "100%\n"),  # escapes take no columns
        ],
    )
    def test_escape_sequences(self, raw: str, shown: str) -> None:
        assert clean_output(raw) == shown

    @pytest.mark.parametrize("name", ["help", "man", "show--details", "connect-untrusted-no"])
    def test_fixtures_have_no_escape_left(self, name: str) -> None:
        assert "\x1b" not in clean_output(fixture(name, CLI_BUILD))


class TestParseVersion:
    def test_real_output(self) -> None:
        version = parse_version(fixture("show--version"))
        assert version == Version(6, 2, 8, 1057)
        assert version.raw == "6.2.8-1057"

    def test_cli_build_version_after_cleaning(self) -> None:
        assert parse_version(clean_output(fixture("show--version", CLI_BUILD))).raw == "6.2.8-1057"

    def test_without_build(self) -> None:
        assert parse_version("GlobalProtect: 6.3.0\n") == Version(6, 3, 0, 0)

    @pytest.mark.parametrize("output", ["", "cannot find category.", fixture("help")])
    def test_no_version(self, output: str) -> None:
        with pytest.raises(GPParseError) as info:
            parse_version(output)
        assert info.value.command == "show --version"
        assert info.value.output == output


class TestIsUnavailable:
    def test_rejection(self) -> None:
        assert is_unavailable(fixture("show--status")) is True

    def test_cli_build_rejection(self) -> None:
        # The CLI-only build prints only "Cannot parse command line." for an unknown command (#2).
        assert is_unavailable(clean_output(fixture("bogus", CLI_BUILD))) is True

    @pytest.mark.parametrize("name", ["show--status", "show--version", "show--error", "disconnect"])
    def test_cli_build_normal_output(self, name: str) -> None:
        assert is_unavailable(clean_output(fixture(name, CLI_BUILD))) is False

    @pytest.mark.parametrize("name", ["show--version", "show"])
    def test_normal_output(self, name: str) -> None:
        assert is_unavailable(fixture(name)) is False


class TestFindError:
    # The CLI-only build exits with code 0 on errors; only the text tells (#7).
    def test_connect_error(self) -> None:
        output = fixture("connect-untrusted-yes-not-gp", CLI_BUILD)
        assert find_error(output) == "Cannot connect to GlobalProtect Portal."

    def test_error_after_spinner_clear(self) -> None:
        assert find_error(fixture("show--error", CLI_BUILD)).startswith(  # type: ignore[union-attr]
            "The network connection is unreachable"
        )

    def test_bare_error_line(self) -> None:
        assert find_error("Error:\n") == "Error:"

    @pytest.mark.parametrize(
        "name", ["show--status", "show--details", "disconnect", "connect-untrusted-no"]
    )
    def test_no_error(self, name: str) -> None:
        # "Error details:" in the certificate warning is not an error line.
        assert find_error(fixture(name, CLI_BUILD)) is None


class TestFindUsageError:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("connect--help", "Wrong usage, no value following the option, please try again..."),
            ("set-config", "Usage: set-config --ssl-only [yes|no]"),
            ("set-log--help", "Unknown debug level. Please choose one from [debug|dump]."),
        ],
    )
    def test_usage_error(self, name: str, expected: str) -> None:
        assert find_usage_error(fixture(name, CLI_BUILD)) == expected

    @pytest.mark.parametrize("name", ["show--status", "show--bogus", "show--error"])
    def test_no_usage_error(self, name: str) -> None:
        assert find_usage_error(fixture(name, CLI_BUILD)) is None

    def test_help_looks_like_one(self) -> None:
        # Why `_check` treats `help` output as data (GP_DATA_OUTPUT_ARGS).
        assert find_usage_error(fixture("help", CLI_BUILD)).startswith("Usage: globalprotect")  # type: ignore[union-attr]


class TestFindNotConnected:
    def test_disconnect_without_configuration(self) -> None:
        # Recorded with nothing connected; the spinner clear comes first (#17).
        assert find_not_connected(fixture("disconnect", CLI_BUILD)) == (
            "Configuration was not downloaded, cannot be disconnected."
        )

    @pytest.mark.parametrize("name", ["show--status", "show--error", "set-config"])
    def test_other_output(self, name: str) -> None:
        assert find_not_connected(fixture(name, CLI_BUILD)) is None


class TestFindBusy:
    def test_another_session_runs(self) -> None:
        # Recorded while a connect waited at a prompt in another session (#41).
        assert find_busy(fixture("show--status-busy", CLI_BUILD)) == (
            "Unable to establish a new GlobalProtect connection as a GlobalProtect connection is "
            "already established from this Linux system by the same user or another user."
        )

    def test_after_spinner_clear(self) -> None:
        line = fixture("show--status-busy", CLI_BUILD)
        assert find_busy("\r" + " " * 71 + "\r" + line) is not None

    @pytest.mark.parametrize("name", ["show--status", "show--error", "disconnect", "help"])
    def test_other_output(self, name: str) -> None:
        assert find_busy(fixture(name, CLI_BUILD)) is None


class TestFindOtherUser:
    def test_agent_runs_for_another_user(self) -> None:
        # Recorded as a second user while the VM's `pardus` had the agent (#62).
        assert find_other_user(fixture("show--status-other-user", CLI_BUILD)) == (
            "pardus",
            "GlobalProtect is running for user pardus.",
        )

    @pytest.mark.parametrize(
        ("line", "user"),
        [
            ("GlobalProtect is running for user ali.veli.", "ali.veli"),
            ("GlobalProtect is running for user ali", "ali"),
            ("GlobalProtect is running for user ali.  ", "ali"),
        ],
    )
    def test_user_names(self, line: str, user: str) -> None:
        assert find_other_user(line + "\nPlease logout and and login back") == (user, line.strip())

    @pytest.mark.parametrize(
        "output",
        ["", "GlobalProtect is running for user .", "Note: GlobalProtect is running for user ali."],
    )
    def test_not_a_refusal(self, output: str) -> None:
        assert find_other_user(output) is None

    @pytest.mark.parametrize("name", ["show--status", "show--error", "show--status-busy", "help"])
    def test_other_output(self, name: str) -> None:
        assert find_other_user(fixture(name, CLI_BUILD)) is None


class TestParseCommands:
    def test_ui_build(self) -> None:
        assert parse_commands(fixture("help")) == (
            CommandSpec("collect-log", (), "collect-log"),
            CommandSpec("import-certificate", (), "import-certificate"),
            CommandSpec("launch-ui", (), "launch-ui [--recover]"),
            CommandSpec("show", ("--version",), "show --version"),
        )

    def test_cli_build(self) -> None:
        # "  connect                -- connect to server": "--" starts a description (#1).
        specs = parse_commands(clean_output(fixture("help", CLI_BUILD)))
        assert len(specs) == 14
        assert CommandSpec("connect", (), "connect") in specs
        assert CommandSpec("show", (), "show") in specs
        assert all(spec.options == () and spec.usage == spec.name for spec in specs)

    def test_cli_build_style_help(self) -> None:
        # Shape of the CLI-only build's help (Palo Alto docs); verify with the real client (M2).
        output = (
            "The valid CLI commands are:\n"
            "  connect --portal <gp-portal> [--username <user>]\n"
            "  disconnect\n"
            "  show --status\n"
            "  show --details\n"
        )
        assert [(spec.name, spec.options) for spec in parse_commands(output)] == [
            ("connect", ("--portal",)),
            ("disconnect", ()),
            ("show", ("--status",)),
            ("show", ("--details",)),
        ]

    @pytest.mark.parametrize("output", ["", "Cannot parse your input.\n", "GlobalProtect: 6.2.8"])
    def test_nothing_found(self, output: str) -> None:
        with pytest.raises(GPParseError):
            parse_commands(output)


@pytest.mark.parametrize(
    ("line", "spec"),
    [
        (" show --version", CommandSpec("show", ("--version",), "show --version")),
        ("launch-ui   [--recover]", CommandSpec("launch-ui", (), "launch-ui [--recover]")),
        ("  connect                -- connect to server ", CommandSpec("connect", (), "connect")),
        ("  disconnect             -- disconnect", CommandSpec("disconnect", (), "disconnect")),
        (
            "show --status --details",
            CommandSpec("show", ("--status", "--details"), "show --status --details"),
        ),
    ],
)
def test_parse_command_line(line: str, spec: CommandSpec) -> None:
    assert parse_command_line(line) == spec


class TestParseSslOnly:
    def test_recorded(self) -> None:
        # Raw bytes, with the spinner clear: "no(Not allowed to change)" (#12).
        assert parse_ssl_only(fixture("show--ssl-only", CLI_BUILD)) == SslOnlySetting(
            enabled=False, changeable=False
        )

    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            ("yes\n", SslOnlySetting(enabled=True, changeable=True)),
            ("no\n", SslOnlySetting(enabled=False, changeable=True)),
            ("YES (not allowed to change)\n", SslOnlySetting(enabled=True, changeable=False)),
            ("yes(Something else)", SslOnlySetting(enabled=True, changeable=True)),
        ],
    )
    def test_values(self, output: str, expected: SslOnlySetting) -> None:
        assert parse_ssl_only(output) == expected

    @pytest.mark.parametrize("output", ["", "maybe", "yes no", "Error: x", "no(open"])
    def test_unreadable(self, output: str) -> None:
        with pytest.raises(GPParseError):
            parse_ssl_only(output)


class TestParseStatus:
    @pytest.mark.parametrize(
        ("name", "status"),
        [
            ("show--status", Status(ConnectionState.DISCONNECTED, "Disconnected")),
            ("show--status-ondemand", Status(ConnectionState.DISCONNECTED, "OnDemand mode.")),
            ("show--status-connected", Status(ConnectionState.CONNECTED, "Connected")),
        ],
    )
    def test_recorded(self, name: str, status: Status) -> None:
        assert parse_status(fixture(name, CLI_BUILD)) == status

    @pytest.mark.parametrize(
        ("output", "state"),
        [
            ("GlobalProtect Status: Disconnected\n", ConnectionState.DISCONNECTED),  # disconnect
            ("GlobalProtect status: Connected\n", ConnectionState.CONNECTED),
            ("GlobalProtect status: Connecting...\n", ConnectionState.CONNECTING),
            # Seen on the VM during a connect (#29).
            ("GlobalProtect status: Discovering network...\n", ConnectionState.CONNECTING),
            ("GlobalProtect status: Retrieving configuration...\n", ConnectionState.CONNECTING),
            ("GlobalProtect status: disconnecting\n", ConnectionState.DISCONNECTING),
            ("GlobalProtect status: On Demand Mode\n", ConnectionState.DISCONNECTED),
            ("GlobalProtect status: Something new\n", ConnectionState.UNKNOWN),
            ("GlobalProtect status: \n", ConnectionState.UNKNOWN),
            (
                "GlobalProtect status: Connected\nGlobalProtect status: Disconnected\n",
                ConnectionState.DISCONNECTED,
            ),  # the last line counts
        ],
    )
    def test_states(self, output: str, state: ConnectionState) -> None:
        assert parse_status(output).state is state

    def test_unknown_keeps_text(self) -> None:
        assert parse_status("GlobalProtect status: Something new\n").text == "Something new"

    @pytest.mark.parametrize("output", ["", "Connected\n", fixture("show--status")])
    def test_no_status_line(self, output: str) -> None:
        with pytest.raises(GPParseError):
            parse_status(output)


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (fixture("connect-login-terminal", CLI_BUILD), True),
        (fixture("connect-login-remembered-terminal", CLI_BUILD), True),
        ("\r   \rConnected\n", True),
        ("GlobalProtect status: Connected\n", True),
        ("Connecting...\n", False),
        ("Disconnected\n", False),
        ("Not Connected\n", False),
        (fixture("connect-untrusted-no", CLI_BUILD), False),
        ("", False),
    ],
)
def test_reports_connected(output: str, expected: bool) -> None:
    assert reports_connected(output) is expected


class TestFindSetFailure:
    def test_recorded(self) -> None:
        output = fixture("set-config--ssl-only-yes", CLI_BUILD)
        assert find_set_failure(output) == "Not allowed from portal."

    def test_without_reason(self) -> None:
        assert find_set_failure("Set ssl-only is failed, error is\n") == (
            "Set ssl-only is failed, error is"
        )

    @pytest.mark.parametrize(
        "output", ["", "no(Not allowed to change)\n", "Usage: set-config --ssl-only [yes|no]\n"]
    )
    def test_none(self, output: str) -> None:
        assert find_set_failure(output) is None


@pytest.mark.parametrize(
    ("output", "host"),
    [
        (
            "Retrieving configuration...\nvpn.example.com - Enter login credentials",
            "vpn.example.com",
        ),
        (
            "vpn.example.com - Enter login credentials\nDiscovering network...\n"
            "gw.example.com - Authentication Failed. Enter login credentials\n",
            "gw.example.com",
        ),
        ("\r" + " " * 71 + "\rgw.example.com - Enter login credentials", "gw.example.com"),
        ("", None),
        ("Discovering network...", None),
        ("Enter login credentials", None),
        ("vpn.example.com - Enter login credentials now", None),
    ],
)
def test_find_login_host(output: str, host: str | None) -> None:
    assert find_login_host(output) == host
