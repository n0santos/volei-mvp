import asyncio
import warnings
from datetime import date, datetime


import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import realtime
from app.database import Base, get_db
from app.main import app
from app.models import Absence, CancelledDay, Player, Signup

with warnings.catch_warnings():
    # Starlette 1.x warns on import that its TestClient's httpx backend is deprecated (httpx2 not installed).
    warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
    from fastapi.testclient import TestClient

WED = date(2026, 12, 9)
SAT = date(2026, 12, 12)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Local = sessionmaker(bind=engine)

    def override():
        s = Local()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override
    session = Local()
    yield session
    session.close()
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.delenv("ADMIN_SENHA", raising=False)
    return TestClient(app)


@pytest.fixture
def clock(monkeypatch):
    def set_now(dt):
        monkeypatch.setattr("app.services.lista.now_local", lambda: dt)
    return set_now


def add_player(db, name, is_member=True, active=True):
    p = Player(name=name, is_member=is_member, active=active)
    db.add(p)
    db.commit()
    return p.id


def signup(client, day, player_id):
    return client.post(f"/api/lista/{day.isoformat()}/inscrever", json={"player_id": player_id})


def withdraw(client, day, player_id):
    return client.post(f"/api/lista/{day.isoformat()}/desistir", json={"player_id": player_id})


def test_signup_before_10_is_refused(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 9, 59))
    r = signup(client, WED, pid)
    assert r.status_code == 400
    assert r.json()["detail"] == "A lista abre às 10:00"


def test_signup_and_list_order(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia", "Cris")]
    for minute, pid in zip((1, 2, 3), ids):
        clock(datetime(2026, 12, 9, 10, minute))
        assert signup(client, WED, pid).status_code == 200

    clock(datetime(2026, 12, 9, 10, 5))
    r = client.get(f"/api/lista/{WED.isoformat()}")
    assert r.status_code == 200
    body = r.json()
    assert [e["player_id"] for e in body["members"]] == ids
    assert [e["label"] for e in body["members"]] == ["garantido"] * 3
    assert body["others"] == []
    assert body["day"] == "2026-12-09"
    assert body["weekday_label"] == "qua 09/12"
    assert body["closed"] is False
    assert body["cancelled"] is False
    assert body["admin"] is True
    assert body["opens_at"] == "2026-12-09T10:00:00"
    assert body["closes_at"] == "2026-12-09T17:00:00"
    assert body["withdraw_until"] == "2026-12-09T17:30:00"
    assert body["game_at"] == "2026-12-09T18:30:00"
    assert body["server_now"] == "2026-12-09T10:05:00.000000"
    assert body["suspended_ids"] == []


def test_signup_response_is_the_list(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 0, 0, 123456))
    body = signup(client, WED, pid).json()
    assert [e["player_id"] for e in body["members"]] == [pid]
    assert body["server_now"] == "2026-12-09T10:00:00.123456"


# Às 18:00 de um dia de jogo o GET também abre a sessão da noite, e Session.created_at ainda usa
# datetime.utcnow() (pré-existente).
@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
def test_get_without_date_uses_current_game_day(client, db, clock):
    clock(datetime(2026, 12, 9, 21, 0))  # depois da virada: próximo jogo é sábado
    assert client.get("/api/lista").json()["day"] == "2026-12-12"
    clock(datetime(2026, 12, 9, 20, 59))
    assert client.get("/api/lista").json()["day"] == "2026-12-09"


def test_double_signup_is_409(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 1))
    assert signup(client, WED, pid).status_code == 200
    r = signup(client, WED, pid)
    assert r.status_code == 409
    assert r.json()["detail"] == "Você já está na lista"
    assert db.query(Signup).count() == 1


def test_integrity_error_on_commit_is_409(client, db, clock, monkeypatch):
    # Corrida: duas requisições passam pela verificação antes de qualquer commit.
    import app.lista as lista_routes
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 1))
    monkeypatch.setattr(lista_routes, "active_signup", lambda db, day, player_id: None)
    assert signup(client, WED, pid).status_code == 200
    r = signup(client, WED, pid)
    assert r.status_code == 409
    assert r.json()["detail"] == "Você já está na lista"
    assert db.query(Signup).count() == 1


def test_db_rejects_second_active_signup(db):
    pid = add_player(db, "Ana")
    t = datetime(2026, 12, 9, 10, 1)
    db.add(Signup(game_date=WED, player_id=pid, member=True, created_at=t))
    db.commit()
    db.add(Signup(game_date=WED, player_id=pid, member=True, created_at=t))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    first = db.query(Signup).one()
    first.withdrawn_at = datetime(2026, 12, 9, 10, 2)
    db.commit()
    db.add(Signup(game_date=WED, player_id=pid, member=True, created_at=datetime(2026, 12, 9, 10, 3)))
    db.commit()
    assert db.query(Signup).count() == 2


