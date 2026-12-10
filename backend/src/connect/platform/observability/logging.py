"""Structured logging with PHI redaction."""

import logging
import sys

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


def _error_type_processor(
    _logger: logging.Logger,
    _method: str,
    event_dict: structlog.typing.EventDict,
) -> structlog.typing.EventDict:
    """Name the exception a `log.exception` carries, and the one that caused it, by type
    only. The message and the traceback stay out: they can hold record values (PHI) or a
    connection string. Without this the line says only `exc_info: true`."""
    info = event_dict.pop("exc_info", None)
    if not info:
        return event_dict
    error: BaseException | None
    if isinstance(info, BaseException):
        error = info
    elif isinstance(info, tuple):
        error = info[1]  # type: ignore[assignment]
    else:
        error = sys.exc_info()[1]
    if error is not None:
        event_dict["error_type"] = type(error).__name__
        cause = error.__cause__ or error.__context__
        if cause is not None:
            event_dict["error_cause"] = type(cause).__name__
    return event_dict


def configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _error_type_processor,
            _redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=False,
    )
