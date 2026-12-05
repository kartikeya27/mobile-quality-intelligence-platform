from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.observability import install_metrics


def create_test_app():
    app = FastAPI()

    @app.get("/items/{item_id}")
    def item(item_id: str):
        return {"status": "ok"}

    @app.get("/protected")
    def protected():
        raise HTTPException(status_code=401)

    @app.get("/failure")
    def failure():
        raise RuntimeError("Synthetic failure")

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    install_metrics(app)
    return app


def test_metrics_endpoint():
    client = TestClient(create_test_app())

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "mqi_http_requests_total" in response.text
    assert response.headers["cache-control"] == "no-store"


def test_successful_request_metrics():
    client = TestClient(create_test_app())

    assert client.get("/items/example").status_code == 200

    metrics = client.get("/metrics").text

    assert (
        'mqi_http_requests_total{method="GET",'
        'route="/items/{item_id}",status="200"} 1.0'
    ) in metrics

    assert "mqi_http_request_duration_seconds_bucket" in metrics


def test_sensitive_values_not_used_as_labels():
    client = TestClient(create_test_app())

    client.get(
        "/items/private-identifier",
        params={"token": "synthetic-sensitive-value"},
    )

    metrics = client.get("/metrics").text

    assert "private-identifier" not in metrics
    assert "synthetic-sensitive-value" not in metrics
    assert "/items/{item_id}" in metrics


def test_authentication_error_metrics():
    client = TestClient(create_test_app())

    assert client.get("/protected").status_code == 401

    metrics = client.get("/metrics").text

    assert (
        'route="/protected",status="401"'
    ) in metrics


def test_server_error_metrics():
    client = TestClient(
        create_test_app(),
        raise_server_exceptions=False,
    )

    assert client.get("/failure").status_code == 500

    metrics = client.get("/metrics").text

    assert 'route="/failure",status="500"' in metrics
    assert "mqi_http_requests_in_progress 0.0" in metrics


def test_health_and_scrape_excluded():
    client = TestClient(create_test_app())

    client.get("/api/health")
    client.get("/metrics")

    metrics = client.get("/metrics").text

    assert 'route="/api/health"' not in metrics
    assert 'route="/metrics"' not in metrics


def test_registry_isolation_and_bounded_unknown_routes():
    first = TestClient(create_test_app())
    second = TestClient(create_test_app())

    first.get("/items/example")
    first.get("/unknown-one")
    first.get("/unknown-two")

    metrics = first.get("/metrics").text

    assert (
        'route="unmatched",status="404"} 2.0'
    ) in metrics

    assert "/unknown-one" not in metrics
    assert "/unknown-two" not in metrics

    assert 'route="/items/{item_id}"' not in (
        second.get("/metrics").text
    )
