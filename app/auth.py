from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Optional

from fastapi import Depends, HTTPException, Request, Response, status

from .config import settings
from .db import get_db


SESSION_TTL_SECONDS = 60 * 60 * 24 * 7


def _signature(payload: bytes) -> str:
    key = settings.panel_secret_key.encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def create_session_token(user_id: int, username: str) -> str:
    payload = {
        "uid": user_id,
        "username": username,
        "iat": int(time.time()),
        "nonce": secrets.token_urlsafe(12),
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return raw.decode("ascii") + "." + _signature(raw)


def decode_session_token(token: str) -> Optional[dict[str, Any]]:
    try:
        raw, sig = token.rsplit(".", 1)
        payload_bytes = raw.encode("ascii")
        if not hmac.compare_digest(sig, _signature(payload_bytes)):
            return None
        payload = json.loads(base64.urlsafe_b64decode(payload_bytes))
        if int(payload.get("iat", 0)) + SESSION_TTL_SECONDS < time.time():
            return None
        return payload
    except Exception:
        return None


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        settings.session_cookie,
        token,
        httponly=True,
        secure=settings.secure_cookie,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(settings.session_cookie)


def current_user(request: Request, db=Depends(get_db)) -> dict[str, Any]:
    token = request.cookies.get(settings.session_cookie)
    payload = decode_session_token(token) if token else None
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    row = db.execute("SELECT id, username, created_at, last_login_at FROM users WHERE id = ?", (payload["uid"],)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    return dict(row)
