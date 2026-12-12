"""Request ID, access log line and request metrics, in one middleware."""

import logging
import re
import time
import uuid
from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from .context import request_id_var
from .metrics import LATENCY, REQUESTS

logger = logging.getLogger("venue_ticketing.request")

# Only accept a caller's ID if it looks harmless; otherwise make our own.
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
REQUEST_ID_HEADER = "X-Request-ID"


class RequestObservabilityMiddleware:
    """Give each request an ID, log one line when it ends, and count it."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Keep the next step in the chain.

        Args:
            get_response: The next step in the middleware chain.
        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Handle one request.

        Args:
            request: The incoming Django request.

        Returns:
            The response, with the request ID header added.
        """
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
        elapsed = time.perf_counter() - started

        # The matched pattern, not the real path, so IDs and tokens never become labels.
        match = getattr(request, "resolver_match", None)
        route = (match.route if match and match.route else "unmatched") or "unmatched"
        REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        LATENCY.labels(request.method, route).observe(elapsed)
        # Logged inside the same request ID so the line can be joined with the rest.
        token = request_id_var.set(request_id)
        try:
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "route": route,
                    "status": response.status_code,
                    "duration_ms": round(elapsed * 1000, 1),
                },
            )
        finally:
            request_id_var.reset(token)
        response[REQUEST_ID_HEADER] = request_id
        return response
