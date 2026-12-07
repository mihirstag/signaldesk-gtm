"""Console logging with basic credential and email redaction."""

from __future__ import annotations

import logging
import re
import sys

_SECRET_ASSIGNMENT = re.compile(
    r"""(?ix)
    \b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|password|secret)\b
    (\s*[:=]\s*)
    (?:"[^"]*"|'[^']*'|[^\s,;]+)
    """
)
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_EMAIL_ADDRESS = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")


def _redact(text: str) -> str:
    text = _SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", text)
    text = _BEARER_TOKEN.sub("Bearer [REDACTED]", text)
    return _EMAIL_ADDRESS.sub("[REDACTED_EMAIL]", text)


class SensitiveDataFilter(logging.Filter):
    """Redact common credentials and email addresses from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _redact(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_text = _redact(
                logging.Formatter().formatException(record.exc_info)
            )
            record.exc_info = None
        return True


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure an idempotent stderr logger for SignalDesk without file output."""
    normalized_level = level.strip().upper()
    numeric_level = logging.getLevelNamesMapping().get(normalized_level)
    if numeric_level is None:
        raise ValueError(f"Unsupported logging level: {normalized_level}")

    logger = logging.getLogger("signaldesk")
    logger.setLevel(numeric_level)
    logger.propagate = False

    handler = next(
        (
            existing
            for existing in logger.handlers
            if getattr(existing, "_signaldesk_handler", False)
        ),
        None,
    )
    if handler is None:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        handler.addFilter(SensitiveDataFilter())
        setattr(handler, "_signaldesk_handler", True)
        logger.addHandler(handler)

    handler.setLevel(numeric_level)
    return logger
