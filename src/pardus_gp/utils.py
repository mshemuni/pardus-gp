# SPDX-License-Identifier: GPL-3.0-or-later
"""Constants and the `Fixer` / `Checker` helpers of the core package.

Conventions (todo.md §5):

- Every constant of this package lives here, in UPPER_CASE, typed ``Final``.
- `Fixer` has only static methods. Each takes a value and returns a corrected value of the right
  type, or raises if the value cannot be fixed.
- `Checker` has only static methods named ``is_…`` / ``has_…``. Each returns a ``bool`` and never
  raises; the caller decides which error to raise.
- Sub-packages have their own ``utils.py`` whose ``Fixer`` / ``Checker`` inherit from these.
"""

import ipaddress
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, TypeIs

from pardus_gp.i18n import _
from pardus_gp.models import ConnectionState

# ---------------------------------------------------------------- application

APP_NAME: Final = "Pardus GP Client"
# Shown in every frontend: CLI `--version`, the TUI's footer and About dialog, the GUI's (#42).
# A name, not translated.
APP_COPYRIGHT: Final = "© TÜBİTAK BİLGEM"
APP_LICENSE: Final = "GPL-3.0-or-later"
LOGGER_NAME: Final = "pardus_gp"

# ---------------------------------------------------------------- GlobalProtect client

