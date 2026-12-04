from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe

from fastapi import HTTPException, Request, Response
from pwdlib import PasswordHash

from .db import seed_demo

COOKIE = "labshelf_session"
WORKSPACE_COOKIE = "labshelf_demo"
TTL = timedelta(hours=8)
DEMO_TTL = timedelta(days=1)
password_hash = PasswordHash.recommended()
dummy_hash = password_hash.hash(token_urlsafe(32))


def problem(status: int, code: str, message: str, **details):
    return HTTPException(status, detail={"code": code, "message": message, **details})


def digest(token: str):
    return sha256(token.encode()).digest()


def workspace_for(request: Request, conn, response: Response | None = None, *, renew=False):
    if not request.app.state.demo_enabled:
        return 1
    token = request.cookies.get(WORKSPACE_COOKIE)
    if not renew and token and len(token) <= 128:
        row = conn.execute(
            """SELECT id FROM workspaces WHERE browser_hash=%s AND expires_at>clock_timestamp()
               FOR KEY SHARE""",
            (digest(token),),
        ).fetchone()
        if row:
            return row["id"]
    if response is None:
        raise problem(428, "demo_refresh", "데모가 만료되었습니다. 페이지를 새로고침하세요.")
    token = token_urlsafe(32)
    workspace = conn.execute(
        "INSERT INTO workspaces (browser_hash, expires_at) VALUES (%s,%s) RETURNING id",
        (digest(token), datetime.now(timezone.utc) + DEMO_TTL),
    ).fetchone()["id"]
    seed_demo(conn, workspace)
    response.set_cookie(WORKSPACE_COOKIE, token, max_age=int(DEMO_TTL.total_seconds()), httponly=True,
                        secure=request.app.state.secure_cookie, samesite="strict", path=request.app.state.cookie_path)
    return workspace


def account_for(request: Request, conn, workspace: int):
    token = request.cookies.get(COOKIE)
    if not token or len(token) > 128:
        return None
    return conn.execute(
        """SELECT a.id, a.display_name, a.role FROM accounts a
           JOIN sessions s ON a.id=s.account_id
           WHERE s.token_hash=%s AND a.workspace_id=%s AND s.expires_at>CURRENT_TIMESTAMP""",
        (digest(token), workspace),
    ).fetchone()


def require_account(request: Request, conn, workspace: int, role=None):
    account = account_for(request, conn, workspace)
    if account is None:
        raise problem(401, "sign_in_required", "로그인한 뒤 이용하세요.")
    if role and account["role"] != role:
        raise problem(403, "role_required", "이 작업을 수행할 권한이 없습니다.")
    return account


def discard_session(request: Request, conn):
    token = request.cookies.get(COOKIE)
    if token and len(token) <= 128:
        conn.execute("DELETE FROM sessions WHERE token_hash=%s", (digest(token),))


def create_session(request: Request, response: Response, conn, account_id: int):
    discard_session(request, conn)
    conn.execute("DELETE FROM sessions WHERE expires_at <= CURRENT_TIMESTAMP")
    token = token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, account_id, expires_at) VALUES (%s,%s,%s)",
        (digest(token), account_id, datetime.now(timezone.utc) + TTL),
    )
    response.set_cookie(COOKIE, token, max_age=int(TTL.total_seconds()), httponly=True,
                        secure=request.app.state.secure_cookie, samesite="strict", path=request.app.state.cookie_path)
