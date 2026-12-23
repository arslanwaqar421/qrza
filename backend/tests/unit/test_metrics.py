"""Request metrics label by route template, and the metrics port stays private."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from redis.exceptions import ConnectionError as RedisConnectionError

from qrza.core.config import Environment, Settings
from qrza.core.metrics import (
    OTHER_METHOD,
    UNMATCHED,
    MetricsMiddleware,
    QueueDepthCollector,
    serve_metrics,
)
from qrza.worker import QUEUES


def count(method: str, route: str, status: str) -> float:
    value = REGISTRY.get_sample_value(
        "qrza_http_requests_total", {"method": method, "route": route, "status": status}
    )
    return value or 0.0


def test_requests_are_counted_by_route_template_never_the_raw_path() -> None:
    app = FastAPI()

    @app.get("/things/{thing_id}")
    async def thing(thing_id: str) -> dict[str, str]:
        return {"id": thing_id}

    app.add_middleware(MetricsMiddleware)
    client = TestClient(app)
    before = count("GET", "/things/{thing_id}", "200")
    missing = count("GET", UNMATCHED, "404")
    assert client.get("/things/abc?token=secret").status_code == 200
    assert client.get("/nowhere/ayesha@example.pk").status_code == 404
    assert count("GET", "/things/{thing_id}", "200") == before + 1
    assert count("GET", UNMATCHED, "404") == missing + 1
    labels = {
        s.labels.get("route")
        for m in REGISTRY.collect()
        if m.name == "qrza_http_requests"
        for s in m.samples
    }
    assert not any("abc" in str(r) or "ayesha" in str(r) for r in labels)


def test_unknown_methods_are_counted_as_other() -> None:
    app = FastAPI()

    @app.get("/things")
    async def things() -> dict[str, str]:
        return {}

    app.add_middleware(MetricsMiddleware)
    client = TestClient(app)
    before = count(OTHER_METHOD, UNMATCHED, "404")
    head = count("HEAD", UNMATCHED, "404")
    assert client.request("BREW", "/nowhere").status_code == 404
    assert client.request("HEAD", "/nowhere").status_code == 404
    assert count(OTHER_METHOD, UNMATCHED, "404") == before + 1
    assert count("HEAD", UNMATCHED, "404") == head + 1
    assert count("BREW", UNMATCHED, "404") == 0


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def llen(self, queue: str) -> int:
        if self.fail:
            raise RedisConnectionError
        return len(queue)


@pytest.mark.parametrize("fail", [False, True])
def test_queue_depth_is_read_at_scrape_time(fail: bool) -> None:
    collector = QueueDepthCollector("redis://localhost:6379/0")
    collector._redis = FakeRedis(fail)  # type: ignore[assignment]
    families = {f.name: f for f in collector.collect()}
    assert families["qrza_celery_broker_up"].samples[0].value == (0 if fail else 1)
    if fail:
        assert "qrza_celery_queue_length" not in families
    else:
        depths = {s.labels["queue"]: s.value for s in families["qrza_celery_queue_length"].samples}
        assert depths == {q: len(q) for q in QUEUES}


def test_metrics_are_off_by_default_and_bind_to_localhost() -> None:
    settings = Settings(environment=Environment.TEST)
    assert settings.metrics_port is None
    assert settings.metrics_bind == "127.0.0.1"
    assert serve_metrics(settings) is False
