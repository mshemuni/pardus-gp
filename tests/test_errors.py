# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for pardus_gp.errors."""

import inspect
from pathlib import Path

import pytest

import pardus_gp
from pardus_gp import errors, set_language
from pardus_gp.errors import (
    GPCommandFailed,
    GPCommandUnavailable,
    GPError,
    GPKeyringUnavailable,
    GPNotAllowed,
    GPNotConnected,
    GPNotInstalled,
    GPParseError,
    GPPortalChanged,
    GPTimeout,
    GPUnsupportedVersion,
    GPUsageError,
)
from pardus_gp.models import CommandSpec, Version

ALL = [
    GPNotInstalled("/usr/bin/globalprotect"),
    GPTimeout("show --status", 2.5),
    GPCommandUnavailable("show --status", [CommandSpec("show", ("--version",))]),
    GPCommandFailed("disconnect", 3, "boom"),
    GPParseError("show --version", "???"),
    GPUnsupportedVersion(Version(6, 1, 0), Version(6, 2, 8)),
    GPUsageError("set-config", 0, "Usage: x", "Usage: x"),
    GPNotConnected("disconnect", 0, "x", "x"),
    GPNotAllowed("ssl-only"),
    GPPortalChanged("b.example.com", "a.example.com"),
    GPKeyringUnavailable("the default keyring is locked"),
]


@pytest.mark.parametrize("error", ALL, ids=lambda error: type(error).__name__)
def test_common_contract(error: GPError) -> None:
    assert isinstance(error, GPError)
    assert error.code and error.code != GPError.code
    assert str(error) == error.message
    assert error.message


def test_codes_are_unique() -> None:
    assert len({error.code for error in ALL}) == len(ALL)


def test_every_error_is_exported() -> None:
    # #33: GPKeyringUnavailable was missing from `pardus_gp`.
    defined = {
        name
        for name, value in inspect.getmembers(errors, inspect.isclass)
        if issubclass(value, GPError) and value.__module__ == errors.__name__
    }
    assert defined <= set(pardus_gp.__all__)
    assert all(getattr(pardus_gp, name) is getattr(errors, name) for name in defined)


def test_not_installed_is_file_not_found() -> None:
    with pytest.raises(FileNotFoundError, match="not installed"):
        raise GPNotInstalled("/usr/bin/globalprotect")


def test_timeout_is_timeout_error() -> None:
    error = GPTimeout("show --status", 2.5)
    assert isinstance(error, TimeoutError)
    assert "2.5 s" in str(error)
    assert (error.command, error.timeout) == ("show --status", 2.5)


def test_not_allowed_is_permission_error() -> None:
    with pytest.raises(PermissionError, match="does not allow changing 'ssl-only'"):
        raise GPNotAllowed("ssl-only")


def test_portal_changed_names_both_portals() -> None:
    error = GPPortalChanged("b.example.com", "a.example.com")
    assert (error.portal, error.remembered) == ("b.example.com", "a.example.com")
    assert "a.example.com" in str(error)
    assert "forget_saved=True" in str(error)


def test_details_are_kept() -> None:
    unavailable = GPCommandUnavailable("show --status", [CommandSpec("show", ("--version",))])
    assert unavailable.supported == (CommandSpec("show", ("--version",)),)
    failed = GPCommandFailed("disconnect", 3, "boom")
    assert (failed.returncode, failed.output) == (3, "boom")
    old = GPUnsupportedVersion(Version(6, 1, 0), Version(6, 2, 8))
    assert str(old) == "GlobalProtect 6.1.0 is too old: version 6.2.8 or newer is required"


def test_failed_with_reason() -> None:
    # The CLI-only build exits with 0 on errors; the client's own text is the reason (#7).
    failed = GPCommandFailed("connect", 0, "out", "Cannot connect to GlobalProtect Portal.")
    assert str(failed) == (
        "GlobalProtect command 'connect' failed: Cannot connect to GlobalProtect Portal."
    )
    assert (failed.returncode, failed.output, failed.reason) == (0, "out", failed.reason)
    assert GPCommandFailed("disconnect", 3, "boom").reason is None


def test_usage_error_is_command_failed() -> None:
    error = GPUsageError("set-config", 0, "Usage: set-config", "Usage: set-config")
    assert isinstance(error, GPCommandFailed)
    assert str(error) == "GlobalProtect rejected the options of 'set-config': Usage: set-config"
    assert error.reason == "Usage: set-config"


def test_not_connected_is_command_failed() -> None:
    reason = "Configuration was not downloaded, cannot be disconnected."
    error = GPNotConnected("disconnect", 0, reason + "\n", reason)
    assert isinstance(error, GPCommandFailed)
    assert error.code == "not_connected"
    assert str(error) == f"GlobalProtect is not connected; 'disconnect' did nothing: {reason}"
    assert (error.returncode, error.reason) == (0, reason)


def test_messages_are_translated(locale_dir: Path) -> None:
    set_language("tr", localedir=locale_dir)
    assert "kurulu değil" in str(GPNotInstalled("/usr/bin/globalprotect"))
    assert GPNotInstalled("x").code == "not_installed"
