# SPDX-License-Identifier: GPL-3.0-or-later
"""Pardus GP Client: a Python wrapper for the GlobalProtect Linux CLI.

Pardus GP Client is a client for Palo Alto Networks GlobalProtect. It is not affiliated with or
endorsed by Palo Alto Networks.
"""

from pardus_gp.auth import Authentication, CertificateAuth, SAMLAuth, UsernameAuth
from pardus_gp.challenge import (
    Challenge,
    ChallengeHandler,
    ChallengeKind,
    Prompt,
    PromptKind,
    PromptPatterns,
)
from pardus_gp.client import GlobalProtect
from pardus_gp.errors import (
    GPAuthError,
    GPBusy,
    GPChallengeCancelled,
    GPChallengeRequired,
    GPCommandFailed,
    GPCommandUnavailable,
    GPError,
    GPKeyringUnavailable,
    GPNotAllowed,
    GPNotConnected,
    GPNotInstalled,
    GPOtherUser,
    GPParseError,
    GPPortalChanged,
    GPTimeout,
    GPUnsupportedVersion,
    GPUsageError,
)
from pardus_gp.i18n import get_language, set_language
from pardus_gp.models import (
    CommandResult,
    CommandSpec,
    ConnectionDetails,
    ConnectionState,
    Directories,
    DnsSettings,
    HostState,
    InfoNode,
    KnownPortal,
    ManualGateway,
    SslOnlySetting,
    Statistics,
    Status,
    Version,
)
from pardus_gp.network import NetworkManager
from pardus_gp.output import format_result
from pardus_gp.runner import InteractiveRunner, PtyRunner, Runner, SubprocessRunner
from pardus_gp.settings import Settings, load_settings, save_settings, settings_path
from pardus_gp.watcher import StatusWatcher

__version__ = "0.1.2"

__all__ = [
    "Authentication",
    "CertificateAuth",
    "Challenge",
    "ChallengeHandler",
    "ChallengeKind",
    "CommandResult",
    "CommandSpec",
    "ConnectionDetails",
    "ConnectionState",
    "Directories",
    "DnsSettings",
    "GPAuthError",
    "GPBusy",
    "GPChallengeCancelled",
    "GPChallengeRequired",
    "GPCommandFailed",
    "GPCommandUnavailable",
    "GPError",
    "GPKeyringUnavailable",
    "GPNotAllowed",
    "GPNotConnected",
    "GPNotInstalled",
    "GPOtherUser",
    "GPParseError",
    "GPPortalChanged",
    "GPTimeout",
    "GPUnsupportedVersion",
    "GPUsageError",
    "GlobalProtect",
    "HostState",
    "InfoNode",
    "InteractiveRunner",
    "KnownPortal",
    "ManualGateway",
    "NetworkManager",
    "Prompt",
    "PromptKind",
    "PromptPatterns",
    "PtyRunner",
    "Runner",
    "SAMLAuth",
    "Settings",
    "SslOnlySetting",
    "Statistics",
    "Status",
    "StatusWatcher",
    "SubprocessRunner",
    "UsernameAuth",
    "Version",
    "__version__",
    "format_result",
    "get_language",
    "load_settings",
    "save_settings",
    "set_language",
    "settings_path",
]
