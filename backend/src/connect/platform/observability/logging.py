"""Structured logging with PHI redaction."""

import logging

import structlog

from connect.platform.config.settings import Settings
from connect.platform.observability.redaction import redact


def _redact_processor(
    _logger: logging.Logger,
    _method: str,
    event_dict: structlog.typing.EventDict,
) -> structlog.typing.EventDict:
    redacted = redact(dict(event_dict))
    if isinstance(redacted, dict):
        return redacted
    return event_dict


def configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=False,
    )
