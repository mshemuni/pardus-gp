# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the Debian package of Pardus GP Client, and a bundle with GlobalProtect (#59).

Usage::

    python tools/build_deb.py                                   # dist/pardus-gp_<version>_all.deb
    python tools/build_deb.py --globalprotect GlobalProtect_deb-6.2.8.1-1057.deb   # + bundle

The package carries wheels, not installed Python files: our own wheel (with the compiled
translations) and the pure-Python wheels of its dependencies, in ``/usr/lib/pardus-gp/wheels``.
Its ``postinst`` builds ``/usr/lib/pardus-gp/venv`` from them with ``pip --no-index``, so
installing never contacts PyPI and the system Python is not changed. GTK and the keyring
come from Debian's ``python3-gi`` (the venv sees it through ``--system-site-packages``).

The bundle is a folder and a ``.tar.gz`` with both ``.deb`` files and ``install.sh``, which runs
one ``apt install`` for both: a package cannot install another package from its own scripts.

Building needs ``pip`` (it downloads the dependency wheels from PyPI, here only), ``msgfmt`` and
``dpkg-deb``. Run it with the project's venv: ``.venv/bin/python tools/build_deb.py``.
"""

import argparse
import gzip
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from email.utils import formatdate
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parent.parent
PACKAGING: Final = ROOT / "packaging" / "deb"
DIST: Final = ROOT / "dist"
PACKAGE: Final = "pardus-gp"
APP_ID: Final = "tr.org.pardus.PardusGP"
APP_DIR: Final = Path("usr") / "lib" / PACKAGE  # not /opt: Debian packages may not use it
TARGET_PYTHON: Final = "3.13"  # Debian 13's system Python
HOMEPAGE: Final = "https://github.com/mshemuni/pardus-gp"
DEPENDS: Final = (
    "python3 (>= 3.13)",
    "python3-venv",
    "python3-gi (>= 3.50.0)",
    "python3-gi (<< 3.51)",
    "gir1.2-gtk-4.0 (>= 4.18.6)",
    "gir1.2-gtk-4.0 (<< 4.19)",
    "gir1.2-adw-1 (>= 1.7.6)",
    "gir1.2-adw-1 (<< 1.8)",
    "gir1.2-secret-1",
    "globalprotect (>= 6.2.8)",
)
RECOMMENDS: Final = ("gnome-keyring", "firefox-esr", "network-manager")  # nmcli: gateway DNS (#60)
# Not for the Debian archive: there is no ITP bug for the first changelog entry to close.
LINTIAN_OVERRIDES: Final = f"""{PACKAGE}: initial-upload-closes-no-bugs
"""
TRANSLATION: Final = "pardus_gp/locale/tr/LC_MESSAGES/pardus-gp.mo"
PRE_RELEASE: Final = re.compile(r"\.?(dev|a|b|rc)(\d+)")
WRAPPER: Final = f"""#!/bin/sh
# Pardus GP Client lives in its own virtual environment (see /usr/share/doc/{PACKAGE}).
exec /{APP_DIR}/venv/bin/{PACKAGE} "$@"
"""
COPYRIGHT: Final = f"""Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: {PACKAGE}
Source: {HOMEPAGE}

Files: *
Copyright: 2026 TÜBİTAK BİLGEM
License: GPL-3.0-or-later
 On Debian systems, the full text of the GNU General Public License version 3 can be found in
 /usr/share/common-licenses/GPL-3.

