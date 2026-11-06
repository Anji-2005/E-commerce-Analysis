"""Redaction of credentials and sensitive connection details in logs and messages.

Applied to everything this package prints, logs or writes to evidence files,
including exception text from boto3 / the Snowflake connector, which can embed
account URLs, ARNs or request details.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

MASK = "***"

# Order matters: multi-line blocks first, then specific token shapes, then generic.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "-----PRIVATE KEY REDACTED-----",
    ),
    (re.compile(r"\b(AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}\b"), r"\1" + MASK),
    (
        re.compile(
            r"(?i)\b(aws_secret_access_key|secretaccesskey|aws_session_token|sessiontoken|"
            r"x-amz-security-token|x-amz-signature|signature)\s*[=:]\s*['\"]?[^\s'\",&]+"
        ),
        r"\1=" + MASK,
    ),
    (
        re.compile(
            r"(?i)\b(password|passphrase|private_key_file_pwd|token|secret|"
            r"authorization)\s*[=:]\s*['\"]?[^\s'\",&]+"
        ),
        r"\1=" + MASK,
    ),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    # user:password@host in URLs
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@"), r"\1\2:" + MASK + "@"),
    # Snowflake account hostnames and account identifiers in URLs
    (
        re.compile(r"(?i)\b[a-z0-9_-]+(\.[a-z0-9_-]+){0,3}\.snowflakecomputing\.com\b"),
        MASK + ".snowflakecomputing.com",
    ),
    (
        re.compile(r"(?i)\b[a-z0-9-]+\.privatelink\.snowflakecomputing\.com\b"),
        MASK + ".privatelink.snowflakecomputing.com",
    ),
    # 12-digit AWS account ids, only in ARN or "account" contexts (other 12-digit numbers,
    # e.g. fixed-point totals, are data). Keep the last 4 digits for recognisability.
    (
        re.compile(r"(arn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:)(\d{8})(\d{4})(?=:)"),
        r"\1" + MASK + r"\3",
    ),
    (
        re.compile(r"(?i)(\"?account(?:_?id)?\"?\s*[=:]\s*[\"']?)(\d{8})(\d{4})(?![0-9])"),
        r"\1" + MASK + r"\3",
    ),
    # long base64-ish blobs (session tokens, presigned query strings)
    (re.compile(r"[A-Za-z0-9+/]{120,}={0,2}"), MASK + "BLOB"),
]

_registered: set[str] = set()


def register_secret(value: str | None) -> None:
    """Redact this exact value everywhere (e.g. passphrases, external ids)."""
    if value and len(value) >= 4:
        _registered.add(value)


def register_secrets(values: Iterable[str | None]) -> None:
    for v in values:
        register_secret(v)


def redact(text: object) -> str:
    s = str(text)
    for value in sorted(_registered, key=len, reverse=True):
        s = s.replace(value, MASK)
    for pattern, repl in _PATTERNS:
        s = pattern.sub(repl, s)
    return s


class RedactingFilter(logging.Filter):
    """Logging filter that redacts the fully formatted message."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - never let logging crash the caller
            msg = str(record.msg)
        record.msg = redact(msg)
        record.args = ()
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def get_logger(name: str = "ecom_platform") -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter())
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    # Third-party loggers that can echo connection details.
    for noisy in ("snowflake.connector", "botocore", "boto3", "urllib3"):
        lg = logging.getLogger(noisy)
        lg.setLevel(logging.WARNING)
        if not any(isinstance(f, RedactingFilter) for f in lg.filters):
            lg.addFilter(RedactingFilter())
    return logger
