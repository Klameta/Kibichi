from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from threading import Lock
import time
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .metrics import (
    configure_metrics,
    observe_http_request,
    observe_websocket_connection,
)

_PROVIDER_LOCK = Lock()
_CONFIGURED_SERVICES: set[str] = set()


class PrivacyFormatter(logging.Formatter):
    def __init__(self, service_name: str) -> None:
        super().__init__()
        self._service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        # Log message text, arguments, exceptions, and arbitrary extras are intentionally
        # omitted: free-form values may contain caller, device, or location data.
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(
                    record.created,
                    tz=timezone.utc,
                ).isoformat(),
                "severity": record.levelname,
                "service": self._service_name,
                "event": "application_log",
            },
            separators=(",", ":"),
        )


def _configure_logging(service_name: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PrivacyFormatter(service_name))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        service_logger = logging.getLogger(logger_name)
        service_logger.handlers.clear()
        service_logger.addHandler(handler)
        service_logger.propagate = False
    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
    root.setLevel(getattr(logging, log_level, logging.INFO))


def configure_observability(
    service_name: str,
    *,
    include_costs: bool = False,
) -> None:
    with _PROVIDER_LOCK:
        if service_name in _CONFIGURED_SERVICES:
            return
        _CONFIGURED_SERVICES.add(service_name)
        _configure_logging(service_name)
        configure_metrics(include_costs=include_costs)
        endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        if not endpoint:
            return
        if not endpoint.endswith("/v1/traces"):
            endpoint = endpoint.rstrip("/") + "/v1/traces"
        provider = TracerProvider(
            resource=Resource.create({"service.name": service_name})
        )
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
        trace.set_tracer_provider(provider)


@contextmanager
def safe_span(
    name: str,
    *,
    attributes: dict[str, str | int | float | bool] | None = None,
) -> Iterator[Span]:
    span = trace.get_tracer("kibichi").start_span(name)
    with trace.use_span(
        span,
        end_on_exit=True,
        record_exception=False,
        set_status_on_exception=False,
    ):
        if attributes:
            for key, value in attributes.items():
                span.set_attribute(key, value)
        try:
            yield span
        except Exception:
            span.set_status(Status(StatusCode.ERROR))
            raise


class MetricsTracingMiddleware:
    def __init__(self, app: Any, *, service_name: str) -> None:
        self.app = app
        self.service_name = service_name

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if scope["type"] == "http" and path == "/metrics":
            await self.app(scope, receive, send)
            return
        method = "WS" if scope["type"] == "websocket" else scope.get("method", "OTHER")
        started = time.monotonic()
        response_status = 500
        span_name = "websocket.server" if method == "WS" else "http.server"
        with safe_span(span_name) as span:
            try:
                async def wrapped_send(message: dict[str, Any]) -> None:
                    nonlocal response_status
                    if message["type"] == "http.response.start":
                        response_status = int(message.get("status", 500))
                    elif message["type"] == "websocket.accept":
                        response_status = 101
                    elif message["type"] == "websocket.close":
                        close_code = int(message.get("code", 1000))
                        response_status = 500 if close_code >= 1011 else 101
                    route_object = scope.get("route")
                    route = getattr(route_object, "path", "unmatched")
                    if route.startswith("/") and "?" not in route:
                        span.set_attribute("http.route", route)
                    span.set_attribute("http.request.method", method)
                    await send(message)

                await self.app(scope, receive, wrapped_send)
            except Exception:
                response_status = 500
                raise
            finally:
                route_object = scope.get("route")
                route = getattr(route_object, "path", "unmatched")
                duration = time.monotonic() - started
                span.set_attribute("http.response.status_code", response_status)
                if scope["type"] == "websocket":
                    observe_websocket_connection(
                        self.service_name,
                        route,
                        duration,
                    )
                else:
                    observe_http_request(
                        self.service_name,
                        route,
                        method,
                        response_status,
                        duration,
                    )


def metrics_response() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
