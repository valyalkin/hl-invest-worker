"""Keeping the EODHD key out of every log line and recorded file (003 research R-222).

EODHD takes its key as the `api_token` query parameter, so any URL is a potential leak: httpx logs
request URLs, an exception can carry one, and a recorded fixture could be named after one. Three
defences: URLs and query mappings are redacted before they are logged or stored, a logging filter
rewrites any record that still contains the key or an `api_token=` value, and httpx's own request
log is silenced.
"""

import logging
import re
from collections.abc import Iterable, Mapping

import httpx

TOKEN_PARAMETER = "api_token"  # noqa: S105 - the parameter name, not a secret
REDACTED = "***"
# api_token=<value> in any text: a URL, a message, an exception string.
TOKEN_IN_TEXT = re.compile(rf"({TOKEN_PARAMETER}=)[^&\s\"']+")


def redact_url(url: httpx.URL | str) -> str:
    """The URL without its `api_token` parameter (other parameters kept, in order)."""
    return str(httpx.URL(str(url)).copy_remove_param(TOKEN_PARAMETER))


def redact_params(params: Mapping[str, str]) -> dict[str, str]:
    """The query mapping without `api_token`."""
    return {key: value for key, value in params.items() if key != TOKEN_PARAMETER}


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """[text] with every known secret and every `api_token=` value replaced."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return TOKEN_IN_TEXT.sub(rf"\g<1>{REDACTED}", text)


class SecretRedactionFilter(logging.Filter):
    """Rewrites a record's message and string fields so no secret leaves the process. Attached to
    the root handler, it sees every record, including those of third-party loggers."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(secret for secret in secrets if secret)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact_text(message, self._secrets)
        if redacted != message:
            record.msg, record.args = redacted, None
        fields: object = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            record.fields = {
                key: redact_text(value, self._secrets) if isinstance(value, str) else value
                for key, value in fields.items()
            }
        return True


# Loggers that write request URLs themselves. A filter on the logger runs before any handler, so
# the key is gone even for handlers [configure_logging] did not install (pytest's, a debugger's).
URL_LOGGERS = ("httpx", "httpcore")


def protect_url_loggers(secrets: Iterable[str]) -> None:
    """Attach one [SecretRedactionFilter] for [secrets] to each URL-logging library logger,
    replacing any this function attached before."""
    for name in URL_LOGGERS:
        logger = logging.getLogger(name)
        for existing in [f for f in logger.filters if isinstance(f, SecretRedactionFilter)]:
            logger.removeFilter(existing)
        logger.addFilter(SecretRedactionFilter(secrets))
