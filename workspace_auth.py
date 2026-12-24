"""
Anonymous signed workspace cookie (HMAC-SHA256) behind get_workspace().
Can be replaced with real user auth later without changing repository/API code.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from typing import Optional

from fastapi import Request, Response

from storage import get_repos

COOKIE_NAME = "flowextract_ws"
WORKSPACE_ID_RE = re.compile(r"^ws_[a-f0-9]{24}$")
RETENTION_DAYS = 7
TOUCH_INTERVAL_SECONDS = 600  # 10 minutes


def _secret_key() -> bytes:
    raw = os.environ.get("SECRET_KEY") or os.environ.get("GEMINI_API_KEY") or "dev-insecure-secret-key"
    return raw.encode("utf-8")


def _is_secure_cookie() -> bool:
    return (
        os.environ.get("ENVIRONMENT", "").lower() == "production"
        or os.environ.get("RENDER", "").lower() == "true"
    )


def sign_workspace_id(workspace_id: str) -> str:
    sig = hmac.new(_secret_key(), workspace_id.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{workspace_id}.{sig}"


def verify_signed_cookie(cookie_val: Optional[str]) -> Optional[str]:
    if not cookie_val or "." not in cookie_val:
        return None
    ws_id, sig = cookie_val.rsplit(".", 1)
    if not WORKSPACE_ID_RE.match(ws_id):
        return None
    expected = hmac.new(_secret_key(), ws_id.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return ws_id


def new_workspace_id() -> str:
    return f"ws_{secrets.token_hex(12)}"


def set_workspace_cookie(response: Response, workspace_id: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=sign_workspace_id(workspace_id),
        httponly=True,
        samesite="lax",
        secure=_is_secure_cookie(),
        max_age=RETENTION_DAYS * 86400,
        path="/",
    )


def clear_workspace_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")


def get_workspace(request: Request, response: Response) -> str:
    """
    FastAPI dependency returning the validated workspace_id.
    In local dev ('files' backend without DEV_NO_AUTH=0), returns 'default' so existing
    samples/ and output/ directories work unchanged.
    """
    backend = (os.environ.get("STORAGE_BACKEND") or "files").strip().lower()
    if backend == "files" and os.environ.get("DEV_NO_AUTH", "1") != "0":
        return "default"

    repos = get_repos()
    ws_id = verify_signed_cookie(request.cookies.get(COOKIE_NAME))
    if ws_id is None:
        ws_id = new_workspace_id()
        repos.workspaces.get_or_create(ws_id)
        set_workspace_cookie(response, ws_id)
    else:
        repos.workspaces.get_or_create(ws_id)
        repos.workspaces.touch_last_active(ws_id, min_interval_seconds=TOUCH_INTERVAL_SECONDS)
    return ws_id