def test_signup_at_exactly_10_is_accepted(client, db, clock):
    ana, bia = add_player(db, "Ana"), add_player(db, "Bia")
    clock(datetime(2026, 12, 9, 9, 59, 59, 999999))
    assert signup(client, WED, ana).status_code == 400
    clock(datetime(2026, 12, 9, 10, 0, 0, 0))
    assert signup(client, WED, bia).status_code == 200


def test_signup_after_game_time_is_refused(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 18, 30))
    r = signup(client, WED, pid)
    assert r.status_code == 400
    assert r.json()["detail"] == "A lista deste jogo já foi encerrada"


def test_inactive_player_is_404(client, db, clock):
    pid = add_player(db, "Ana", active=False)
    clock(datetime(2026, 12, 9, 10, 1))
    assert signup(client, WED, pid).status_code == 404
    assert signup(client, WED, 999).status_code == 404


def test_member_question_required(client, db, clock):
    pid = add_player(db, "Ana", is_member=None)
    clock(datetime(2026, 12, 9, 10, 1))
    r = signup(client, WED, pid)
    assert r.status_code == 400
    assert r.json()["detail"] == "Responda se é sócio(a)"

    assert client.post(f"/api/players/{pid}/socio", json={"is_member": True}).status_code == 200
    r = signup(client, WED, pid)
    assert r.status_code == 200
    assert r.json()["members"][0]["player_id"] == pid


def test_changing_member_needs_admin(client, db, clock, monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "x")
    pid = add_player(db, "Ana", is_member=None)
    assert client.post(f"/api/players/{pid}/socio", json={"is_member": False}).status_code == 200
    assert client.post(f"/api/players/{pid}/socio", json={"is_member": True}).status_code == 401
    db.expire_all()
    assert db.get(Player, pid).is_member is False

    clock(datetime(2026, 12, 9, 10, 1))
    r = signup(client, WED, pid)
    assert r.status_code == 200
    assert r.json()["others"][0]["player_id"] == pid


def test_confirmed_cannot_withdraw_after_1730(client, db, clock, monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "x")
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 11, 0))
    assert signup(client, WED, pid).status_code == 200

    clock(datetime(2026, 12, 9, 17, 31))
    r = withdraw(client, WED, pid)
    assert r.status_code == 403
    assert r.json()["detail"] == "Não dá mais para desistir pelo app. Fale com a admin."

    clock(datetime(2026, 12, 9, 17, 29))
    r = withdraw(client, WED, pid)
    assert r.status_code == 200
    assert r.json()["members"] == []


def test_admin_can_withdraw_confirmed_after_1730(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 11, 0))
    assert signup(client, WED, pid).status_code == 200
    clock(datetime(2026, 12, 9, 17, 31))
    assert withdraw(client, WED, pid).status_code == 200


def test_waitlisted_can_withdraw_after_1730(client, db, clock, monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "x")
    ids = [add_player(db, f"Avulso {i}", is_member=False) for i in range(13)]
    for i, pid in enumerate(ids):
        clock(datetime(2026, 12, 9, 10, i + 1))
        assert signup(client, WED, pid).status_code == 200

    clock(datetime(2026, 12, 9, 17, 31))
    last = ids[-1]
    state = client.get(f"/api/lista/{WED.isoformat()}").json()
    assert state["others"][-1]["label"] == "espera"
    r = withdraw(client, WED, last)
    assert r.status_code == 200
    assert last not in [e["player_id"] for e in r.json()["others"]]


def test_withdraw_without_signup_is_404(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 1))
    assert withdraw(client, WED, pid).status_code == 404


def test_suspended_player_cannot_sign_up(client, db, clock):
    pid = add_player(db, "Ana")
    db.add(Absence(player_id=pid, game_date=date(2026, 12, 7), confirmed_at=datetime(2026, 12, 7, 22, 0)))
    db.commit()

    clock(datetime(2026, 12, 9, 10, 1))
    r = signup(client, WED, pid)
    assert r.status_code == 403
    assert r.json()["detail"] == "Você está suspenso(a) neste jogo"
    assert client.get(f"/api/lista/{WED.isoformat()}").json()["suspended_ids"] == [pid]

    clock(datetime(2026, 12, 11, 10, 1))
    assert signup(client, SAT, pid).status_code == 200