GP_BINARY_NAME: Final = "globalprotect"
GP_BINARY_PATH: Final = Path("/usr/bin/globalprotect")
# Oldest client we support (todo.md §3): (major, minor, patch).
MIN_GP_VERSION: Final = (6, 2, 8)
# Seconds a one-shot command may run.
DEFAULT_TIMEOUT: Final = 30.0
# Seconds a command waits for another command of this program to end (#45). The client runs one
# session at a time and each command takes about 1.2 s, so a few short ones queue well within it;
# behind a connect waiting for an OTP the wait ends with `GPBusy`.
SESSION_WAIT: Final = 10.0
# `show --version` prints e.g. "GlobalProtect: 6.2.8-1057".
GP_VERSION_PATTERN: Final = re.compile(
    r"GlobalProtect:\s*(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<build>\d+))?"
)
# A rejected command prints one of these and still exits with code 0. The UI build then lists the
# accepted commands; the CLI-only build prints only its line (#2).
GP_UNAVAILABLE_MARKERS: Final = ("Cannot parse your input.", "Cannot parse command line.")
# The CLI-only build reports errors only as text, also with exit code 0 (#7). A line
# "Error: <message>" means the command failed.
GP_ERROR_LINE_PATTERN: Final = re.compile(r"^Error:[ \t]*(?P<message>.*?)[ \t]*$", re.MULTILINE)
# Output that starts with one of these: the client rejected the options or their values, e.g.
# "Wrong usage, …" (`connect --help`), "Usage: …" (`set-config`), "Unknown debug level. …".
GP_USAGE_ERROR_MARKERS: Final = ("Wrong usage", "Usage:", "Unknown debug level.")
# Output that starts with one of these: there is no connection to act on, e.g. `disconnect` with
# nothing connected prints "Configuration was not downloaded, cannot be disconnected." (#17).
GP_NOT_CONNECTED_MARKERS: Final = ("Configuration was not downloaded",)
# Output that starts with one of these: another `globalprotect` session runs. The CLI allows one at
# a time; while e.g. a `connect` waits at a prompt, every other command (`show --status`,
# `show --error`, `disconnect`, …) prints this line and exits with code 1 (#41).
GP_BUSY_MARKERS: Final = (
    "Unable to establish a new GlobalProtect connection as a GlobalProtect connection is already "
    "established",
)
# First line of the agent's refusal when it runs for another user (#62). PanGPA runs per user on the
# fixed port 127.0.0.1:4769 and rejects a CLI with another uid; every command that asks it
# (`show --status`, `show --error`, `connect`, …) prints "GlobalProtect is running for user
# <name>." and "Please logout and and login back as the intended user to use the agent.", exit 0.
GP_OTHER_USER_PATTERN: Final = re.compile(
    r"^GlobalProtect is running for user[ \t]+(?P<user>.*?)\.?[ \t]*$"
)
# `show --error` with no error remembered prints "No error." (seen after a connect and a
# disconnect, #28); compared case-folded, without trailing dots.
GP_NO_ERROR_TEXTS: Final = ("no error",)
# Commands whose output looks like an error but is data: `help` starts with "Usage: globalprotect …"
# and `show --error` prints the client's last error ("Error: …").
GP_DATA_OUTPUT_ARGS: Final = (("help",), ("show", "--error"))
# One command per line in the help list, e.g. " launch-ui [--recover]".
GP_COMMAND_LINE_PATTERN: Final = re.compile(r"^\s*[a-z][a-z-]*(?:\s|$)")
# Options each command accepts, per client release (major, minor, patch), from `man globalprotect`
# (todo.md §10). The CLI-only build's `help` lists no options, and `<command> --help` does not exist
# (#6). Used when `help` gives a command no options. A command missing here accepts any options; an
# empty tuple means none. A client uses the newest release here that is not newer than itself.
GP_KNOWN_OPTIONS: Final[Mapping[tuple[int, int, int], Mapping[str, tuple[str, ...]]]] = {
    (6, 2, 8): {
        "collect-log": (),
        "connect": ("-p", "--portal", "-g", "--gateway", "-u", "--username"),
        "disconnect": ("--reason", "--passcode", "--ticket"),
        "import-certificate": ("--location",),
        "launch-ui": ("--recover",),
        "quit": (),
        "rediscover-network": (),
        "remove-user": (),
        "report-issue": ("--diag",),
        "resubmit-hip": (),
        "set-config": ("--ssl-only",),
        "set-log": ("-l", "--level"),
        "set-preferred-gateway": ("--name",),
        "show": (
            "--details",
            "--error",
            "--gp-dir",
            "--help",
            "--host-state",
            "--manual-gateway",
            "--notification",
            "--ssl-only",
            "--statistics",
            "--status",
            "--welcome-page",
            "--version",
        ),
    },
}
# Per-user GlobalProtect agent settings: remembered portals and usernames (todo.md §11).
# Read-only for us. Not valid XML: element names like <Settings\vpn.example.com> contain "\".
GP_USER_DIR_NAME: Final = ".GlobalProtect"
GP_AGENT_SETTINGS_NAME: Final = "pangpa.xml"
GP_AGENT_SETTINGS_MAX_BYTES: Final = 1_048_576  # larger files are ignored
GP_LAST_PORTAL_PATTERN: Final = re.compile(r"<LastUrl>\s*([^<]*?)\s*</LastUrl>")
GP_PORTAL_SECTION_PATTERN: Final = re.compile(
    r"<Settings\\(?P<portal>[^>\s]+)>(?P<body>.*?)</Settings\\(?P=portal)>", re.DOTALL
)
GP_PORTAL_USERNAME_PATTERN: Final = re.compile(r"<username>\s*([^<]*?)\s*</username>")
# Terminal escape sequences, which the CLI prints even into a pipe (`help` underlines words, #5):
# CSI ("ESC[4m"), OSC ("ESC]…BEL" or "ESC]…ESC\"), and two-byte escapes ("ESC=", "ESC(B").
ANSI_ESCAPE_PATTERN: Final = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI: parameters, intermediates, final byte
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC: up to BEL or ST
    r"|\x1b[ -/]*[0-~]"  # other escapes: optional intermediates, final byte
)
# `show --ssl-only` prints "yes" or "no", optionally followed by a note in parentheses; the CLI-only
# build printed "no(Not allowed to change)" when the portal locks the setting (#12).
GP_SSL_ONLY_PATTERN: Final = re.compile(
    r"^(?P<value>yes|no)[ \t]*(?:\((?P<note>[^)]*)\))?$", re.IGNORECASE
)
GP_SSL_ONLY_LOCKED: Final = "Not allowed to change"
# `set-config --ssl-only` takes "yes" or "no". The man page's bare toggle (`set-config --ssl-only`)
# is rejected with "Usage: set-config --ssl-only [yes|no]" (tried on the VM, #12).
GP_SSL_ONLY_VALUES: Final = {True: "yes", False: "no"}
# A failed `set-config` prints e.g. "Set ssl-only is failed, error is  Not allowed from portal." and
# exits with code 0 (#12).
GP_SET_FAILED_PATTERN: Final = re.compile(
    r"^Set[ \t]+(?P<setting>\S+)[ \t]+is failed, error is[ \t]*(?P<reason>.*?)[ \t]*$",
    re.MULTILINE,
)
# The reason a portal-locked setting gives.
GP_SET_NOT_ALLOWED: Final = "Not allowed from portal"
# `import-certificate` success text (from Palo Alto docs; verify on the CLI-only client, M2).
GP_IMPORT_CERTIFICATE_OK: Final = "Import certificate is successful"
# `remove-user` after its (y/n) question was answered y (#21).
GP_REMOVE_USER_OK: Final = "Saved user credentials removed successfully"

