"""Metrics, in the format Prometheus reads.

Labels use the URL *pattern* (``/orders/<uuid>``), never the real path, and never carry a
person's details, so nothing personal ends up in metrics.
"""

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

registry = CollectorRegistry()

REQUESTS = Counter(
    "vts_http_requests_total",
    "HTTP requests handled.",
    ["method", "route", "status"],
    registry=registry,
)
LATENCY = Histogram(
    "vts_http_request_seconds",
    "Time taken to handle a request.",
    ["method", "route"],
    registry=registry,
)
EVENTS_PUBLISHED = Counter(
    "vts_outbox_events_published_total", "Outbox events delivered.", ["type"], registry=registry
)
EVENTS_FAILED = Counter(
    "vts_outbox_events_failed_total",
    "Outbox event deliveries that failed.",
    ["type"],
    registry=registry,
)
OUTBOX_PENDING = Gauge(
    "vts_outbox_events_pending", "Outbox events waiting to be delivered.", registry=registry
)