def test_suspended_players_signup_is_left_out_of_the_list(client, db, clock):
    # Inscrita antes de a falta ser confirmada: a inscrição fica no banco mas não conta.
    pid = add_player(db, "Ana")
    db.add(Signup(game_date=WED, player_id=pid, member=True, created_at=datetime(2026, 12, 7, 10, 1)))
    db.add(Absence(player_id=pid, game_date=date(2026, 12, 7), confirmed_at=datetime(2026, 12, 7, 22, 0)))
    db.commit()
    clock(datetime(2026, 12, 9, 10, 1))
    assert client.get(f"/api/lista/{WED.isoformat()}").json()["members"] == []


def test_cancelled_day_refuses_signup(client, db, clock):
    pid = add_player(db, "Ana")
    db.add(CancelledDay(game_date=WED))
    db.commit()
    clock(datetime(2026, 12, 9, 10, 1))
    r = signup(client, WED, pid)
    assert r.status_code == 400
    assert r.json()["detail"] == "Sem jogo neste dia"
    assert client.get(f"/api/lista/{WED.isoformat()}").json()["cancelled"] is True


def test_non_game_day_refuses_signup(client, db, clock):
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 10, 10, 1))
    r = signup(client, date(2026, 12, 10), pid)
    assert r.status_code == 400
    assert r.json()["detail"] == "Sem jogo neste dia"


def test_ws_lista_gets_the_list_itself_on_signup(db, clock, monkeypatch):
    # At 10:00 every open page used to refetch after each signup; now the list comes in the push.
    monkeypatch.delenv("ADMIN_SENHA", raising=False)
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 1))
    with TestClient(app) as c, c.websocket_connect("/ws/lista") as ws:
        r = signup(c, WED, pid)
        assert r.status_code == 200
        msg = ws.receive_json()
        assert msg["type"] == "list"
        assert msg["data"]["day"] == WED.isoformat()
        assert [e["name"] for e in msg["data"]["members"]] == ["Ana"]
        assert "admin" not in msg["data"]  # the same for every page; each keeps its own flag
        assert msg["data"]["rev"] == r.json()["rev"]
    assert not realtime.lista_connections


def test_revision_grows_with_each_change_and_gets_carry_it(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    clock(datetime(2026, 12, 9, 10, 1))
    before = client.get(f"/api/lista/{WED.isoformat()}").json()["rev"]
    r1 = signup(client, WED, ids[0]).json()
    r2 = signup(client, WED, ids[1]).json()
    assert before < r1["rev"] < r2["rev"]
    assert r1["boot"] == r2["boot"]
    assert client.get(f"/api/lista/{WED.isoformat()}").json()["rev"] == r2["rev"]


class GrowingSocket:
    """A phone that opens the page while the broadcast is sending: adds a socket to the set mid-loop."""

    def __init__(self, sockets):
        self.sockets = sockets

    async def send_json(self, data):
        self.sockets.add(object())


def test_broadcast_lista_survives_set_change_during_send():
    sockets = realtime.lista_connections
    sockets.add(GrowingSocket(sockets))
    try:
        asyncio.run(realtime.broadcast_lista())
    finally:
        sockets.clear()


def test_signup_is_200_even_if_broadcast_fails(client, db, clock, monkeypatch):
    import app.lista as lista_routes

    async def boom():
        raise RuntimeError("Set changed size during iteration")

    monkeypatch.setattr(lista_routes, "broadcast_lista", boom)
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 10, 1))
    r = signup(client, WED, pid)
    assert r.status_code == 200
    assert [e["player_id"] for e in r.json()["members"]] == [pid]
    clock(datetime(2026, 12, 9, 10, 2))
    assert withdraw(client, WED, pid).status_code == 200



def concurrent_posts(tmp_path, monkeypatch, now, seed, requests, pool_size=2):
    """Fires `requests` ((url, json) pairs) at once at the app on a real file DB with a small pool.

    `seed(session)` fills the DB first; returns the responses and the sessionmaker to inspect the DB.
    """
    import httpx

    engine = create_engine(
        f"sqlite:///{tmp_path / 'burst.db'}", connect_args={"check_same_thread": False},
        pool_size=pool_size, max_overflow=0, pool_timeout=2,
    )
    Base.metadata.create_all(engine)
    Local = sessionmaker(bind=engine)

    def override():
        s = Local()
        try:
            yield s
        finally:
            s.close()

    with Local() as s:
        seed(s)
    monkeypatch.delenv("ADMIN_SENHA", raising=False)
    monkeypatch.setattr("app.services.lista.now_local", lambda: now)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override

    async def burst():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await asyncio.wait_for(asyncio.gather(*[c.post(u, json=j) for u, j in requests]), timeout=20)

    try:
        return asyncio.run(burst()), Local
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        engine.dispose()