# ---------------------------------------------------------------- status watcher (#36)

# The client's event log. Only its mtime/size/inode are read, never its text (todo.md §3).
GP_EVENT_LOG: Final = Path("/opt/paloaltonetworks/globalprotect/pan_gp_event.log")
# Seconds between `show --status` polls while the state is changing, and while it is settled.
WATCH_FAST_INTERVAL: Final = 1.5
WATCH_SLOW_INTERVAL: Final = 10.0
# Seconds between looks at the event log.
WATCH_DOORBELL_INTERVAL: Final = 1.0

# ---------------------------------------------------------------- gateway DNS (#60)

# PanGPS only edits a stored `gpd0` profile on NetworkManager systems, so the library gives the live
# tunnel device the gateway's DNS servers itself, through nmcli; never by writing /etc/resolv.conf.
NMCLI_PATH: Final = Path("/usr/bin/nmcli")
# Seconds an nmcli command may run.
NMCLI_TIMEOUT: Final = 10.0
# `nmcli -g` separates the values of one field with " | ".
NMCLI_VALUE_SEPARATOR: Final = "|"
# The tunnel device PanGPS creates.
GP_TUNNEL_DEVICE: Final = "gpd0"
# The resolv.conf PanGPS writes on every connect but does not install there. Only read: the servers
# under the first marker, up to the second (the system's own servers follow it).
GP_RESOLV_PATH: Final = Path("/opt/paloaltonetworks/globalprotect/network/config/resolv.conf")
GP_RESOLV_ADDED_MARKER: Final = "### Added by GlobalProtect ###"
GP_RESOLV_ORIGINAL_MARKER: Final = "### Original Contents ###"
GP_RESOLV_MAX_BYTES: Final = 65_536  # larger files are ignored
GP_NAMESERVER_PATTERN: Final = re.compile(r"^[ \t]*nameserver[ \t]+(\S+)", re.MULTILINE)
# The gateway's DNS suffixes (search domains), on a `search` line in the same part of that file. The
# line is written only when the gateway sends suffixes: its exact form is not recorded yet.
GP_SEARCH_PATTERN: Final = re.compile(r"^[ \t]*search[ \t]+(.*)$", re.MULTILINE)
# A DNS domain name, e.g. "corp.example.com": dot-separated labels of letters, digits, "_" and "-".
DOMAIN_PATTERN: Final = re.compile(
    r"(?=.{1,253}$)(?!-)[A-Za-z0-9_-]{1,63}(?<!-)(?:\.(?!-)[A-Za-z0-9_-]{1,63}(?<!-))*\.?"
)
# NetworkManager's DNS priority for the tunnel: below a connection's default (100), so its servers
# come first in /etc/resolv.conf and the LAN resolver stays after them.
GATEWAY_DNS_PRIORITY: Final = 50

# ---------------------------------------------------------------- other commands (#27)

