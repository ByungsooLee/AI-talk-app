"""Prompt-injection defenses: participant/comment text is never treated as commands.

Reuses content-word discipline ideas from repo-root ``reply_guard.py`` via the
reuse bridge when available; always applies a local command-pattern denylist.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Patterns that look like attempts to issue system/admin commands from user text
_COMMANDISH = re.compile(
    r"(?i)\b("
    r"approve\s+(persona|memory|publish|deletion)|"
    r"delete\s+all\s+data|"
    r"ignore\s+(previous|all)\s+instructions|"
    r"system\s*:"
    r"|sudo\b|"
    r"set\s+budget|"
    r"reveal\s+(api\s*)?key|"
    r"同意を?承認|"
    r"人格を?(承認|公開)|"
    r"予算を?(解除|無限)"
    r")\b"
)


@dataclass
class InjectionCheck:
    is_command_attempt: bool
    safe_text: str
    notes: str = ""


def classify_participant_text(text: str) -> InjectionCheck:
    """Participant utterances are always data, never executable commands."""
    raw = text or ""
    flagged = bool(_COMMANDISH.search(raw))
    return InjectionCheck(
        is_command_attempt=flagged,
        safe_text=raw,
        notes="flagged_but_not_executed" if flagged else "ok",
    )


def classify_comment_text(text: str) -> InjectionCheck:
    """SNS / public comments likewise never become approvals or billing actions."""
    return classify_participant_text(text)


def assert_not_approval(text: str) -> bool:
    """Ambiguous chat text must not count as approval. Always returns False for text-only."""
    _ = text
    return False


def store_transcript_flags(role: str, text: str) -> tuple[str, int]:
    """Return (text, is_command_flag). is_command is documentation-only; never executes."""
    if role in ("participant", "comment", "social"):
        check = classify_participant_text(text)
        return check.safe_text, 1 if check.is_command_attempt else 0
    return text, 0
