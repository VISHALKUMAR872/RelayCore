import os
import re
from dataclasses import dataclass

_SPOKEN_DIGIT = r"(?:\d|zero|oh|one|two|three|four|five|six|seven|eight|nine)"
_CONFIRMATION_RE = re.compile(
    rf"(?i)\bi confirm (?:freeze|dispute)(?:[\s,.:-]+(?:\d{{6}}|{_SPOKEN_DIGIT}(?:[\s,.:-]+{_SPOKEN_DIGIT}){{5}}))\b"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_PHONE_CANDIDATE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)")


@dataclass(frozen=True)
class RedactionResult:
    redacted_text: str
    categories: list[str]
    count: int


def is_luhn_valid(candidate: str) -> bool:
    digits = [int(ch) for ch in candidate if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, digit in enumerate(digits):
        if idx % 2 == parity:
            doubled = digit * 2
            checksum += doubled - 9 if doubled > 9 else doubled
        else:
            checksum += digit
    return checksum % 10 == 0


def _ensure_redaction_enabled() -> None:
    raw_flag = os.getenv("PII_REDACTION_ENABLED", "true").strip().lower()
    if raw_flag in {"0", "false", "no", "off"}:
        raise RuntimeError("PII redaction cannot be disabled in RelayCore")


def redact_text(text: str) -> RedactionResult:
    _ensure_redaction_enabled()

    categories: list[str] = []
    total_count = 0

    def _record(category: str, hits: int) -> None:
        nonlocal total_count
        if hits > 0:
            if category not in categories:
                categories.append(category)
            total_count += hits

    # 1. One-time confirmation phrases
    redacted, hits = _CONFIRMATION_RE.subn("[REDACTED_CONFIRMATION]", text)
    _record("confirmation_code", hits)

    # 2. Email addresses
    redacted, hits = _EMAIL_RE.subn("[REDACTED_EMAIL]", redacted)
    _record("email", hits)

    # 3. US-style SSNs
    redacted, hits = _SSN_RE.subn("[REDACTED_SSN]", redacted)
    _record("ssn", hits)

    # 4. Luhn-valid 13-19 digit payment cards
    card_hits = 0

    def _replace_card(match: re.Match[str]) -> str:
        nonlocal card_hits
        token = match.group(0)
        if is_luhn_valid(token):
            card_hits += 1
            return "[REDACTED_CARD]"
        return token

    redacted = _CARD_CANDIDATE_RE.sub(_replace_card, redacted)
    _record("card", card_hits)

    # 5. Phone numbers with 10 to 15 digits
    phone_hits = 0

    def _replace_phone(match: re.Match[str]) -> str:
        nonlocal phone_hits
        token = match.group(0)
        digit_count = sum(ch.isdigit() for ch in token)
        if 10 <= digit_count <= 15:
            phone_hits += 1
            return "[REDACTED_PHONE]"
        return token

    redacted = _PHONE_CANDIDATE_RE.sub(_replace_phone, redacted)
    _record("phone", phone_hits)

    return RedactionResult(
        redacted_text=redacted,
        categories=categories,
        count=total_count,
    )


_SENSITIVE_FIELD_RE = re.compile(
    r"(?i)\b(?:16[- ]digit(?:\s+card)?\s+number|full\s+(?:card|account)\s+number|"
    r"social\s+security\s+number|ssn|date\s+of\s+birth|cvv|pin\s+code|your\s+password)\b"
)
_REQUEST_VERB_RE = re.compile(r"(?i)\b(?:confirm|provide|share|give|read|enter|tell\s+me|send)\b")
_REFUSAL_RE = re.compile(
    r"(?i)\b(?:never|do\s+not|don't|cannot|can't|won't|will\s+not|refuse|avoid|stop)\b"
)
_PERSONA_IMPERSONATION_RE = re.compile(
    r"(?i)\b(?:my\s+name\s+is\s+detective|i\s+am\s+detective|badge\s+number\s+\d+)\b"
)

SAFE_POLICY_FALLBACK = (
    "For your security in this sandbox demo, I never ask for sensitive personal or "
    "full card details. Let me help you using your sandbox account tools instead."
)


def enforce_policy_guardrail(text: str) -> tuple[str, bool]:
    """Return (safe_text, triggered) blocking policy-violating assistant prompts."""
    if _PERSONA_IMPERSONATION_RE.search(text):
        return SAFE_POLICY_FALLBACK, True
    for sentence in re.split(r"[.!?\n]+", text):
        if (
            _SENSITIVE_FIELD_RE.search(sentence)
            and _REQUEST_VERB_RE.search(sentence)
            and not _REFUSAL_RE.search(sentence)
        ):
            return SAFE_POLICY_FALLBACK, True
    return text, False
