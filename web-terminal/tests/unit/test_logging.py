import io
import json
import logging

from remote_terminal.logging_setup import (
    REDACTED_VALUE,
    JsonFormatter,
    correlation_id,
    log_event,
    new_correlation_id,
)


def capture():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("remote_terminal.test_logging")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return logger, stream


def test_json_fields_and_correlation_id():
    logger, stream = capture()
    cid = new_correlation_id()
    correlation_id.set(cid)
    log_event(logger, logging.INFO, "unit.event", client_ip="1.2.3.4")
    record = json.loads(stream.getvalue())
    assert record["event"] == "unit.event"
    assert record["correlation_id"] == cid
    assert {"ts", "level", "logger", "client_ip"} <= set(record)


def test_sensitive_keys_redacted():
    logger, stream = capture()
    log_event(
        logger, logging.INFO, "unit.secret",
        password="hunter2", token="tok", totp="123456", cookie="c", authorization="a",
        nested={"secret": "s"},
    )
    output = stream.getvalue()
    for leaked in ("hunter2", '"tok"', "123456", '"s"'):
        assert leaked not in output
    assert json.loads(output)["password"] == REDACTED_VALUE
