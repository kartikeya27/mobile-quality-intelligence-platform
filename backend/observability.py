"""Bounded, credential-safe HTTP metrics for MQI."""

from time import perf_counter

from fastapi import FastAPI
from fastapi.responses import Response
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    CONTENT_TYPE_LATEST,
    generate_latest,
)
from starlette.types import ASGIApp, Receive, Scope, Send


METHODS = {
    "GET", "POST", "PUT", "PATCH",
    "DELETE", "HEAD", "OPTIONS",
}

EXCLUDED = {"/metrics", "/api/health"}


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()

        self.requests = Counter(
            "mqi_http_requests_total",
            "Completed HTTP requests",
            ["method", "route", "status"],
            registry=self.registry,
        )

        self.duration = Histogram(
            "mqi_http_request_duration_seconds",
            "HTTP request duration in seconds",
            ["method", "route"],
            buckets=(
                0.005, 0.01, 0.025, 0.05,
                0.075, 0.1, 0.25, 0.5,
                1, 2.5, 5, 10,
            ),
            registry=self.registry,
        )

        self.oidc_callbacks = Counter(
            "mqi_oidc_callback_total", "OIDC callbacks by observed redirect outcome",
            ["outcome"], registry=self.registry,
        )
        for outcome in ("success", "failure", "other"):
            self.oidc_callbacks.labels(outcome=outcome)

        self.in_progress = Gauge(
            "mqi_http_requests_in_progress",
            "HTTP requests currently executing",
            registry=self.registry,
        )


class MetricsMiddleware:
    def __init__(self, app: ASGIApp, metrics: Metrics):
        self.app = app
        self.metrics = metrics

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ):
        if (
            scope["type"] != "http"
            or scope.get("path") in EXCLUDED
        ):
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        status = None
        location = None

        method = scope.get("method", "OTHER")

        if method not in METHODS:
            method = "OTHER"

        self.metrics.in_progress.inc()

        async def observed_send(message):
            nonlocal status, location

            if message["type"] == "http.response.start":
                status = message["status"]
                if scope.get("path") == "/api/auth/oidc/callback":
                    location = next((v for k, v in message.get("headers", []) if k.lower() == b"location"), None)

            await send(message)

        try:
            await self.app(
                scope, receive, observed_send
            )

        except Exception:
            if status is None:
                status = 500
            raise

        finally:
            self.metrics.in_progress.dec()

            if status is not None:
                route = getattr(
                    scope.get("route"), "path", None
                ) or "unmatched"

                if route == "/api/auth/oidc/callback":
                    outcome = "other"
                    if status == 303 and location == b"/":
                        outcome = "success"
                    elif status == 303 and location == b"/?sso=failed":
                        outcome = "failure"
                    self.metrics.oidc_callbacks.labels(outcome=outcome).inc()

                self.metrics.requests.labels(
                    method=method,
                    route=route,
                    status=str(status),
                ).inc()

                self.metrics.duration.labels(
                    method=method,
                    route=route,
                ).observe(
                    perf_counter() - started
                )


def install_metrics(app: FastAPI, *, security_engine=None):
    if hasattr(app.state, "mqi_metrics"):
        raise RuntimeError(
            "Metrics already configured"
        )

    if any(
        getattr(route, "path", None) == "/metrics"
        for route in app.routes
    ):
        raise RuntimeError(
            "Metrics endpoint already exists"
        )

    metrics = Metrics()

    if security_engine is not None:
        from .security_metrics import SecurityCollector
        metrics.registry.register(SecurityCollector(security_engine))

    app.state.mqi_metrics = metrics

    app.add_middleware(
        MetricsMiddleware,
        metrics=metrics,
    )

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint():
        return Response(
            content=generate_latest(metrics.registry),
            headers={
                "Content-Type": CONTENT_TYPE_LATEST,
                "Cache-Control": "no-store",
            },
        )
