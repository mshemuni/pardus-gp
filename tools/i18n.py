# SPDX-License-Identifier: GPL-3.0-or-later
"""Translation workflow for Pardus GP Client (GNU gettext).

Usage::

    python tools/i18n.py update   # regenerate po/pardus-gp.pot, merge it into po/*.po
    python tools/i18n.py check    # fail if the template is outdated or a .po is incomplete
    python tools/i18n.py build    # compile po/*.po into src/pardus_gp/locale/<lang>/LC_MESSAGES/

Needs ``xgettext``, ``msgmerge``, ``msgcmp`` and ``msgfmt`` (Debian package ``gettext``).
"""

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parent.parent
SOURCE_DIR: Final = ROOT / "src" / "pardus_gp"
PO_DIR: Final = ROOT / "po"
DOMAIN: Final = "pardus-gp"
TEMPLATE: Final = PO_DIR / f"{DOMAIN}.pot"
LOCALE_DIR: Final = SOURCE_DIR / "locale"
# Header lines that change on every run and must not count as a difference.
VOLATILE_HEADER: Final = re.compile(r'^"POT-Creation-Date: .*"$', re.MULTILINE)
STATISTICS: Final = re.compile(
    r"(?P<translated>\d+) translated messages?"
    r"(?:, (?P<fuzzy>\d+) fuzzy translations?)?"
    r"(?:, (?P<untranslated>\d+) untranslated messages?)?"
)


def source_files() -> list[Path]:
    """Return the Python files to extract messages from, in a stable order."""
    return sorted(path for path in SOURCE_DIR.rglob("*.py") if LOCALE_DIR not in path.parents)


def po_files() -> list[Path]:
    """Return the translation files (``po/<lang>.po``)."""
    return sorted(PO_DIR.glob("*.po"))


def run(*command: str | Path) -> subprocess.CompletedProcess[str]:
    """Run a gettext tool; raise with its output if it fails."""
    result = subprocess.run(
        [str(part) for part in command], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"{command[0]} failed:\n{result.stdout}{result.stderr}")
    return result


def extract(output: Path) -> None:
    """Write the message template for all source files to `output`."""
    run(
        "xgettext",
        "--language=Python",
        "--from-code=UTF-8",
        "--keyword=_",
        "--keyword=ngettext:1,2",
        "--add-comments=Translators:",
        "--sort-by-file",
        "--add-location=file",  # no line numbers: moving code must not change the template
        f"--package-name={DOMAIN}",
        f"--output={output}",
        *(path.relative_to(ROOT) for path in source_files()),
    )


def update() -> None:
    """Regenerate the template and merge it into every ``.po`` file."""
    extract(TEMPLATE)
    for po in po_files():
        run("msgmerge", "--quiet", "--update", "--backup=none", po, TEMPLATE)
    print(f"Updated {TEMPLATE.relative_to(ROOT)} and {len(po_files())} translation(s).")


def check() -> int:
    """Return 0 if the template is current and every translation complete; else print why, 1."""
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / TEMPLATE.name
        extract(fresh)
        current = TEMPLATE.read_text(encoding="utf-8") if TEMPLATE.exists() else ""
        if VOLATILE_HEADER.sub("", fresh.read_text(encoding="utf-8")) != VOLATILE_HEADER.sub(
            "", current
        ):
            problems.append(f"{TEMPLATE.relative_to(ROOT)} is outdated: run `tools/i18n.py update`")
    for po in po_files():
        name = po.relative_to(ROOT)
        try:
            run("msgcmp", "--use-untranslated", po, TEMPLATE)
        except RuntimeError as error:
            problems.append(f"{name} is not merged with the template:\n{error}")
        stats = run("msgfmt", "--check", "--statistics", "--output-file=/dev/null", po).stderr
        match = STATISTICS.search(stats)
        if match is None:
            problems.append(f"{name}: cannot read msgfmt statistics: {stats.strip()}")
        elif int(match["fuzzy"] or 0) or int(match["untranslated"] or 0):
            problems.append(f"{name}: incomplete ({stats.strip()})")
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"Translations OK: {', '.join(po.stem for po in po_files())}.")
    return 1 if problems else 0


def build(locale_dir: Path = LOCALE_DIR) -> None:
    """Compile every ``.po`` file into ``<locale_dir>/<lang>/LC_MESSAGES/pardus-gp.mo``."""
    for po in po_files():
        target = locale_dir / po.stem / "LC_MESSAGES" / f"{DOMAIN}.mo"
        target.parent.mkdir(parents=True, exist_ok=True)
        run("msgfmt", "--check", f"--output-file={target}", po)
        print(f"Built {target.relative_to(ROOT) if ROOT in target.parents else target}")


def main(argv: list[str] | None = None) -> int:
    """Run the command named on the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=["update", "check", "build"])
    parser.add_argument("--locale-dir", type=Path, default=LOCALE_DIR, help="output for `build`")
    args = parser.parse_args(argv)
    if args.command == "update":
        update()
    elif args.command == "check":
        return check()
    else:
        build(args.locale_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
