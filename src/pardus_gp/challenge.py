# SPDX-License-Identifier: GPL-3.0-or-later
"""Prompts that ``globalprotect`` asks while a command runs, and MFA challenges.

A *prompt* is any question the CLI prints and then waits on (``Password:``, ``OTP:``,
``Do you want to continue(y/n)?``). Fixed credential prompts are answered by an
`~pardus_gp.auth.Authentication`; everything else becomes a `Challenge` for the person, answered
through an ``on_challenge`` callback (todo.md §9).
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from pardus_gp.i18n import _
from pardus_gp.utils import (
    CERTIFICATE_PROMPT_RULES,
    CONNECT_PROMPT_RULES,
    DISCONNECT_PROMPT_RULES,
    PROMPT_SHAPE_PATTERN,
    REMOVE_USER_PROMPT_RULES,
    SMS_CHALLENGE_PATTERN,
)


class PromptKind(Enum):
    """What a prompt asks for."""

    USERNAME = "username"
    PASSWORD = "password"  # noqa: S105 - a prompt kind, not a password
    PASSPHRASE = "passphrase"  # noqa: S105 - a prompt kind, not a passphrase
    CHALLENGE = "challenge"
    CONFIRM = "confirm"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Prompt:
    """A question the CLI is waiting on.

    Attributes:
        kind: what it asks for.
        text: the prompt line itself, e.g. ``"Password:"``.
        message: the text printed before it since the last answer, e.g.
            ``"Enter the code sent to +90***12"``.

    """

    kind: PromptKind
    text: str
    message: str = ""


class ChallengeKind(Enum):
    """What kind of question the person has to answer."""

    OTP = "otp"
    SMS = "sms"
    CONFIRM = "confirm"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Challenge:
    """A question for the person during a command (an MFA code, a yes/no question, ...).

    Text in `prompt` and `message` comes from GlobalProtect or the portal and is shown as is.
    """

    kind: ChallengeKind
    prompt: str
    message: str = ""

    @classmethod
    def from_prompt(cls, prompt: Prompt) -> "Challenge":
        """Return the challenge to show the person for `prompt`."""
        if prompt.kind is PromptKind.CONFIRM:
            kind = ChallengeKind.CONFIRM
        elif prompt.kind is PromptKind.CHALLENGE:
            text = f"{prompt.message}\n{prompt.text}"
            kind = ChallengeKind.SMS if SMS_CHALLENGE_PATTERN.search(text) else ChallengeKind.OTP
        else:
            kind = ChallengeKind.UNKNOWN
        return cls(kind=kind, prompt=prompt.text, message=prompt.message)


# Answers a challenge; None means the person cancelled.
ChallengeHandler = Callable[[Challenge], str | None]
# Answers a prompt; used by the interactive runner.
Responder = Callable[[Prompt], str]


class PromptPatterns:
    """Recognizes prompts and their kind, by rules tried in order (first match wins).

    Rules are configurable because prompt texts differ between portals and client versions.
    """

    def __init__(self, rules: Iterable[tuple[str | PromptKind, str]]) -> None:
        """Build from ``(kind, regex)`` pairs; regexes are matched case-insensitively.

        Raises:
            ValueError: a kind name is unknown or a regex is invalid.

        """
        compiled: list[tuple[PromptKind, re.Pattern[str]]] = []
        for kind, pattern in rules:
            if not isinstance(kind, PromptKind):
                try:
                    kind = PromptKind[kind]
                except KeyError:
                    raise ValueError(_("Unknown prompt kind: {kind!r}").format(kind=kind)) from None
            try:
                compiled.append((kind, re.compile(pattern, re.IGNORECASE)))
            except re.error as error:
                raise ValueError(
                    _("Invalid prompt pattern {pattern!r}: {error}").format(
                        pattern=pattern, error=error
                    )
                ) from error
        self.rules: tuple[tuple[PromptKind, re.Pattern[str]], ...] = tuple(compiled)

    def classify(self, line: str) -> PromptKind:
        """Return the kind of the prompt `line`; `PromptKind.UNKNOWN` if no rule matches."""
        for kind, pattern in self.rules:
            if pattern.search(line):
                return kind
        return PromptKind.UNKNOWN

    def detect(self, pending: str) -> Prompt | None:
        """Return the prompt at the end of `pending` output, or None if it does not end in one.

        `pending` is the output since the last answer. The prompt is its last non-blank line and
        must look like a question (end in ``:`` or ``?``).
        """
        text = pending.replace("\r\n", "\n").replace("\r", "\n").rstrip()
        if not text:
            return None
        before, _, line = text.rpartition("\n")
        line = line.strip()
        if not PROMPT_SHAPE_PATTERN.search(line):
            return None
        return Prompt(kind=self.classify(line), text=line, message=before.strip())


CONNECT_PROMPTS = PromptPatterns(CONNECT_PROMPT_RULES)
CERTIFICATE_PROMPTS = PromptPatterns(CERTIFICATE_PROMPT_RULES)
DISCONNECT_PROMPTS = PromptPatterns(DISCONNECT_PROMPT_RULES)
REMOVE_USER_PROMPTS = PromptPatterns(REMOVE_USER_PROMPT_RULES)