Files: {APP_DIR}/wheels/*
Comment: Third-party wheels installed into /{APP_DIR}/venv; each wheel carries its own license
 (Textual, Rich, Pygments, markdown-it-py and their dependencies: MIT, BSD-2-Clause, PSF-2.0).
"""


def run(*command: str | Path, cwd: Path | None = None) -> None:
    """Run `command`; stop the build if it fails."""
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, cwd=cwd)


def python_version() -> str:
    """Return ``pardus_gp.__version__`` without importing the package."""
    text = (ROOT / "src" / "pardus_gp" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'^__version__ = "([^"]+)"$', text, re.MULTILINE)
    if found is None:
        raise SystemExit("no __version__ in src/pardus_gp/__init__.py")
    return found.group(1)


def debian_version(version: str, revision: int = 1) -> str:
    """Return the Debian version of a Python version: ``0.1.0.dev0`` → ``0.1.0~dev0-1``.

    Pre-releases sort before the release in Debian only with ``~``.
    """
    return f"{PRE_RELEASE.sub(r'~\1\2', version)}-{revision}"


def maintainer() -> str:
    """Return ``Name <email>`` from DEBFULLNAME / DEBEMAIL, else from git's user settings."""
    name = os.environ.get("DEBFULLNAME") or git_config("user.name")
    email = os.environ.get("DEBEMAIL") or git_config("user.email")
    if not name or not email:
        raise SystemExit("set DEBFULLNAME and DEBEMAIL (or git's user.name and user.email)")
    return f"{name} <{email}>"


def git_config(key: str) -> str:
    """Return git's `key` setting, or an empty string."""
    found = subprocess.run(
        ["git", "config", key], capture_output=True, text=True, check=False, cwd=ROOT
    )
    return found.stdout.strip()


def tui_requirements() -> list[str]:
    """Return the ``tui`` extra's requirements from pyproject.toml (the venv installs it)."""
    with (ROOT / "pyproject.toml").open("rb") as file:
        project = tomllib.load(file)["project"]
    return list(project["optional-dependencies"]["tui"])


def export_sources(target: Path) -> None:
    """Copy the files git tracks (as they are now) to `target`: no stale build output."""
    listed = subprocess.run(
        ["git", "ls-files", "-z"], capture_output=True, check=True, cwd=ROOT
    ).stdout.decode()
    for name in filter(None, listed.split("\0")):
        source = ROOT / name
        if source.is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target / name)


def build_wheels(wheels: Path) -> Path:
    """Put our wheel (with translations) and the dependency wheels in `wheels`; return ours."""
    with tempfile.TemporaryDirectory(prefix="pardus-gp-src-") as temporary:
        source = Path(temporary)
        export_sources(source)
        # setup.py compiles po/*.po into the wheel (#58).
        run(sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", wheels, source)
    ours = next(wheels.glob("pardus_gp-*.whl"))
    with zipfile.ZipFile(ours) as wheel:
        if TRANSLATION not in wheel.namelist():
            raise SystemExit(f"{ours.name} has no {TRANSLATION}")
    run(
        sys.executable,
        "-m",
        "pip",
        "download",
        "--dest",
        wheels,
        "--only-binary=:all:",
        "--python-version",
        TARGET_PYTHON,
        "--constraint",
        ROOT / "constraints-dev.txt",
        "--disable-pip-version-check",
        *tui_requirements(),
    )
    native = [wheel.name for wheel in wheels.glob("*.whl") if not wheel.name.endswith("-any.whl")]
    if native:
        raise SystemExit(f"not pure-Python wheels, the package is Architecture: all: {native}")
    return ours


def install(source: Path, target: Path, mode: int = 0o644) -> None:
    """Copy `source` to `target` with `mode`, making its folder."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    target.chmod(mode)


def write(target: Path, text: str, mode: int = 0o644) -> None:
    """Write `text` to `target` with `mode`, making its folder."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    target.chmod(mode)


def control(version: str, size_kib: int) -> str:
    """Return the DEBIAN/control text."""
    return f"""Package: {PACKAGE}
Version: {version}
Architecture: all
Maintainer: {maintainer()}
Installed-Size: {size_kib}
Depends: {", ".join(DEPENDS)}
Recommends: {", ".join(RECOMMENDS)}
Section: net
Priority: optional
Homepage: {HOMEPAGE}
Description: client for Palo Alto Networks GlobalProtect VPN
 Pardus GP Client is a desktop app, a terminal app, a command-line tool and a
 Python library around the GlobalProtect Linux command line (the CLI-only
 GlobalProtect package).
 .
 It runs in its own virtual environment in /{APP_DIR}, built at
 install time from the wheels in this package; nothing is downloaded.
 .
 It is not affiliated with or endorsed by Palo Alto Networks.
"""


def md5sums(root: Path) -> str:
    """Return the DEBIAN/md5sums text: every file of the package but the control files."""
    lines = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and relative.parts[0] != "DEBIAN":
            digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
            lines.append(f"{digest}  {relative.as_posix()}\n")
    return "".join(lines)


def build_package(python: str, version: str, output: Path) -> Path:
    """Build the .deb into `output` and return its path."""
    stage = ROOT / "build" / "deb"
    shutil.rmtree(stage, ignore_errors=True)
    root = stage / "root"
    build_wheels(root / APP_DIR / "wheels")
    for wheel in (root / APP_DIR / "wheels").iterdir():
        wheel.chmod(0o644)
    write(root / "usr" / "bin" / PACKAGE, WRAPPER, 0o755)
    applications = root / "usr" / "share" / "applications"
    for desktop in (f"{APP_ID}.desktop", f"{APP_ID}.Terminal.desktop"):
        install(PACKAGING / desktop, applications / desktop)
    metainfo = f"{APP_ID}.metainfo.xml"
    install(PACKAGING / metainfo, root / "usr" / "share" / "metainfo" / metainfo)
    doc = root / "usr" / "share" / "doc" / PACKAGE
    write(doc / "copyright", COPYRIGHT)
    changelog = doc / "changelog.Debian.gz"
    changelog.write_bytes(
        gzip.compress(
            f"{PACKAGE} ({version}) unstable; urgency=medium\n\n"
            f"  * Build of Pardus GP Client {python}.\n\n"
            f" -- {maintainer()}  {formatdate(localtime=True)}\n".encode(),
            mtime=0,
        )
    )
    changelog.chmod(0o644)
    manual = root / "usr" / "share" / "man" / "man1" / f"{PACKAGE}.1.gz"
    manual.parent.mkdir(parents=True, exist_ok=True)
    manual.write_bytes(gzip.compress((PACKAGING / f"{PACKAGE}.1").read_bytes(), 9, mtime=0))
    manual.chmod(0o644)
    write(root / "usr" / "share" / "lintian" / "overrides" / PACKAGE, LINTIAN_OVERRIDES)

    debian = root / "DEBIAN"
    for script in ("postinst", "prerm", "postrm"):
        text = (PACKAGING / script).read_text(encoding="utf-8")
        write(debian / script, text.replace("@PYTHON_VERSION@", python), 0o755)
    write(debian / "md5sums", md5sums(root))
    size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    write(debian / "control", control(version, (size + 1023) // 1024))

    for directory in [root, *(path for path in root.rglob("*") if path.is_dir())]:
        directory.chmod(0o755)
    output.mkdir(parents=True, exist_ok=True)
    package = output / f"{PACKAGE}_{version}_all.deb"
    run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", root, package)
    return package


def build_bundle(package: Path, globalprotect: Path, version: str, output: Path) -> Path:
    """Put `package`, `globalprotect` and install.sh in a folder and a .tar.gz; return the tar."""
    name = f"{PACKAGE}-bundle_{version}"
    folder = output / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy2(package, folder / package.name)
    shutil.copy2(globalprotect, folder / globalprotect.name)
    install(PACKAGING / "install.sh", folder / "install.sh", 0o755)
    archive = output / f"{name}.tar.gz"
    run("tar", "--owner=0", "--group=0", "-czf", archive, "-C", output, name)
    return archive


def main() -> int:
    """Build the package, and the bundle when GlobalProtect's package is given."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--globalprotect",
        type=Path,
        help="GlobalProtect's CLI-only package (GlobalProtect_deb-*.deb), to make the bundle",
    )
    parser.add_argument("--output", type=Path, default=DIST, help="where to put the results")
    parser.add_argument("--revision", type=int, default=1, help="Debian revision (default 1)")
    args = parser.parse_args()
    if args.globalprotect is not None and not args.globalprotect.name.startswith(
        "GlobalProtect_deb-"
    ):
        parser.error("--globalprotect must be the CLI-only GlobalProtect_deb-*.deb")
    python = python_version()
    version = debian_version(python, args.revision)
    package = build_package(python, version, args.output)
    print(f"built {package}")
    if args.globalprotect is not None:
        print(f"built {build_bundle(package, args.globalprotect, version, args.output)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
