"""The request ID of the work currently being done."""

import logging
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    """Add the current request ID to every log record, so one request's logs can be joined."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Attach the ID; never drops a record.

        Args:
            record: The log record to add the request ID to.

        Returns:
            Always True.
        """
        record.request_id = request_id_var.get()
        return True
