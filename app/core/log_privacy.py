"""Keep private upstream URLs and podcast-client credentials out of application logs."""

import logging
import re
import traceback
from types import TracebackType

from typing_extensions import override

_URL = re.compile(r"(?i)\bhttps?://[^\s<>]+")
_QUERY = re.compile(r"(?P<path>/[^\s?]*)\?[^\s]+")
_CREDENTIAL = re.compile(r"(?i)\b(bearer\s+|(?:api[_-]?key|token|password|secret)=)[^\s&,]+")


def redact(message: str) -> str:
    return _CREDENTIAL.sub(
        r"\1[private]", _QUERY.sub(r"\g<path>?[private]", _URL.sub("[private URL]", message))
    )


class SafeFormatter(logging.Formatter):
    @override
    def formatException(
        self,
        ei: tuple[type[BaseException], BaseException, TracebackType | None]
        | tuple[None, None, None],
    ) -> str:
        # SDK exceptions can include full bodies and headers. Keep stack locations and class only.
        frames = traceback.extract_tb(ei[2]) if ei[2] else traceback.StackSummary()
        name = ei[0].__name__ if ei[0] else "Unknown exception"
        return "\n".join(
            [*(f"{frame.filename}:{frame.lineno} in {frame.name}" for frame in frames), name]
        )

    @override
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
