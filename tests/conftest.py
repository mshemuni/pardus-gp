# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared test fixtures."""

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from pardus_gp import set_language

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _english() -> Iterator[None]:
    """Run every test in English and leave English active afterwards."""
    set_language("en")
    yield
    set_language("en")


@pytest.fixture(autouse=True)
def _no_real_settings(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point HOME at an empty folder, so no test reads the real ``~/.GlobalProtect`` or settings."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  # nor ~/.config/pardus-gp (#24)
    # The CLI follows the system language unless told otherwise (#24): make that English.
    monkeypatch.setenv("LANGUAGE", "en")
    # Nor write to the real journal (#25).
    monkeypatch.setattr("pardus_gp.journal.JOURNAL_SOCKET", Path("/nonexistent/pardus-gp-test-log"))
    # Nor use the real keyring (#26): `import gi` fails; keyring tests bring their own fake.
    monkeypatch.setitem(sys.modules, "gi", None)
    # Nor run the real nmcli or read PanGPS's resolv.conf (#60): network tests bring their own.
    monkeypatch.setattr("pardus_gp.network.NMCLI_PATH", Path("/nonexistent/pardus-gp-test-nmcli"))
    monkeypatch.setattr(
        "pardus_gp.network.GP_RESOLV_PATH", Path("/nonexistent/pardus-gp-test-resolv.conf")
    )


@pytest.fixture(scope="session")
def locale_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Compile po/*.po into a temporary locale directory and return it."""
    if shutil.which("msgfmt") is None:
        pytest.skip("GNU gettext (msgfmt) is not installed")
    target = tmp_path_factory.mktemp("locale")
    subprocess.run(  # noqa: S603 - our own tool script with a fixed argument list
        [sys.executable, str(ROOT / "tools" / "i18n.py"), "build", "--locale-dir", str(target)],
        check=True,
        capture_output=True,
    )
    return target
