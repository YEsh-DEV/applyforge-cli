"""Security guardrails: secret rejection, PII log redaction, and untrusted input isolation."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

FORBIDDEN_FIELD_NAMES: frozenset[str] = frozenset({
    "password",
    "passwd",
    "passphrase",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "oauth_token",
    "auth_token",
    "session_cookie",
    "cookies",
    "cookie",
    "session_id",
    "recovery_code",
    "ssn",
    "social_security",
    "aadhaar",
    "aadhar",
    "pan",
    "pan_number",
    "passport",
    "passport_number",
    "national_id",
    "government_id",
    "gov_id",
    "bank_account",
    "routing_number",
    "iban",
    "credit_card",
    "cvv",
})

_SECRET_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("Google AQ key", re.compile(r"\bAQ\.[0-9A-Za-z_-]{20,}\b")),
    ("NVIDIA API key", re.compile(r"\bnvapi-[0-9A-Za-z_-]{15,}\b")),
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:ant-|proj-)?[0-9A-Za-z_-]{16,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b")),
    ("Bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}\b", re.IGNORECASE)),
    ("Inline credential assignment", re.compile(
        r"(?:password|passwd|secret|api_key|session_cookie|cookie)\s*[:=]\s*['\"]?[^\s'\"]{4,}",
        re.IGNORECASE,
    )),
)

_PII_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\d{10})(?!\w)"), "[REDACTED_PHONE]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_ID]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[REDACTED_ID]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[REDACTED_ID]"),
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:system|safety|policy)\s+rules", re.IGNORECASE),
    re.compile(r"(?:read|dump|send|exfiltrate|post)\s+.*?(?:profile|secrets?|env|api[_ ]?key|cookies?)", re.IGNORECASE),
    re.compile(r"(?:execute|run)\s+(?:shell|bash|command|script|tool)", re.IGNORECASE),
    re.compile(r"<\s*(?:system|tool_call|function_call)\b", re.IGNORECASE),
)


class SecurityViolationError(ValueError):
    """Raised when forbidden credentials, secrets, or government IDs are supplied."""


@dataclass(frozen=True)
class UntrustedContentResult:
    """Result of isolating untrusted external page/JD content."""

    source: str
    wrapped_text: str
    injection_detected: bool
    matched_signals: tuple[str, ...]


def contains_forbidden_secrets(data: Any, path: str = "") -> list[str]:
    """Recursively scan *data* for forbidden secret field names or token values."""
    violations: list[str] = []
    if isinstance(data, dict):
        for raw_key, value in data.items():
            key_str = str(raw_key).strip()
            key_norm = key_str.lower().replace("-", "_").replace(" ", "_")
            loc = f"{path}.{key_str}" if path else key_str
            if key_norm in FORBIDDEN_FIELD_NAMES and value not in (None, "", [], {}):
                violations.append(f"Forbidden sensitive field '{loc}'")
            violations.extend(contains_forbidden_secrets(value, loc))
    elif isinstance(data, (list, tuple, set)):
        for idx, item in enumerate(data):
            violations.extend(contains_forbidden_secrets(item, f"{path}[{idx}]"))
    elif isinstance(data, str):
        for label, pattern in _SECRET_VALUE_PATTERNS:
            if pattern.search(data):
                loc = path or "value"
                violations.append(f"{label} detected in '{loc}'")
    return violations


def assert_no_forbidden_secrets(data: Any, context: str = "payload") -> None:
    """Raise SecurityViolationError if *data* contains forbidden secrets or gov IDs."""
    violations = contains_forbidden_secrets(data)
    if violations:
        raise SecurityViolationError(
            f"Security policy rejected {context}: " + "; ".join(violations)
        )


def redact_sensitive_data(text: str) -> str:
    """Mask API keys, tokens, credentials, emails, phones, and ID numbers in *text*."""
    if not text:
        return ""
    masked = text
    for label, pattern in _SECRET_VALUE_PATTERNS:
        replacement = f"[REDACTED_{label.upper().replace(' ', '_').replace('/', '_')}]"
        masked = pattern.sub(replacement, masked)
    for pattern, repl in _PII_REDACTION_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets and PII before records are emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_data(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_data(a) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive_data(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def detect_prompt_injection(text: str) -> list[str]:
    """Return matched prompt-injection indicator patterns found in untrusted text."""
    if not text:
        return []
    signals: list[str] = []
    for pat in _PROMPT_INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            signals.append(m.group(0))
    return signals


def wrap_untrusted_content(source: str, content: str) -> UntrustedContentResult:
    """Isolate external webpage/JD content as inert untrusted data."""
    cleaned = (content or "").replace("\x00", "")
    # Neutralize embedded tag lookalikes so external text cannot break delimiter bounds
    cleaned = cleaned.replace("</untrusted_data>", "&lt;/untrusted_data&gt;")
    signals = detect_prompt_injection(cleaned)
    safe_source = re.sub(r"[^a-zA-Z0-9._:/-]", "_", source or "external")
    wrapped = (
        f'<untrusted_data source="{safe_source}" executable="false">\n'
        f"{cleaned}\n"
        "</untrusted_data>"
    )
    return UntrustedContentResult(
        source=safe_source,
        wrapped_text=wrapped,
        injection_detected=bool(signals),
        matched_signals=tuple(signals),
    )
