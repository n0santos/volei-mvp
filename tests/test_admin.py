import pytest
from fastapi import HTTPException, Response
from starlette.requests import Request

from app.admin import COOKIE, LoginRequest, is_admin, login, require_admin


def request(method="GET", cookie=None, name=COOKIE):
    headers = [(b"cookie", f"{name}={cookie}".encode())] if cookie else []
    return Request({"type": "http", "method": method, "path": "/", "headers": headers, "query_string": b""})


def login_cookie(senha):
    response = Response()
    login(LoginRequest(senha=senha), request("POST"), response)
    return response.headers["set-cookie"].split(";")[0].split("=", 1)[1]


def test_without_password_everyone_is_admin(monkeypatch):
    monkeypatch.delenv("ADMIN_SENHA", raising=False)
    assert is_admin(request())


def test_with_password_viewer_is_not_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    assert not is_admin(request())


def test_wrong_password_is_refused(monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    with pytest.raises(HTTPException) as exc:
        login(LoginRequest(senha="errada"), request("POST"), Response())
    assert exc.value.status_code == 401


def test_login_cookie_makes_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    assert is_admin(request(cookie=login_cookie("segredo")))


def test_referee_cookie_is_not_admin(monkeypatch):
    from app.arbitro import COOKIE as ARBITRO_COOKIE, LoginRequest as ArbitroLogin, login as arbitro_login
    monkeypatch.setenv("ARBITRO_SENHA", "segredo")
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    response = Response()
    arbitro_login(ArbitroLogin(senha="segredo"), request("POST"), response)
    token = response.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    assert not is_admin(request(cookie=token, name=ARBITRO_COOKIE))
    assert not is_admin(request(cookie=token))  # even under the admin cookie name


def test_require_admin_raises_401_without_cookie(monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    with pytest.raises(HTTPException) as exc:
        require_admin(request())
    assert exc.value.status_code == 401