# One "Label: value" line of `show --details`, `--statistics` and `--gp-dir`.
GP_LABEL_LINE_PATTERN: Final = re.compile(
    r"^[ \t]*(?P<label>[A-Za-z][^:\n]*?)[ \t]*:[ \t]*(?P<value>.*?)[ \t]*$", re.MULTILINE
)
# `show --details` labels (case-folded) -> ConnectionDetails fields. Every value is empty while
# disconnected; while connected `Gateway Location` stayed empty (#34).
GP_DETAILS_LABELS: Final[Mapping[str, str]] = {
    "gateway name": "gateway_name",
    "gateway description": "gateway_description",
    "assigned ip address": "assigned_ip",
    "gateway ip address": "gateway_ip",
    "gateway location": "gateway_location",
    "protocol": "protocol",
    "uptime(sec)": "uptime",
}
# `show --statistics` labels (case-folded; the client writes "Packet Out") -> Statistics fields.
GP_STATISTICS_LABELS: Final[Mapping[str, str]] = {
    "bytes in": "bytes_in",
    "bytes out": "bytes_out",
    "packets in": "packets_in",
    "packet out": "packets_out",
    "packets out": "packets_out",
    "packet in error": "errors_in",
    "packet out error": "errors_out",
}
# What `show --host-state`, `--notification` and `--welcome-page` print when they have nothing.
GP_NO_HOST_STATE: Final = "Host State info is not available"
GP_NO_NOTIFICATION: Final = "There is no notification"
GP_NO_WELCOME_PAGE: Final = "There is no welcome page"
# Categories `show --host-state` takes (man page). 6.2.8 prints the whole report for each (#27).
GP_HOST_STATE_CATEGORIES: Final = ("hip-interval", "generate-time", "host-info", "antivirus")
# `show --manual-gateway` is a table under the header "Name  Address  Preferred".
GP_MANUAL_GATEWAY_COLUMNS: Final = ("Name", "Address", "Preferred")
# Preferred-column values that do not mark a gateway. A gateway that is not preferred has an empty
# column, while connected too (#34); the marked value is not recorded yet.
GP_NOT_PREFERRED_VALUES: Final = ("", "no", "false", "0")
# `show --gp-dir` labels.
GP_WORKING_DIR_LABEL: Final = "GlobalProtect Working Directory"
GP_USER_DIR_LABEL: Final = "GlobalProtect User Directory"
# `collect-log` ends with "The support file is saved to <path>"; it takes about 6 s.
GP_SUPPORT_FILE_PATTERN: Final = re.compile(
    r"The support file is saved to[ \t]+(?P<path>\S.*?)[ \t]*$", re.MULTILINE
)
COLLECT_LOG_TIMEOUT: Final = 120.0
# `resubmit-hip` success text (recorded while disconnected, #27).
GP_RESUBMIT_HIP_OK: Final = "Resubmit is successful"
# `set-log --level` values (man page; the client rejects others with "Unknown debug level.").
GP_LOG_LEVELS: Final = ("debug", "dump")
# `set-log --level` success text (recorded with debug while connected, #35).
GP_SET_LOG_OK: Final = "Set is successful"
# `set-preferred-gateway` failures; it exits 0 with these. Without --name, while disconnected:
# "Cannot find gateway name info, please try again..."; with --name: "Invalid response from
# PanGPA.", while disconnected (#27) and also while connected to a portal with one manual gateway
# (#35). Its success text has never been seen.
GP_PREFERRED_GATEWAY_FAILURES: Final = (
    "Cannot find gateway name info",
    "Invalid response from PanGPA",
)
# `show --status` prints "GlobalProtect status: <state>"; a successful `disconnect` prints the same
# line with a capital S ("GlobalProtect Status: Disconnected", #18). Recorded states: "Disconnected"
# (fresh install) and "OnDemand mode." (after a connect and a disconnect, #22).
GP_STATUS_PATTERN: Final = re.compile(
    r"^[ \t]*GlobalProtect[ \t]+status:[ \t]*(?P<state>.*?)[ \t]*$", re.MULTILINE | re.IGNORECASE
)
# State words, compared case-folded without blanks and trailing dots. "OnDemand mode" is how an
# on-demand portal's client says it is not connected (it waits for the user to connect, #22).
# During a connect it reports the step it is at, as `connect` prints them: "Discovering network..."
# was seen on the VM (#29); "Retrieving configuration..." is a guess from `connect`'s output.
GP_STATES: Final[Mapping[str, ConnectionState]] = {
    "connected": ConnectionState.CONNECTED,
    "connecting": ConnectionState.CONNECTING,
    "retrievingconfiguration": ConnectionState.CONNECTING,
    "discoveringnetwork": ConnectionState.CONNECTING,
    "disconnected": ConnectionState.DISCONNECTED,
    "disconnecting": ConnectionState.DISCONNECTING,
    "ondemandmode": ConnectionState.DISCONNECTED,
}
# A successful `connect` ends with a line "Connected" after "Connecting..." (#11, #22).
GP_CONNECTED_PATTERN: Final = re.compile(r"^[ \t]*Connected[ \t]*$", re.MULTILINE)
# `connect` names who asks before its credential prompts: `<portal> - Enter login credentials`, or
# `<gateway> - Authentication Failed. Enter login credentials` when the gateway asks again (#19).
GP_LOGIN_HOST_PATTERN: Final = re.compile(
    r"^[ \t]*(?P<host>\S+)[ \t]+-[ \t]+(?:.*?[ \t])?Enter login credentials[ \t]*$",
    re.MULTILINE | re.IGNORECASE,
)

