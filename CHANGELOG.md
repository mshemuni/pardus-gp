# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Project scaffold: `pyproject.toml`, `src/pardus_gp` package, GPL-3.0-or-later license.
- `pardus_gp.utils`: constants, `Fixer` and `Checker`.
- `pardus_gp.i18n`: gettext setup with English and Turkish.
- tox environments for tests (Python 3.13, 3.14), lint (ruff), type check (mypy) and translations.
- `GlobalProtect` client: `version()`, `check_version()` (requires 6.2.8+), `commands()`, `supports()`,
  `is_cli_build()`.
- `SubprocessRunner` and the `Runner` protocol for running `globalprotect` (timeouts, no shell).
- Exceptions: `GPError`, `GPNotInstalled`, `GPTimeout`, `GPCommandUnavailable`, `GPCommandFailed`,
  `GPParseError`, `GPUnsupportedVersion` (stable `code`, translated messages).
