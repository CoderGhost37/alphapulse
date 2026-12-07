import json
import logging
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from alphapulse.clock import IST

REDACTED = "[REDACTED]"

_SENSITIVE_WORDS = r"token|secret|passw(?:or)?d|api[_-]?key|totp|authorization|cookie|credential"
# The login cookie's name (`auth.COOKIE_NAME`), whose value is a live session token.
_SESSION_COOKIE = "alphapulse_session"
_SENSITIVE_KEY = rf"[\w.-]*(?:{_SENSITIVE_WORDS})[\w.-]*"
_NOT_REDACTED = r"(?!\[REDACTED\])"


@dataclass(frozen=True)
class RedactionRule:
    name: str
    pattern: re.Pattern[str]
    replacement: str


# Order matters. Whole-value rules run before the key=value rule, so a value such as
# "Bearer abc" is consumed in one piece instead of leaving "abc" behind.
REDACTION_RULES: tuple[RedactionRule, ...] = (
    RedactionRule(
        "authorization_header",
        re.compile(r"(?i)(\bauthorization[\"']?\s*[:=]\s*[\"']?)[^\"'\r\n]+"),
        rf"\g<1>{REDACTED}",
    ),
    RedactionRule(
        "bearer_token", re.compile(r"(?i)\b(bearer\s+)[\w.~+/-]+=*"), rf"\g<1>{REDACTED}"
    ),
    RedactionRule(
        "session_cookie",
        re.compile(
            rf"(?i)(\b{_SESSION_COOKIE}[\"']?\s*[:=]\s*[\"']?){_NOT_REDACTED}[^\s\"',;&}}\]]+"
        ),
        rf"\g<1>{REDACTED}",
    ),
    RedactionRule("jwt", re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"), REDACTED),
    RedactionRule("openai_key", re.compile(r"\bsk-[\w-]{20,}"), REDACTED),
    # A Telegram bot token sits in the URL of every request, after "bot", which httpx2 logs.
    RedactionRule("telegram_bot_token", re.compile(r"(?<!\d)\d{6,12}:[\w-]{30,}"), REDACTED),
    RedactionRule("otpauth_uri", re.compile(r"(?i)\botpauth://\S+"), REDACTED),
    # A PAN, which a CAS prints on every folio. The CAS reader drops it, so this is a backstop.
    RedactionRule("pan", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), REDACTED),
    RedactionRule(
        "secret_key_value",
        re.compile(
            rf"(?i)(\b{_SENSITIVE_KEY}[\"']?\s*[:=]\s*){_NOT_REDACTED}(\"[^\"]*\"|'[^']*'|[^\s,;&}}\]]+)"
        ),
        rf"\g<1>{REDACTED}",
    ),
    RedactionRule(
        "totp_code", re.compile(r"(?i)(\bt?otp\b\D{0,16})\d{6,8}\b"), rf"\g<1>{REDACTED}"
    ),
)

_SENSITIVE_KEY_NAME = re.compile(rf"(?i){_SENSITIVE_KEY}|{_SESSION_COOKIE}")
# color_message is uvicorn's ANSI copy of the message; printing it would duplicate every line.
_RECORD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "color_message"}


def redact(text: str) -> str:
    for rule in REDACTION_RULES:
        text = rule.pattern.sub(rule.replacement, text)
    return text


def _redact_value(key: str, value: object) -> object:
    if _SENSITIVE_KEY_NAME.fullmatch(key):
        return REDACTED
    match value:
        case None | bool() | int() | float():
            return value
        case str():
            return redact(value)
        case dict():
            return {str(k): _redact_value(str(k), v) for k, v in value.items()}
        case list() | tuple():
            return [_redact_value(key, v) for v in value]
        case _:
            return redact(str(value))


def redact_mapping(value: Mapping[str, object]) -> dict[str, object]:
    """Redacts a JSON object as the log filter redacts extras: a sensitive key's whole value, and
    known secret shapes in every string under the others."""
    return {str(k): _redact_value(str(k), v) for k, v in value.items()}


def _extras(record: logging.LogRecord) -> dict[str, object]:
    return {k: v for k, v in vars(record).items() if k not in _RECORD_ATTRS}


class RedactingFilter(logging.Filter):
    """Strips secrets from the message, args, extras and traceback of every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        for key, value in _extras(record).items():
            setattr(record, key, _redact_value(key, value))
        return True


class _Formatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        return datetime.fromtimestamp(record.created, IST).isoformat(timespec="milliseconds")

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        line = super().formatMessage(record)
        extras = " ".join(f"{k}={json.dumps(v, default=str)}" for k, v in _extras(record).items())
        return f"{line} {extras}" if extras else line


def setup_logging(level: str) -> None:
    """Route every logger through one redacting handler on stderr."""
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(_Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.captureWarnings(True)
