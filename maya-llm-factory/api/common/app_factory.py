from __future__ import annotations

import time
import uuid
from typing import Any, AsyncGenerator, Dict, Optional

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .auth import require_bearer_token
from .config import ServiceConfig, validate_config
from .logging_utils import setup_logging
from .memory import read_meminfo
from .model_manager import ModelManager


def create_app(cfg: ServiceConfig) -> FastAPI:
    errors = validate_config(cfg)
    logger = setup_logging(cfg.service_name, cfg.log_file)
    if errors:
        # Fail fast before service startup (includes missing API key / unsafe host / bad limits).
        for err in errors:
            logger.error(f"config validation error: {err}", extra={"model_id": cfg.model_id})
        raise RuntimeError(f"Refusing to start {cfg.service_name}: invalid configuration: {errors}")

    manager = ModelManager(cfg, logger)

    app = FastAPI(title=f"Maya LLM Factory - {cfg.model_id}", version="0.2.0")
    app.state.cfg = cfg
    app.state.logger = logger
    app.state.manager = manager
    app.state.started_at = time.time()
    app.state.config_errors = errors

    auth_dep = require_bearer_token(cfg.api_key, cfg.api_key_env)

    @app.on_event("startup")
    async def _startup() -> None:
        # Config was validated at creation time; recheck defensively.
        startup_errors = validate_config(cfg)
        if startup_errors:
            raise RuntimeError(f"Refusing to start {cfg.service_name}: {startup_errors}")
        manager.start_idle_monitor()
        if not cfg.lazy_load:
            # Operator may choose preload; still safe.
            try:
                manager.ensure_loaded()
            except Exception as e:
                logger.error(f"preload failed: {e}", extra={"model_id": cfg.model_id})
                raise

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        manager.stop_idle_monitor()
        try:
            manager.unload(reason="shutdown")
        except Exception:
            pass

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = request_id
        start = time.time()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["x-request-id"] = request_id
            return response
        finally:
            latency_ms = int((time.time() - start) * 1000)
            logger.info(
                "request",
                extra={
                    "request_id": request_id,
                    "model_id": cfg.model_id,
                    "path": request.url.path,
                    "method": request.method,
                    "status_code": status_code,
                    "latency_ms": latency_ms,
                    "remote_addr": request.client.host if request.client else None,
                },
            )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        rid = getattr(request.state, "request_id", None)
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        detail.setdefault("type", "http_error")
        detail.setdefault("request_id", rid)
        return JSONResponse(status_code=exc.status_code, content={"error": detail})

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        rid = getattr(request.state, "request_id", None)
        logger.exception("unhandled error", extra={"request_id": rid, "model_id": cfg.model_id})
        return JSONResponse(
            status_code=500,
            content={"error": {"type": "internal_error", "message": "Internal server error", "request_id": rid}},
        )

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        st = manager.status()
        return {
            "status": "ok" if not app.state.config_errors else "degraded",
            "service": cfg.service_name,
            "model_id": cfg.model_id,
            "model_loaded": st["loaded"],
            "model_healthy": st["healthy"],
            "uptime_seconds": int(time.time() - app.state.started_at),
        }

    @app.get("/health/model")
    async def health_model(_token: str = Depends(auth_dep)) -> Dict[str, Any]:
        return manager.status()

    @app.get("/v1/models")
    async def list_models(_token: str = Depends(auth_dep)) -> Dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {
                    "id": cfg.model_id,
                    "object": "model",
                    "owned_by": "maya-llm-factory",
                    "permission": [],
                    "metadata": {
                        "name": cfg.model_name,
                        "quantization": cfg.quantization,
                        "license": cfg.license,
                        "source_url": cfg.source_url,
                        "role": cfg.role,
                    },
                }
            ],
        }

    def _normalize_chat_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        # Ensure model id is set for llama-server; accept OpenAI-like payload.
        body = dict(payload)
        body["model"] = cfg.model_id
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise HTTPException(status_code=400, detail={"error": "invalid_request", "message": "messages must be a non-empty list"})
        # Basic limits / defaults
        body.setdefault("temperature", 0.7)
        body.setdefault("top_p", 0.95)
        body.setdefault("max_tokens", 512)
        # Prevent absurd values
        if isinstance(body.get("max_tokens"), int) and body["max_tokens"] > 4096:
            body["max_tokens"] = 4096
        return body

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, _token: str = Depends(auth_dep)):
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail={"error": "invalid_json", "message": "Request body must be valid JSON"})
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail={"error": "invalid_request", "message": "Request body must be a JSON object"})

        body = _normalize_chat_payload(payload)
        stream = bool(body.get("stream", False))

        # Ensure model is loaded (lazy) with RAM/lock protection.
        try:
            manager.ensure_ready_for_request()
        except FileNotFoundError as e:
            raise HTTPException(status_code=503, detail={"error": "model_not_found", "message": str(e)})
        except TimeoutError as e:
            raise HTTPException(status_code=504, detail={"error": "model_start_timeout", "message": str(e)})
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail={"error": "model_load_failed", "message": str(e)})
        except Exception as e:
            raise HTTPException(status_code=500, detail={"error": "model_load_error", "message": str(e)})

        upstream = f"{manager.server.base_url()}/v1/chat/completions"
        timeout = cfg.request_timeout_seconds

        if not stream:
            async with httpx.AsyncClient(timeout=timeout) as client:
                try:
                    r = await client.post(upstream, json=body)
                except httpx.TimeoutException:
                    raise HTTPException(status_code=504, detail={"error": "upstream_timeout", "message": "Model inference timed out"})
                except httpx.HTTPError as e:
                    raise HTTPException(status_code=502, detail={"error": "upstream_error", "message": str(e)})
            manager.touch()
            if r.status_code >= 400:
                # pass through upstream error safely
                try:
                    err = r.json()
                except Exception:
                    err = {"message": r.text[:500]}
                raise HTTPException(status_code=502, detail={"error": "upstream_model_error", "message": err})
            return JSONResponse(status_code=200, content=r.json())

        async def stream_gen() -> AsyncGenerator[bytes, None]:
            async with httpx.AsyncClient(timeout=None) as client:
                try:
                    async with client.stream("POST", upstream, json=body, timeout=timeout) as r:
                        if r.status_code >= 400:
                            body_text = await r.aread()
                            msg = body_text.decode("utf-8", errors="replace")[:500]
                            yield f"data: {{\"error\":{{\"message\":{msg!r}}}}}\n\n".encode("utf-8")
                            return
                        async for line in r.aiter_lines():
                            if line is None:
                                continue
                            # llama-server sends SSE lines like "data: {...}" and "data: [DONE]"
                            yield (line + "\n\n").encode("utf-8")
                except httpx.TimeoutException:
                    yield b"data: {\"error\":{\"message\":\"upstream timeout\"}}\n\n"
                except Exception as e:
                    yield f"data: {{\"error\":{{\"message\":{str(e)!r}}}}}\n\n".encode("utf-8")
                finally:
                    manager.touch()

        return StreamingResponse(stream_gen(), media_type="text/event-stream")

    @app.get("/v1/status")
    async def status(_token: str = Depends(auth_dep)) -> Dict[str, Any]:
        st = manager.status()
        st["config_errors"] = app.state.config_errors
        st["host"] = cfg.host
        st["port"] = cfg.port
        return st

    @app.get("/")
    async def root() -> Dict[str, Any]:
        return {
            "service": cfg.service_name,
            "model_id": cfg.model_id,
            "status": "ok",
            "endpoints": ["/health", "/health/model", "/v1/models", "/v1/chat/completions", "/v1/status"],
        }

    return app
