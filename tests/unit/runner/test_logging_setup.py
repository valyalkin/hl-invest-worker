"""One JSON object per line on stdout; no secret ever reaches it."""

import json
import logging

import pytest
from pydantic import SecretStr

from runner.logging_setup import configure_logging


def test_each_event_is_one_json_line_with_its_fields(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    log = logging.getLogger("test")

    log.info("job_run_skipped", extra={"fields": {"job": "heartbeat", "reason": "already running"}})
    log.debug("not shown")

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert line["event"] == "job_run_skipped"
    assert line["level"] == "INFO"
    assert line["job"] == "heartbeat"
    assert line["reason"] == "already running"
    assert line["timestamp"].endswith("+00:00")


def test_a_secret_field_and_exception_messages_are_never_written(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    log = logging.getLogger("test")
    secret = SecretStr("hunter2-password")

    def fail() -> None:
        raise RuntimeError("connect to db.internal as admin:hunter2-password failed")

    try:
        fail()
    except RuntimeError:
        log.exception("job_failed", extra={"fields": {"password": secret, "attempt": 1.5}})

    out = capsys.readouterr().out
    assert "hunter2-password" not in out
    line = json.loads(out)
    assert line["error"] == "RuntimeError"
    assert line["password"] == "**********"
    assert line["attempt"] == 1.5
