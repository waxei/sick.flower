import logging

import structlog

from app.logging import configure_logging


def test_configure_logging_plain() -> None:
    configure_logging(level="DEBUG", json_logs=False)

    assert logging.getLogger().level == logging.DEBUG
    assert logging.getLogger("uvicorn").propagate is True
    structlog.get_logger("test").info("hello", answer=42)


def test_configure_logging_json() -> None:
    configure_logging(level="warning", json_logs=True)

    assert logging.getLogger().level == logging.WARNING
    structlog.get_logger("test").warning("json message", answer=42)
