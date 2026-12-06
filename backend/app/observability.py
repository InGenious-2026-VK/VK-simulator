"""Server-side monitoring: Prometheus metrics and a structured access log.

- `GET /metrics` (outside /api, so the public nginx proxy never serves it)
  exposes Prometheus metrics: HTTP requests and latency per route, logins,
  simulation runs, and platform totals read from the database.
- Every API request writes one JSON line to stdout (logger
  `foodchainiq.access`): time, method, route, status, duration, client IP and
  the signed-in user. Promtail / Grafana Alloy ships these to Loki, where the
  Grafana "User access" dashboard reads them.
- Sign-ins (successful and failed) are logged as `event: "login"` lines.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "fciq_http_requests_total", "API requests", ["method", "route", "status"], registry=REGISTRY)
HTTP_LATENCY = Histogram(
    "fciq_http_request_duration_seconds", "API request duration", ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30), registry=REGISTRY)
HTTP_IN_FLIGHT = Gauge("fciq_http_requests_in_flight", "API requests being served", registry=REGISTRY)
LOGINS = Counter("fciq_logins_total", "Sign-in attempts", ["result"], registry=REGISTRY)
SIMULATIONS = Counter("fciq_simulation_runs_total", "Simulation runs", ["network"], registry=REGISTRY)
SIM_SECONDS = Histogram("fciq_simulation_duration_seconds", "Time to run one simulation",
                        buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60), registry=REGISTRY)
REPORTS = Counter("fciq_reports_total", "PDF reports generated", registry=REGISTRY)

access_log = logging.getLogger("foodchainiq.access")
app_log = logging.getLogger("foodchainiq")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
        }
        if isinstance(record.msg, dict):
            out.update(record.msg)
        else:
            out["msg"] = record.getMessage()
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging() -> None:
    """JSON lines on stdout for the app's own loggers (uvicorn keeps its format)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    for name in ("foodchainiq", "foodchainiq.access"):
        lg = logging.getLogger(name)
        lg.handlers[:] = [handler]
        lg.setLevel(logging.INFO)
        lg.propagate = False


def client_ip(request: Request) -> str:
    """The visitor's address: Cloudflare's header, then the proxies' headers."""
    for header in ("cf-connecting-ip", "x-real-ip"):
        v = request.headers.get(header)
        if v:
            return v.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "-"


def log_login(request: Request, email: str, result: str, user_id: str | None = None) -> None:
    """result: success | failed | rate_limited | pending | rejected"""
    LOGINS.labels(result).inc()
    access_log.info({"event": "login", "result": result, "email": email, "user_id": user_id,
                     "ip": client_ip(request), "user_agent": request.headers.get("user-agent", "")[:200]})


class _DbTotals:
    """Platform totals for /metrics, read from the database (cached for 30 s)."""

    def __init__(self) -> None:
        self._at = 0.0
        self._families: list = []

    def describe(self):
        return []

    def collect(self):
        if time.monotonic() - self._at > 30:
            try:
                self._families = self._read()
            except Exception as exc:  # noqa: BLE001 - the DB being down must not break /metrics
                app_log.warning({"msg": "metrics: database totals unavailable", "error": str(exc)})
                up = GaugeMetricFamily("fciq_database_reachable", "Backend can query the database")
                up.add_metric([], 0)
                self._families = [up]
            self._at = time.monotonic()
        yield from self._families

    @staticmethod
    def _read() -> list:
        from .db import SessionLocal
        from .orm import Dataset, SavedScenario, SimulationRun, User

        db = SessionLocal()
        try:
            users = GaugeMetricFamily("fciq_users", "User accounts", labels=["status", "role"])
            for status, role, n in db.execute(select(User.status, User.role, func.count()).group_by(User.status,
                                                                                                     User.role)):
                users.add_metric([status or "active", role], n)
            ds = GaugeMetricFamily("fciq_datasets", "Datasets (not removed)", labels=["status", "visibility"])
            for status, vis, n in db.execute(select(Dataset.status, Dataset.visibility, func.count())
                                             .where(Dataset.removed_at.is_(None))
                                             .group_by(Dataset.status, Dataset.visibility)):
                ds.add_metric([status, vis], n)
            size = GaugeMetricFamily("fciq_dataset_storage_bytes", "Stored dataset files")
            size.add_metric([], float(db.scalar(select(func.coalesce(func.sum(Dataset.size_bytes), 0))
                                                .where(Dataset.removed_at.is_(None))) or 0))
            runs = GaugeMetricFamily("fciq_simulation_runs_stored", "Stored simulation runs")
            runs.add_metric([], db.scalar(select(func.count()).select_from(SimulationRun)) or 0)
            scn = GaugeMetricFamily("fciq_saved_scenarios", "Saved scenarios")
            scn.add_metric([], db.scalar(select(func.count()).select_from(SavedScenario)) or 0)
            up = GaugeMetricFamily("fciq_database_reachable", "Backend can query the database")
            up.add_metric([], 1)
            return [users, ds, size, runs, scn, up]
        finally:
            db.close()


REGISTRY.register(_DbTotals())

_SKIP = {"/metrics", "/api/health"}


def install(app: FastAPI) -> None:
    setup_logging()

    @app.middleware("http")
    async def observe(request: Request, call_next):
        path = request.url.path
        if path in _SKIP or not path.startswith("/api"):
            return await call_next(request)
        start = time.perf_counter()
        HTTP_IN_FLIGHT.inc()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            HTTP_IN_FLIGHT.dec()
            elapsed = time.perf_counter() - start
            route = getattr(request.scope.get("route"), "path", None)
            if route is None:
                route = "unmatched"  # 404s: keep label cardinality bounded
            elif not route.startswith("/api"):
                route = "/api" + route
            HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
            HTTP_LATENCY.labels(request.method, route).observe(elapsed)
            user = getattr(request.state, "user", None)
            access_log.info({
                "event": "request",
                "method": request.method,
                "path": path,
                "route": route,
                "status": status,
                "duration_ms": round(elapsed * 1000, 1),
                "ip": client_ip(request),
                "user_id": getattr(user, "id", None),
                "user": getattr(user, "email", None),
                "role": getattr(user, "role", None),
                "user_agent": request.headers.get("user-agent", "")[:200],
            })

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