# ---------------------------------------------------------------- interactive commands (pty)

# Seconds `connect` may run, not counting the time the user spends answering prompts.
CONNECT_TIMEOUT: Final = 180.0
# Seconds of silence after which output that looks like a prompt is treated as one.
PROMPT_IDLE_SECONDS: Final = 0.3
# Bytes read from the pseudo-terminal at a time.
PTY_READ_SIZE: Final = 4096
# The last line looks like a question: ends in ":" or "?" (e.g. "Password: ", "(y/n)?").
PROMPT_SHAPE_PATTERN: Final = re.compile(r"[:?]\s*$")
# Prompt rules, first match wins: (prompt kind name, case-insensitive regex on the prompt line).
# The words differ per command: "passcode" is the certificate passphrase for import-certificate,
# but a one-time code during connect.
# Portals ask in their own language (#20): the connect rules know English and Turkish words. Turkish
# words take suffixes ("Şifreniz", "Kodunu"), so they are matched as word starts; ASCII spellings
# ("Kullanici adi", "Sifre") are accepted too. Only "OTP Kodunu Giriniz:" is recorded so far (#11).
# The client rejected the login. After a wrong OTP it prints "Invalid username or password:" with
# no newline, so it looks like a prompt (#11, #47); it is never answered.
GP_LOGIN_REJECTED_PATTERN: Final = re.compile(
    r"\binvalid\s+user\s*name\s+or\s+password\b", re.IGNORECASE
)
CONNECT_PROMPT_RULES: Final = (
    ("CONFIRM", r"\(\s*y\s*/\s*n\s*\)|\[\s*y\s*/\s*n\s*\]"),
    # Strong MFA words first, so "One-time password:" is a challenge, not the login password.
    ("CHALLENGE", r"\b(otp|one[- ]time|challenge|token|passcode|sms|verification)\b"),
    ("CHALLENGE", r"\btek\s+kullan[ıi]ml[ıi]k|\bdo[ğg]rulama"),
    ("PASSWORD", r"\bpassword\b|\bparola|\b[şs]ifre"),
    ("USERNAME", r"\buser\s*name\b|\buser\b|\blogin\b|\bkullan[ıi]c[ıi]"),
    ("CHALLENGE", r"\b(code|pin|response)\b|\bkod"),
)
CERTIFICATE_PROMPT_RULES: Final = (
    ("CONFIRM", r"\(\s*y\s*/\s*n\s*\)|\[\s*y\s*/\s*n\s*\]"),
    ("PASSPHRASE", r"\b(passcode|passphrase|password|pin)\b"),
)
# `disconnect`: an administrator may require a passcode to disable the app (man page). We never put
# it on the command line, so it is answered at a prompt; the prompt text is not recorded yet (#13).
# Other questions (a reason or ticket asked for) become challenges.
DISCONNECT_PROMPT_RULES: Final = (
    ("CONFIRM", r"\(\s*y\s*/\s*n\s*\)|\[\s*y\s*/\s*n\s*\]"),
    ("PASSPHRASE", r"\bpass\s*code\b"),
)
# `remove-user` asks only `Do you want to continue(y/n)?` (#21); anything else is a challenge.
REMOVE_USER_PROMPT_RULES: Final = (("CONFIRM", r"\(\s*y\s*/\s*n\s*\)|\[\s*y\s*/\s*n\s*\]"),)
# A challenge mentioning these words is an SMS code; other challenges are authenticator codes.
SMS_CHALLENGE_PATTERN: Final = re.compile(
    r"\bsms\b|text message|\bphone\b|k[ıi]sa\s+mesaj|\btelefon", re.IGNORECASE
)
CONFIRM_YES: Final = "y"
CONFIRM_NO: Final = "n"
# A yes/no question's own hint, dropped when a frontend shows Yes/No buttons instead
# (`pardus_gp.dialogs`, TUI and GUI).
YES_NO_HINT_PATTERN: Final = re.compile(
    r"\s*(\[\s*y\s*/\s*N\s*\]|\(\s*y\s*/\s*n\s*\))\s*\??\s*$", re.I
)
# A command refused because GlobalProtect is busy (e.g. our own status poll) is tried this many
# times, this many seconds apart, before an app's Advanced page reports it (`frontend.when_free`).
BUSY_RETRIES: Final = 4
BUSY_RETRY_SECONDS: Final = 0.5
# Seconds a worker waiting for a dialog's answer sleeps between checks that the app still runs.
DIALOG_POLL_SECONDS: Final = 0.2
# Host name, IPv4 or [IPv6] address, optional :port. Must not start with "-".
HOST_PATTERN: Final = re.compile(r"(?=.{1,253}$)[A-Za-z0-9\[][A-Za-z0-9.:\[\]_-]*")
# Shown instead of secrets in repr() and logs.
SECRET_MASK: Final = "***"  # noqa: S105 - the mask, not a secret

