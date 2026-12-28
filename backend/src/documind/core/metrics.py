"""Prometheus metrics shared across the application."""

from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter(
    "documind_http_requests_total", "HTTP requests handled", ["method", "route", "status"]
)
HTTP_DURATION = Histogram(
    "documind_http_request_duration_seconds",
    "Time until the response finished",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
