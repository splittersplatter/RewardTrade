from app import create_app


def test_health_and_json_error():
    app = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///:memory:"})
    client = app.test_client()
    response = client.get("/health")
    assert response.json == {"status": "ok"}
    assert response.headers["X-Request-ID"]
    response = client.get("/missing")
    assert response.status_code == 404
    assert response.json["error"]["request_id"] == response.headers["X-Request-ID"]
    assert client.get("/ready").json == {"status": "ready"}


def test_invalid_configuration_is_rejected(monkeypatch):
    import pytest

    monkeypatch.setenv("DEMO_MODE", "maybe")
    with pytest.raises(ValueError, match="DEMO_MODE"):
        create_app()
    monkeypatch.setenv("DEMO_MODE", "false")
    with pytest.raises(ValueError, match="REDIS_URL"):
        create_app(
            {"DATABASE_URL": "sqlite:///:memory:", "REDIS_URL": "http://localhost"}
        )


def test_openapi_is_served():
    app = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///:memory:"})
    result = app.test_client().get("/openapi.yaml")
    assert result.status_code == 200
    assert b"openapi: 3.1.0" in result.data
    assert b"/market/graph:" in result.data


def test_openapi_covers_all_routes():
    import re
    from pathlib import Path
    import yaml

    app = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///:memory:"})
    spec = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "openapi.yaml").read_text()
    )
    actual = {
        (re.sub(r"<(?:[^:<>]+:)?[^<>]+>", "{id}", rule.rule), method.lower())
        for rule in app.url_map.iter_rules()
        if rule.endpoint != "static"
        for method in rule.methods
        if method not in {"HEAD", "OPTIONS"}
    }
    documented = {
        (path, method)
        for path, operations in spec["paths"].items()
        for method in operations
        if method in {"get", "post", "put", "patch", "delete"}
    }
    assert actual == documented
