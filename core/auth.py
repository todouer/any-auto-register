"""Authentication and security middleware for server deployment.

Set ``APP_PASSWORD`` to enable access protection. When enabled, API requests
must carry a valid session via:

  - Header ``Authorization: Bearer <jwt>``
  - Cookie ``_session=<jwt>``

``APP_SECRET`` should be set to a long random string in production; if omitted
it is derived from ``APP_PASSWORD`` (less ideal but still works).

Health / ready / auth endpoints remain public for probes and login.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

_PUBLIC_PREFIXES = ("/api/health", "/api/ready", "/api/auth/")
_STATIC_PREFIXES = ("/assets/", "/favicon.ico")
_DEFAULT_TOKEN_TTL = 24 * 3600
_LOGIN_WINDOW_SECONDS = 900
_LOGIN_MAX_ATTEMPTS = 5


def _get_password() -> str:
    return os.environ.get("APP_PASSWORD", "").strip()


def _token_ttl() -> int:
    raw = os.environ.get("APP_TOKEN_TTL_SECONDS", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return _DEFAULT_TOKEN_TTL


def _get_secret() -> str:
    explicit = os.environ.get("APP_SECRET", "").strip()
    if explicit:
        return explicit
    password = _get_password()
    if password:
        return hashlib.sha256(f"any-auto-register:{password}".encode("utf-8")).hexdigest()
    return ""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def create_session_token() -> str:
    """Issue a signed JWT session token."""
    secret = _get_secret()
    if not secret:
        raise RuntimeError("APP_SECRET or APP_PASSWORD is required to issue tokens")
    now = int(time.time())
    payload = {
        "sub": "admin",
        "iat": now,
        "exp": now + _token_ttl(),
        "jti": secrets.token_hex(16),
    }
    header = {"alg": "HS256", "typ": "JWT"}
    encoded_header = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    encoded_payload = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{encoded_header}.{encoded_payload}".encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{encoded_header}.{encoded_payload}.{_b64url_encode(signature)}"


def verify_session_token(token: str) -> bool:
    """Return True when *token* is a valid JWT or legacy plain password."""
    token = (token or "").strip()
    if not token:
        return False

    password = _get_password()
    if password and hmac.compare_digest(token, password):
        return True

    secret = _get_secret()
    if not secret or token.count(".") != 2:
        return False

    try:
        encoded_header, encoded_payload, encoded_signature = token.split(".", 2)
        signing_input = f"{encoded_header}.{encoded_payload}".encode("utf-8")
        expected_signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_signature = _b64url_decode(encoded_signature)
        if not hmac.compare_digest(expected_signature, actual_signature):
            return False
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
        return int(payload.get("exp", 0) or 0) > int(time.time())
    except Exception:
        return False


def _extract_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return (request.cookies.get("_session") or request.cookies.get("_auth") or "").strip()


def _secure_cookie_enabled() -> bool:
    return os.environ.get("APP_SECURE_COOKIE", "").strip().lower() in ("1", "true", "yes")


def build_session_cookie(token: str) -> str:
    parts = [
        f"_session={token}",
        "HttpOnly",
        "Path=/",
        "SameSite=Lax",
        f"Max-Age={_token_ttl()}",
    ]
    if _secure_cookie_enabled():
        parts.append("Secure")
    return "; ".join(parts)


def clear_session_cookie() -> str:
    parts = ["_session=", "HttpOnly", "Path=/", "SameSite=Lax", "Max-Age=0"]
    if _secure_cookie_enabled():
        parts.append("Secure")
    return "; ".join(parts)


@dataclass
class LoginRateLimiter:
    window_seconds: int = _LOGIN_WINDOW_SECONDS
    max_attempts: int = _LOGIN_MAX_ATTEMPTS
    _attempts: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    _lock: Lock = field(default_factory=Lock)

    def is_blocked(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            timestamps = [ts for ts in self._attempts[key] if now - ts < self.window_seconds]
            self._attempts[key] = timestamps
            return len(timestamps) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._attempts[key].append(time.time())

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


login_rate_limiter = LoginRateLimiter()


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        password = _get_password()
        if not password:
            return await call_next(request)

        path = request.url.path
        if any(path.startswith(p) for p in _PUBLIC_PREFIXES):
            return await call_next(request)
        if any(path.startswith(p) for p in _STATIC_PREFIXES):
            return await call_next(request)
        if not path.startswith("/api"):
            return await call_next(request)

        if verify_session_token(_extract_token(request)):
            return await call_next(request)

        return Response(content='{"detail":"Unauthorized"}', status_code=401, media_type="application/json")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if _get_password():
            response.headers.setdefault("Cache-Control", "no-store")
        return response
