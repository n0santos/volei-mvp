"""Admin login for the attendance list: one shared password unlocks admin actions.

Unlike the referee login there is no global middleware: routes opt in with
`Depends(require_admin)`. The password comes from ADMIN_SENHA; when unset
(local dev, tests) everyone is admin.
"""
import hashlib
import hmac
import os

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

COOKIE = "admin"
COOKIE_MAX_AGE = 180 * 24 * 3600

router = APIRouter()


def _password() -> str:
    return os.environ.get("ADMIN_SENHA", "")


def _token(password: str) -> str:
    # Derived from the password, so changing it logs everyone out.
    return hmac.new(password.encode(), b"admin", hashlib.sha256).hexdigest()


def is_admin(request: Request) -> bool:
    password = _password()
    if not password:
        return True
    return hmac.compare_digest(request.cookies.get(COOKIE, ""), _token(password))


def player_out(p, request: Request) -> dict:
    """A player as the API shows it. The skill score only goes to the admin: anyone else
    (the night screens are open to the whole group) gets no score at all."""
    out = {"id": p.id, "name": p.name, "gender": p.gender, "active": p.active, "is_member": p.is_member, "staff": p.staff}
    if is_admin(request):
        out["score"] = p.score
    return out


def without_scores(items: list[dict], request: Request) -> list[dict]:
    """Drops "score" from each dict unless the request is the admin's."""
    if is_admin(request):
        return items
    return [{k: v for k, v in d.items() if k != "score"} for d in items]


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(401, "Só a admin pode fazer isso. Toque em “Entrar como admin”.")


class LoginRequest(BaseModel):
    senha: str


@router.get("/api/admin")
def status(request: Request):
    return {"admin": is_admin(request), "login_ativo": bool(_password())}


@router.post("/api/admin/login")
def login(req: LoginRequest, request: Request, response: Response):
    password = _password()
    if not password:
        return {"admin": True}
    if not hmac.compare_digest(req.senha.encode(), password.encode()):
        raise HTTPException(401, "Senha incorreta")
    response.set_cookie(
        COOKIE, _token(password), max_age=COOKIE_MAX_AGE, httponly=True, samesite="lax",
        secure=request.headers.get("x-forwarded-proto") == "https",
    )
    return {"admin": True}


@router.post("/api/admin/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"admin": False}