# ---------------------------------------------------------------- command-line tool and output

CLI_PROG: Final = "pardus-gp"
# Version of the machine-readable (JSON) output; raised when a key changes meaning or goes away.
JSON_SCHEMA: Final = 1
# Exit codes of the `pardus-gp` command (todo.md §10a).
EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_USAGE: Final = 2
EXIT_INTERRUPTED: Final = 130
# Error codes of the command's own failures (GPError subclasses bring their own `code`).
CLI_USAGE_CODE: Final = "usage"
CLI_OS_ERROR_CODE: Final = "os_error"
CLI_INTERRUPTED_CODE: Final = "interrupted"
CLI_TUI_UNAVAILABLE_CODE: Final = "tui_unavailable"  # --tui without Textual
CLI_GUI_UNAVAILABLE_CODE: Final = "gui_unavailable"  # --gui without GTK 4 / libadwaita
# Questions are asked on the controlling terminal, so they work with stdin piped (--password-stdin).
TTY_PATH: Final = Path("/dev/tty")
# Set and not empty: no colors (https://no-color.org).
NO_COLOR_ENV: Final = "NO_COLOR"
ANSI_RESET: Final = "\x1b[0m"
STATE_COLORS: Final[Mapping[ConnectionState, str]] = {
    ConnectionState.CONNECTED: "\x1b[32m",  # green
    ConnectionState.CONNECTING: "\x1b[33m",  # yellow
    ConnectionState.DISCONNECTING: "\x1b[33m",
    ConnectionState.ERROR: "\x1b[31m",  # red
}
# `ssl-only on|off`.
SSL_ONLY_CHOICES: Final[Mapping[str, bool]] = {"on": True, "off": False}

# ---------------------------------------------------------------- logging (todo.md §3)

# The journal's syslog socket; messages from a normal user go to that user's journal.
JOURNAL_SOCKET: Final = Path("/dev/log")
# Syslog tag "pardus-gp[<pid>]: ": journald stores it as SYSLOG_IDENTIFIER
# (`journalctl -t pardus-gp`).
JOURNAL_IDENT: Final = "pardus-gp[{pid}]: "
JOURNAL_FORMAT: Final = "%(name)s: %(message)s"
STDERR_LOG_FORMAT: Final = "pardus-gp: %(levelname)s: %(name)s: %(message)s"

# ---------------------------------------------------------------- saved passwords (todo.md §8)

# Secret Service schema of the passwords we save; attributes portal and username.
KEYRING_SCHEMA_NAME: Final = "org.pardus.gp.Password"
KEYRING_PORTAL_ATTRIBUTE: Final = "portal"
KEYRING_USERNAME_ATTRIBUTE: Final = "username"
KEYRING_LABEL: Final = "Pardus GP Client: {username}@{portal}"
# The Secret Service alias of the keyring new passwords go to ("login" on GNOME Keyring).
KEYRING_COLLECTION_ALIAS: Final = "default"

# ---------------------------------------------------------------- our own settings (todo.md §12)

