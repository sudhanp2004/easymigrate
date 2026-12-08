"""Structured logs: one JSON object per line, so Render's log search can filter on any field."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

# Fields a log call can attach with `extra={...}`; anything else on the record is ignored.
_EXTRA_FIELDS = (
    "event",
    "request_id",
    "actor",
    "workspace",
    "method",
    "path",
    "status",
    "ms",
    "stage",
    "job",
    "detail",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for name in _EXTRA_FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                entry[name] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure(level: int = logging.INFO) -> None:
    """Send the `easymigrate` loggers to stdout as JSON. Safe to call more than once."""
    root = logging.getLogger("easymigrate")
    if any(getattr(h, "_easymigrate_json", False) for h in root.handlers):
        root.setLevel(level)
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._easymigrate_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False