def test_signup_burst_does_not_freeze_on_a_small_pool(tmp_path, monkeypatch):
    """The 10:00 race: more simultaneous signups than pooled connections must all get an answer.

    Write routes used to be `async def` doing blocking DB work on the event loop: once the pool ran
    out, the next request blocked the loop waiting for a connection that only finished requests
    (whose cleanup needs the loop) could return, and the server froze.
    """
    def seed(s):
        s.add_all([Player(name=f"Avulso {i}", is_member=False) for i in range(8)])
        s.commit()

    url = f"/api/lista/{WED.isoformat()}/inscrever"
    responses, Local = concurrent_posts(
        tmp_path, monkeypatch, datetime(2026, 12, 9, 10, 0, 1), seed,
        [(url, {"player_id": pid}) for pid in range(1, 9)] * 2,
    )
    assert sorted(r.status_code for r in responses) == [200] * 8 + [409] * 8
    with Local() as s:
        assert len(s.scalars(select(Signup)).all()) == 8


# Session.created_at still uses datetime.utcnow() (pre-existing, see baseline warnings).
@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
def test_simultaneous_start_session_creates_one_active_session(tmp_path, monkeypatch):
    """Two admin taps at once on "Começar a sessão": the write routes run in parallel threads, so
    the "already an active session?" check must not let both through."""
    from app.models import Session as GameSession

    def seed(s):
        s.add(Player(name="Ana", is_member=True))
        s.commit()

    url = f"/api/lista/{WED.isoformat()}/sessao"
    responses, Local = concurrent_posts(
        tmp_path, monkeypatch, datetime(2026, 12, 9, 17, 5), seed, [(url, None)] * 6, pool_size=6,
    )
    assert [r.status_code for r in responses] == [200] * 6
    assert len({r.json()["id"] for r in responses}) == 1
    with Local() as s:
        assert len(s.scalars(select(GameSession)).all()) == 1


def test_list_players_without_score(client, db):
    ana = add_player(db, "Ana")
    add_player(db, "Bia", active=False)
    db.get(Player, ana).score = 77
    db.commit()
    r = client.get("/api/lista/jogadores")
    assert r.status_code == 200
    assert r.json() == [{"id": ana, "name": "Ana", "gender": "X", "is_member": True}]
    assert all("score" not in p for p in r.json())


def test_staff_flag_admin_toggle_and_list(client, db, clock, monkeypatch):
    pid = add_player(db, "Mauro", is_member=False)
    clock(datetime(2026, 12, 9, 11, 0))
    assert signup(client, WED, pid).status_code == 200
    r = client.post(f"/api/players/{pid}/funcionario", json={"staff": True})
    assert r.status_code == 200 and r.json() == {"id": pid, "staff": True}
    data = client.get(f"/api/lista/{WED.isoformat()}").json()
    assert [(e["player_id"], e["staff"]) for e in data["others"]] == [(pid, True)]
    assert any(p["id"] == pid and p["staff"] for p in client.get("/api/players").json())
    monkeypatch.setenv("ADMIN_SENHA", "x")
    assert client.post(f"/api/players/{pid}/funcionario", json={"staff": False}).status_code == 401


def test_saturday_list_opens_friday_10h_and_closes_12h30(client, db, clock):
    ana, bia = add_player(db, "Ana"), add_player(db, "Bia")
    clock(datetime(2026, 12, 11, 9, 59))
    r = signup(client, SAT, ana)
    assert r.status_code == 400 and r.json()["detail"] == "A lista abre sex 11/12 às 10:00"
    assert signup(client, date(2026, 12, 11), ana).json()["detail"] == "Sem jogo neste dia"
    clock(datetime(2026, 12, 11, 10, 0))
    assert signup(client, SAT, ana).status_code == 200
    body = client.get("/api/lista").json()
    assert body["day"] == "2026-12-12" and body["game_at"] == "2026-12-12T14:00:00"
    assert body["closes_at"] == "2026-12-12T12:30:00" and body["withdraw_until"] == "2026-12-12T13:00:00"
    clock(datetime(2026, 12, 12, 12, 30))
    assert client.get(f"/api/lista/{SAT.isoformat()}").json()["closed"] is True
    from app.models import Session as GameSession  # a sessão do sábado abre sozinha depois das 12:30
    client.get("/api/sessions/active")
    assert [s.game_date for s in db.query(GameSession)] == [SAT]
    clock(datetime(2026, 12, 12, 13, 0))
    assert withdraw(client, SAT, ana).status_code == 200  # sem ADMIN_SENHA todos são admin
    clock(datetime(2026, 12, 12, 14, 0))
    assert signup(client, SAT, bia).json()["detail"] == "A lista deste jogo já foi encerrada"
