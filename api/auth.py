from __future__ import annotations

import json

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from core.auth import (
    build_session_cookie,
    clear_session_cookie,
    create_session_token,
    login_rate_limiter,
    verify_session_token,
    _get_password,
    _token_ttl,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str = ""


def _client_key(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


@router.get("/check")
def auth_check():
    """Return whether the app requires a password."""
    password = _get_password()
    return {
        "required": bool(password),
        "token_ttl_seconds": _token_ttl() if password else 0,
    }


@router.get("/verify")
def auth_verify(request: Request):
    """Validate the current session token."""
    password = _get_password()
    if not password:
        return {"ok": True, "required": False}

    auth_header = request.headers.get("authorization", "")
    token = ""
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = (request.cookies.get("_session") or request.cookies.get("_auth") or "").strip()

    if verify_session_token(token):
        return {"ok": True, "required": True}
    return Response(content='{"ok":false,"error":"未登录或会话已过期"}', status_code=401, media_type="application/json")


@router.post("/login")
def auth_login(body: LoginRequest, request: Request):
    password = _get_password()
    if not password:
        return {"ok": True}

    client_key = _client_key(request)
    if login_rate_limiter.is_blocked(client_key):
        return Response(
            content='{"ok":false,"error":"登录尝试过多，请 15 分钟后再试"}',
            status_code=429,
            media_type="application/json",
        )

    if not body.password or not _compare_password(body.password, password):
        login_rate_limiter.record_failure(client_key)
        return {"ok": False, "error": "密码错误"}

    login_rate_limiter.reset(client_key)
    token = create_session_token()
    response = Response(
        content=json.dumps({"ok": True, "token": token, "expires_in": _token_ttl()}),
        media_type="application/json",
    )
    response.headers["Set-Cookie"] = build_session_cookie(token)
    return response


@router.post("/logout")
def auth_logout():
    response = Response(content='{"ok":true}', media_type="application/json")
    response.headers["Set-Cookie"] = clear_session_cookie()
    return response


def _compare_password(candidate: str, expected: str) -> bool:
    import hmac

    return hmac.compare_digest(candidate, expected)
