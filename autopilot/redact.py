"""Keep secrets out of logs, error messages and the run history."""
from __future__ import annotations

import re

from .config import SECRET_VALUES

_TELEGRAM_TOKEN = re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{20,}")
_URL_CREDENTIALS = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")


def redact(text: str) -> str:
    for value in sorted(SECRET_VALUES, key=len, reverse=True):
        text = text.replace(value, "***")
    text = _TELEGRAM_TOKEN.sub("bot***", text)
    text = _URL_CREDENTIALS.sub(r"\1***@", text)
    return text
