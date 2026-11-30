import os
import re
import uuid
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, g, jsonify, send_file
from sqlalchemy import create_engine, text
from werkzeug.exceptions import HTTPException


def create_app(config=None):
    app = Flask(__name__)
    demo_mode = os.environ.get("DEMO_MODE", "false").lower()
    if demo_mode not in {"true", "false"}:
        raise ValueError("DEMO_MODE must be true or false")
    app.config.update(
        DATABASE_URL=os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:password@localhost:5432/rewardtrade",
        ),
        REDIS_URL=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        DEMO_MODE=demo_mode == "true",
        TOKEN_SECRET=os.environ.get("TOKEN_SECRET"),
        TOKEN_TTL_SECONDS=3600,
        FAUCET_PRESETS=os.environ.get("FAUCET_PRESETS", "100,500,1000"),
        ORDER_TTL_SECONDS=os.environ.get("ORDER_TTL_SECONDS", "86400"),
    )
    if config:
        app.config.update(config)
    if not app.config["DATABASE_URL"] or not app.config["REDIS_URL"]:
        raise ValueError("DATABASE_URL and REDIS_URL are required")
    redis_url = urlparse(app.config["REDIS_URL"])
    if redis_url.scheme not in {"redis", "rediss"} or not redis_url.hostname:
        raise ValueError("REDIS_URL must be a Redis URL with a hostname")
    if not isinstance(app.config["DEMO_MODE"], bool):
        raise ValueError("DEMO_MODE must be a boolean")
    if not app.config["TOKEN_SECRET"]:
        if app.config["DEMO_MODE"] or app.config.get("TESTING"):
            app.config["TOKEN_SECRET"] = "local-demo-only-change-me"
        else:
            raise ValueError("TOKEN_SECRET is required outside demo mode")
    if (
        not isinstance(app.config["TOKEN_TTL_SECONDS"], int)
        or app.config["TOKEN_TTL_SECONDS"] <= 0
    ):
        raise ValueError("TOKEN_TTL_SECONDS must be a positive integer")
    try:
        ttl = int(app.config["ORDER_TTL_SECONDS"])
    except (ValueError, TypeError):
        raise ValueError("ORDER_TTL_SECONDS must be a positive integer") from None
    if ttl <= 0:
        raise ValueError("ORDER_TTL_SECONDS must be a positive integer")
    app.config["ORDER_TTL_SECONDS"] = ttl
    presets = app.config["FAUCET_PRESETS"]
    if not isinstance(presets, str):
        raise ValueError("FAUCET_PRESETS must be comma-separated decimal amounts")
    presets = [item.strip() for item in presets.split(",")]
    if not presets or any(
        not re.fullmatch(r"\d{1,20}(?:\.\d{1,8})?", item) or Decimal(item) <= 0
        for item in presets
    ):
        raise ValueError(
            "FAUCET_PRESETS must contain positive point amounts with at most eight decimals"
        )
    if len({Decimal(item) for item in presets}) != len(presets):
        raise ValueError("FAUCET_PRESETS must not contain duplicates")
    app.config["FAUCET_PRESETS"] = presets
    engine = create_engine(app.config["DATABASE_URL"], pool_pre_ping=True)
    app.extensions["db_engine"] = engine
    from app.routes import api

    app.register_blueprint(api)

    @app.before_request
    def request_id():
        g.request_id = str(uuid.uuid4())

    @app.after_request
    def add_request_id(response):
        response.headers["X-Request-ID"] = g.request_id
        return response

    @app.errorhandler(Exception)
    def error(exc):
        if isinstance(exc, HTTPException):
            code, message = exc.code or 500, exc.description
        else:
            app.logger.exception("Unhandled request error")
            code, message = 500, "Internal server error"
        return jsonify(error={"message": message, "request_id": g.request_id}), code

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/openapi.yaml")
    def openapi():
        return send_file(
            Path(__file__).resolve().parent.parent / "openapi.yaml",
            mimetype="application/yaml",
        )

    @app.get("/config")
    def public_config():
        return jsonify(
            demo_mode=app.config["DEMO_MODE"],
            faucet_presets=app.config["FAUCET_PRESETS"]
            if app.config["DEMO_MODE"]
            else [],
        )

    @app.get("/ready")
    def ready():
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            return jsonify(status="unavailable"), 503
        return jsonify(status="ready")

    return app
