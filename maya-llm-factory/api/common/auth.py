from __future__ import annotations

import hmac
from typing import Optional

from fastapi import Header, HTTPException, status


def require_bearer_token(expected_token: Optional[str], api_key_env: str):
    async def _dep(authorization: Optional[str] = Header(default=None)) -> str:
        if not expected_token:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "api_key_not_configured",
                    "message": f"Server API key is not configured. Set {api_key_env} in the environment.",
                },
            )
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": "missing_bearer_token", "message": "Missing Authorization: Bearer <token>"},
            )
        token = authorization.split(" ", 1)[1].strip()
        if not token or not hmac.compare_digest(token, expected_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": "invalid_api_key", "message": "Invalid API key"},
            )
        return token

    return _dep
