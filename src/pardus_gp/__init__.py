# SPDX-License-Identifier: GPL-3.0-or-later
"""Pardus GP Client: a Python wrapper for the GlobalProtect Linux CLI.

Pardus GP Client is a client for Palo Alto Networks GlobalProtect. It is not affiliated with or
endorsed by Palo Alto Networks.
"""

from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPCommandFailed,
    GPCommandUnavailable,
    GPError,
    GPNotInstalled,
    GPParseError,
    GPTimeout,
    GPUnsupportedVersion,
)
from pardus_gp.i18n import get_language, set_language
from pardus_gp.models import CommandResult, CommandSpec, Version
from pardus_gp.runner import Runner, SubprocessRunner

__version__ = "0.1.0.dev0"

__all__ = [
    "CommandResult",
    "CommandSpec",
    "GPCommandFailed",
    "GPCommandUnavailable",
    "GPError",
    "GPNotInstalled",
    "GPParseError",
    "GPTimeout",
    "GPUnsupportedVersion",
    "GlobalProtect",
    "Runner",
    "SubprocessRunner",
    "Version",
    "__version__",
    "get_language",
    "set_language",
]
