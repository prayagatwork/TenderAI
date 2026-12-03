from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

ChallengeKind = Literal["captcha", "rate_limited", "blocked", "stale_session", "empty_payload"]

logger = logging.getLogger("tenderai.portal")
PORTAL_CHALLENGE_SCAN_BYTES = 65_536


@dataclass(frozen=True)
class PortalChallenge:
    kind: ChallengeKind
    marker: str
    operator_action: str


class OfficialPortalChallengeError(RuntimeError):
    def __init__(self, challenge: PortalChallenge) -> None:
        self.challenge = challenge
        super().__init__(f"Official portal challenge detected: {challenge.kind}. {challenge.operator_action}")


CHALLENGE_MARKERS: dict[ChallengeKind, tuple[str, ...]] = {
    "captcha": (
        "captcha",
        "audio captcha",
        "enter the characters",
        "security code",
        "verification code",
    ),
    "rate_limited": (
        "too many requests",
        "rate limit",
        "temporarily unavailable",
        "try again later",
    ),
    "blocked": (
        "access denied",
        "request blocked",
        "forbidden",
        "bot detection",
        "cloudflare",
        "akamai",
        "datadome",
        "aws waf",
    ),
    "stale_session": (
        "your session has timed out",
        "stale session",
        "session expired",
    ),
    "empty_payload": (),
}

OPERATOR_ACTIONS: dict[ChallengeKind, str] = {
    "captcha": "Stop automation and use manual official-portal handoff. CAPTCHA solving and bypass are not supported.",
    "rate_limited": "Back off and retry later under configured ingestion schedule; do not increase request pressure.",
    "blocked": "Stop automation and review source access policy, IP allowlisting, or official API alternatives.",
    "stale_session": "Refresh via normal portal navigation or use portal search handoff by tender reference.",
    "empty_payload": "Treat source payload as unavailable and retry later with bounded scheduler controls.",
}


def classify_portal_challenge(payload: str | bytes) -> PortalChallenge | None:
    if isinstance(payload, bytes):
        text = payload[:PORTAL_CHALLENGE_SCAN_BYTES].decode("utf-8", errors="replace")
    else:
        text = payload[:PORTAL_CHALLENGE_SCAN_BYTES]
    lowered = text.lower()
    if not lowered.strip():
        return PortalChallenge("empty_payload", "empty response body", OPERATOR_ACTIONS["empty_payload"])

    for kind, markers in CHALLENGE_MARKERS.items():
        for marker in markers:
            if marker in lowered:
                return PortalChallenge(kind, marker, OPERATOR_ACTIONS[kind])
    return None


def assert_no_portal_challenge(payload: str | bytes, context: str) -> None:
    challenge = classify_portal_challenge(payload)
    if challenge is None:
        logger.info("[INFO] Portal payload accepted for %s", context)
        return

    if challenge.kind == "captcha":
        logger.warning("[WARN - CAPTCHA DETECTED] %s marker=%s", context, challenge.marker)
    elif challenge.kind == "blocked":
        logger.critical("[CRITICAL - IP BANNED] %s marker=%s", context, challenge.marker)
    else:
        logger.warning("[WARN - PORTAL CHALLENGE] %s kind=%s marker=%s", context, challenge.kind, challenge.marker)
    raise OfficialPortalChallengeError(challenge)
