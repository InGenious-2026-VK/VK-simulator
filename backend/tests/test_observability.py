"""/metrics for Prometheus and the JSON access log."""

import json
import logging


def test_metrics_endpoint(client, planner):
    client.get("/api/datasets", headers=planner)
    client.post("/api/auth/login", json={"email": "nobody@example.org", "password": "wrong-password"})
    r = client.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    text = r.text
    assert 'fciq_http_requests_total{method="GET",route="/api/datasets",status="200"}' in text
    assert "fciq_http_request_duration_seconds_bucket" in text
    assert 'fciq_logins_total{result="failed"}' in text
    assert "fciq_database_reachable 1.0" in text
    assert 'fciq_users{role="admin",status="active"}' in text
    assert "/metrics" not in [line.split('route="')[1].split('"')[0] for line in text.splitlines()
                             if line.startswith("fciq_http_requests_total{")]


def test_access_log_names_the_user(client, planner, caplog):
    logger = logging.getLogger("foodchainiq.access")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="foodchainiq.access"):
            client.get("/api/datasets?page_size=1", headers={**planner, "CF-Connecting-IP": "203.0.113.7"})
            client.post("/api/auth/login", json={"email": "planner@foodchainiq.local", "password": "nope-nope"})
    finally:
        logger.propagate = False
    lines = [r.msg for r in caplog.records if isinstance(r.msg, dict)]
    req = next(x for x in lines if x.get("event") == "request" and x["route"] == "/api/datasets")
    assert req["user"] == "planner@foodchainiq.local" and req["ip"] == "203.0.113.7" and req["status"] == 200
    fail = next(x for x in lines if x.get("event") == "login")
    assert fail["result"] == "failed" and fail["email"] == "planner@foodchainiq.local"
    json.dumps(req)  # serialisable as one log line