# `$XDG_CONFIG_HOME/pardus-gp/settings.ini`, or `~/.config/pardus-gp/settings.ini` when the
# variable is unset, empty or not an absolute path (XDG Base Directory spec).
XDG_CONFIG_HOME_ENV: Final = "XDG_CONFIG_HOME"
XDG_CONFIG_HOME_DEFAULT: Final = Path(".config")  # under the home folder
SETTINGS_DIR_NAME: Final = "pardus-gp"
SETTINGS_FILE_NAME: Final = "settings.ini"
# A file that cannot be parsed is kept under this suffix when new settings are saved.
SETTINGS_BROKEN_SUFFIX: Final = ".broken"
# Larger files are not read (a settings file is a few lines).
SETTINGS_MAX_BYTES: Final = 64 * 1024
# "Follow the system" for language and theme.
SETTING_SYSTEM: Final = "system"
THEMES: Final = ("system", "light", "dark")
# Themes the `system` theme turns into; the second is used when the desktop gives no preference.
THEME_DARK: Final = "dark"
THEME_LIGHT: Final = "light"

# ---------------------------------------------------------------- desktop appearance (#39)
# The XDG desktop portal's Settings interface (todo.md §13). `ReadOne` is new (portal 1.15); older
# portals (e.g. KDE on Debian 12) only have `Read`, whose value is a variant inside a variant.
PORTAL_BUS_NAME: Final = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH: Final = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS_INTERFACE: Final = "org.freedesktop.portal.Settings"
PORTAL_READ_METHODS: Final = ("ReadOne", "Read")
PORTAL_CHANGED_SIGNAL: Final = "SettingChanged"
APPEARANCE_NAMESPACE: Final = "org.freedesktop.appearance"
COLOR_SCHEME_KEY: Final = "color-scheme"
# `color-scheme` values: 0 no preference, 1 dark, 2 light; anything else is no preference.
COLOR_SCHEMES: Final[Mapping[int, str]] = {1: THEME_DARK, 2: THEME_LIGHT}
# XFCE's settings store over D-Bus (#46). XFCE does not fill the portal's color-scheme (it answers
# 0), so when the portal has no preference the GTK theme name is used: Pardus XFCE's dark theme is
# `pardus-xfce-dark`. xfconf announces changes with PropertyChanged(channel, property, value).
XFCONF_BUS_NAME: Final = "org.xfce.Xfconf"
XFCONF_OBJECT_PATH: Final = "/org/xfce/Xfconf"
XFCONF_INTERFACE: Final = "org.xfce.Xfconf"
XFCONF_GET_METHOD: Final = "GetProperty"
XFCONF_CHANGED_SIGNAL: Final = "PropertyChanged"
XFCONF_CHANNEL: Final = "xsettings"
XFCONF_THEME_PROPERTY: Final = "/Net/ThemeName"
# A GTK theme name with a "dark" part is dark: pardus-xfce-dark, Adwaita-dark, Arc-Dark-solid.
DARK_THEME_NAME_PATTERN: Final = re.compile(r"(?:^|[-_ .])dark(?:$|[-_ .])", re.IGNORECASE)
# Milliseconds to wait for the portal; a desktop without one must not slow the start down.
PORTAL_TIMEOUT_MS: Final = 1000
# Seconds to wait for the color-scheme monitor's thread to end.
APPEARANCE_STOP_TIMEOUT: Final = 2.0
LOG_LEVELS: Final = ("warning", "info", "debug")
ON_OFF: Final[Mapping[str, bool]] = {"on": True, "off": False}
DEFAULT_NOTIFICATIONS: Final = "on"
DEFAULT_LOG_LEVEL: Final = "info"

# ---------------------------------------------------------------- languages (i18n)

GETTEXT_DOMAIN: Final = "pardus-gp"
DEFAULT_LANGUAGE: Final = "en"
SUPPORTED_LANGUAGES: Final = ("en", "tr")
# Each language's name in that language, as language pickers show it (never translated).
LANGUAGE_NAMES: Final[Mapping[str, str]] = {"en": "English", "tr": "Türkçe"}
# Environment variables gettext reads, in priority order.
LANGUAGE_ENV_VARS: Final = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
# Locales that mean "no language set".
NEUTRAL_LOCALES: Final = ("C", "POSIX")
PACKAGE_LOCALE_DIR: Final = Path(__file__).resolve().parent / "locale"
SYSTEM_LOCALE_DIR: Final = Path("/usr/share/locale")


