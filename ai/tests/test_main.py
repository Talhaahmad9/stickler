from fastapi.testclient import TestClient

from main import app


def test_health_reports_ok() -> None:
    reply = TestClient(app).get("/health")

    assert reply.status_code == 200
    assert reply.json() == {"status": "ok"}
