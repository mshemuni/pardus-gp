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
    """Point HOME at an empty folder, so no test reads the real ``~/.GlobalProtect`` (#21)."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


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