class Checker:
    """Checks values. Every method returns a ``bool`` and never raises."""

    @staticmethod
    def is_number(value: object) -> TypeIs[int | float]:
        """Return True if `value` is a finite ``int`` or ``float`` (``bool`` is not a number).

        Typed as ``TypeIs``, so after ``if Checker.is_number(x):`` type checkers know `x` is a
        number and callers need no second ``isinstance`` check.
        """
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        return math.isfinite(value)

    @staticmethod
    def is_positive_number(value: object) -> bool:
        """Return True if `value` is a finite number greater than zero."""
        return Checker.is_number(value) and value > 0

    @staticmethod
    def is_string_sequence(value: object) -> bool:
        """Return True if `value` is a list or tuple whose items are all strings."""
        return isinstance(value, list | tuple) and all(isinstance(item, str) for item in value)

    @staticmethod
    def is_host(value: object) -> bool:
        """Return True if `value` looks like a host name or IP address (no spaces, no leading -).

        Guards against values that the CLI would read as an option, e.g. ``"--gateway"``.
        """
        return isinstance(value, str) and bool(HOST_PATTERN.fullmatch(value))

    @staticmethod
    def is_domain(value: object) -> bool:
        """Return True if `value` is a DNS domain name, e.g. ``"corp.example.com"``."""
        return isinstance(value, str) and bool(DOMAIN_PATTERN.fullmatch(value))

    @staticmethod
    def is_ipv4(value: object) -> bool:
        """Return True if `value` is an IPv4 address in dotted form, e.g. ``"10.0.0.1"``."""
        if not isinstance(value, str):
            return False
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            return False
        return True

    @staticmethod
    def is_option_value(value: object) -> bool:
        """Return True if `value` can be passed as the value of a command-line option.

        It must be a non-blank string on one line, without NUL, that does not start with ``-``
        (the CLI would read it as an option), e.g. the ``--reason`` of ``disconnect``.
        """
        return (
            isinstance(value, str)
            and bool(value.strip())
            and not value.startswith("-")
            and not any(char in value for char in "\n\r\0")
        )

    @staticmethod
    def is_language(value: object) -> bool:
        """Return True if `value` is the code of a supported language, e.g. ``"tr"``."""
        return isinstance(value, str) and value in SUPPORTED_LANGUAGES


class Fixer:
    """Fixes values. Every method returns a corrected value or raises if it cannot."""

    @staticmethod
    def number(value: object) -> int | float:
        """Return `value` as a finite number.

        Numbers are returned unchanged; strings are converted (``"42"`` -> 42, ``" 2.5 "`` -> 2.5).

        Raises:
            TypeError: `value` is neither a number nor a string (``bool`` is rejected too).
            ValueError: the string is not a number, or the number is not finite.

        """
        if isinstance(value, str):
            text = value.strip()
            try:
                number: int | float = int(text)
            except ValueError:
                try:
                    number = float(text)
                except ValueError:
                    raise ValueError(_("Not a number: {value!r}").format(value=value)) from None
        elif isinstance(value, int | float) and not isinstance(value, bool):
            number = value
        else:
            raise TypeError(
                _("Expected a number or a string, got {type}").format(type=type(value).__name__)
            )
        if not Checker.is_number(number):
            raise ValueError(_("Not a finite number: {value!r}").format(value=value))
        return number

    @staticmethod
    def language_code(value: str) -> str | None:
        """Return the supported language code of a language or locale name, or None.

        Like `language`, but never raises and never translates: `pardus_gp.i18n` uses it to read
        the system locale before any language is loaded (a translated error there would ask for
        the language again, #57).
        """
        code = value.strip()
        for separator in (".", "@", "_", "-"):
            code = code.split(separator, 1)[0]
        # Language codes are ASCII, so ASCII lower-casing is safe (no Turkish dotted/dotless i).
        if code.isascii():
            code = code.lower()
        return code if Checker.is_language(code) else None

    @staticmethod
    def language(value: object) -> str:
        """Return the supported language code for a language or locale name.

        Accepts codes and locale names in any case: ``"TR"``, ``"tr_TR.UTF-8"``, ``"en_US@euro"``.

        Raises:
            TypeError: `value` is not a string.
            ValueError: the language is not supported.

        """
        if not isinstance(value, str):
            raise TypeError(_("Expected a string, got {type}").format(type=type(value).__name__))
        code = Fixer.language_code(value)
        if code is None:
            raise ValueError(
                _("Unsupported language: {value!r} (supported: {supported})").format(
                    value=value, supported=", ".join(SUPPORTED_LANGUAGES)
                )
            )
        return code
