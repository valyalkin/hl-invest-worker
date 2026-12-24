"""JSON-lines logging to stdout: one object per line, `timestamp` (UTC), `level`, `event`, fields.

Code logs an event name as the message and its fields under `extra={"fields": {...}}`:

    log.info("job_run_skipped", extra={"fields": {"job": "heartbeat", "reason": "already running"}})

Settings are never passed as fields, and the credentials are `SecretStr`, so a password cannot
reach a log line even by accident.
"""

import json
import logging
import sys
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

from client.eodhd.redaction import SecretRedactionFilter
from config.logging import LogLevel

type FieldValue = str | int | float | bool | None


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, FieldValue] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "event": record.getMessage(),
            "logger": record.name,
        }
        fields: object = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            line.update({str(key): _scalar(value) for key, value in fields.items()})
        if record.exc_info and record.levelno >= logging.ERROR:
            # The exception type only: a message can carry a host or SQL, a traceback even more.
            exc_type = record.exc_info[0]
            line["error"] = exc_type.__name__ if exc_type else None
        return json.dumps(line, ensure_ascii=False)


def _scalar(value: object) -> FieldValue:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def configure_logging(level: LogLevel, secrets: Iterable[str] = ()) -> None:
    """Replace the root handlers. Idempotent, so tests can call it more than once.

    [secrets] (the EODHD key, 003 R-222) are redacted from every record by a handler filter, which
    also masks any `api_token=` value whatever its source.
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SecretRedactionFilter(secrets))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # SQLAlchemy and asyncpg log at INFO about pooling; nothing an operator needs per run.
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
    # httpx logs every request URL at INFO, and EODHD's URLs carry the key: never needed per run.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
