import warnings

from app.main import app

with warnings.catch_warnings():
    # Starlette 1.x warns on import that its TestClient's httpx backend is deprecated (httpx2 not installed).
    warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
    from fastapi.testclient import TestClient


def test_current_list_page_renders():
    r = TestClient(app).get("/lista")
    assert r.status_code == 200
    assert 'id="lista-app"' in r.text


def test_dated_list_page_renders():
    r = TestClient(app).get("/lista/2026-12-09")
    assert r.status_code == 200
    assert 'id="lista-app"' in r.text
