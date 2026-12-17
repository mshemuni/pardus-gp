# SPDX-License-Identifier: GPL-3.0-or-later
"""Build hook: compile the translations (``po/*.po``) into every wheel (#58).

The compiled ``.mo`` files are not in git (``tools/i18n.py build`` makes them for development),
so the wheel's build compiles them itself with GNU ``msgfmt``. A wheel is never built without
them: a missing ``msgfmt`` or ``po/`` folder stops the build. Editable installs use
``src/pardus_gp/locale`` as it is. Everything else about the package is in ``pyproject.toml``.
"""

import shutil
import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

PO_DIR = Path(__file__).resolve().parent / "po"
DOMAIN = "pardus-gp"


def compile_translations(locale_dir: Path) -> None:
    """Compile each ``po/<lang>.po`` into ``locale_dir/<lang>/LC_MESSAGES/pardus-gp.mo``."""
    catalogs = sorted(PO_DIR.glob("*.po"))
    if not catalogs:
        raise SystemExit(f"no translations in {PO_DIR}: the wheel would have no Turkish")
    msgfmt = shutil.which("msgfmt")
    if msgfmt is None:
        raise SystemExit("msgfmt not found: install GNU gettext (Debian package gettext) to build")
    for catalog in catalogs:
        target = locale_dir / catalog.stem / "LC_MESSAGES" / f"{DOMAIN}.mo"
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([msgfmt, "--check", "--output-file", str(target), str(catalog)], check=True)


class BuildPy(build_py):
    """``build_py`` that also compiles the translations into the build folder."""

    def run(self) -> None:
        """Build the Python files, then the translations (not for editable installs)."""
        super().run()
        if not self.editable_mode:
            compile_translations(Path(self.build_lib) / "pardus_gp" / "locale")


setup(cmdclass={"build_py": BuildPy})
