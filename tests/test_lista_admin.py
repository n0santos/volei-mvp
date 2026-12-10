import warnings
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import realtime
from app.database import Base, get_db
from app.main import app
from app.models import Absence, Attendance, CancelledDay, Player, Session as GameSession, Signup

with warnings.catch_warnings():
    # Starlette 1.x warns on import that its TestClient's httpx backend is deprecated (httpx2 not installed).
    warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
    from fastapi.testclient import TestClient

# Session.created_at and the check-in route still use datetime.utcnow() (pre-existing, see baseline warnings).
pytestmark = pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")

MON = date(2026, 12, 7)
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


def add_player(db, name, is_member=True):
    p = Player(name=name, is_member=is_member)
    db.add(p)
    db.commit()
    return p.id


def url(day, action=""):
    return f"/api/lista/{day.isoformat()}" + (f"/{action}" if action else "")


def signup(client, day, player_id):
    return client.post(url(day, "inscrever"), json={"player_id": player_id})


def withdraw(client, day, player_id):
    return client.post(url(day, "desistir"), json={"player_id": player_id})


def sign_up_all(client, clock, day, ids):
    for i, pid in enumerate(ids):
        clock(datetime.combine(day, datetime.min.time()).replace(hour=10, minute=i + 1))
        assert signup(client, day, pid).status_code == 200


def start_session(client, clock, day, at=None):
    clock(at or datetime.combine(day, datetime.min.time()).replace(hour=17, minute=5))
    r = client.post(url(day, "sessao"))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def expected_ids(db, session_id):
    db.expire_all()
    return set(db.scalars(select(Attendance.player_id).where(
        Attendance.session_id == session_id, Attendance.status == "expected",
    )))


def mark(client, session_id, player_id, status):
    r = client.patch(f"/api/sessions/{session_id}/attendance/{player_id}", json={"status": status})
    assert r.status_code == 200


def set_absence(client, day, player_id, faltou=True):
    return client.post(url(day, "faltas"), json={"player_id": player_id, "faltou": faltou})


def test_admin_routes_need_admin(client, db, clock, monkeypatch):
    monkeypatch.setenv("ADMIN_SENHA", "x")
    pid = add_player(db, "Ana")
    clock(datetime(2026, 12, 9, 17, 5))
    assert client.post(url(WED, "cancelar"), json={"cancelled": True}).status_code == 401
    assert client.post(url(WED, "sessao")).status_code == 401
    assert set_absence(client, WED, pid).status_code == 401
    assert client.post(url(WED, "remover"), json={"player_id": pid}).status_code == 401
    assert client.get(url(WED, "faltas")).status_code == 401
    assert client.get("/api/lista/dias").status_code == 401
    db.expire_all()
    assert db.query(CancelledDay).count() == 0
    assert db.query(GameSession).count() == 0
    assert db.query(Absence).count() == 0


def test_start_session_uses_confirmed_list(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia", "Cris", "Duda")]
    sign_up_all(client, clock, WED, ids)
    clock(datetime(2026, 12, 9, 11, 0))
    assert withdraw(client, WED, ids[3]).status_code == 200

    clock(datetime(2026, 12, 9, 16, 59))
    r = client.post(url(WED, "sessao"))
    assert r.status_code == 400

    sid = start_session(client, clock, WED)
    s = db.get(GameSession, sid)
    assert s.game_date == WED
    assert s.name == "Vôlei 09/12"
    assert s.active is True
    assert expected_ids(db, sid) == set(ids[:3])
    assert db.query(Attendance).filter_by(session_id=sid).count() == 3


def test_start_session_deactivates_other_sessions(client, db, clock):
    old = client.post("/api/sessions", json={"name": "Antiga", "player_ids": []}).json()["id"]
    sid = start_session(client, clock, WED)
    db.expire_all()
    assert db.get(GameSession, old).active is False
    assert db.get(GameSession, sid).active is True


def test_promotion_after_session_syncs_attendance(client, db, clock):
    # 13 não sócios: 12 confirmados, o 13º fica na espera.
    ids = [add_player(db, f"Avulso {i:02d}", is_member=False) for i in range(13)]
    sign_up_all(client, clock, WED, ids)
    sid = start_session(client, clock, WED)
    assert expected_ids(db, sid) == set(ids[:12])

    walk_in = add_player(db, "Zé de fora")
    mark(client, sid, walk_in, "expected")  # "+ fora da lista": sem inscrição

    clock(datetime(2026, 12, 9, 17, 10))
    assert withdraw(client, WED, ids[0]).status_code == 200
    assert expected_ids(db, sid) == set(ids[1:13]) | {walk_in}


def test_sync_never_removes_who_already_arrived(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, WED, ids)
    sid = start_session(client, clock, WED)
    mark(client, sid, ids[0], "arrived")

    clock(datetime(2026, 12, 9, 18, 0))
    for pid in ids:
        assert client.post(url(WED, "remover"), json={"player_id": pid}).status_code == 200
    db.expire_all()
    rows = {a.player_id: a.status for a in db.scalars(select(Attendance).where(Attendance.session_id == sid))}
    assert rows == {ids[0]: "arrived"}


def test_admin_removes_confirmed_after_1730_and_next_is_promoted(client, db, clock):
    ids = [add_player(db, f"Avulso {i:02d}", is_member=False) for i in range(13)]
    sign_up_all(client, clock, WED, ids)
    clock(datetime(2026, 12, 9, 17, 45))
    r = client.post(url(WED, "remover"), json={"player_id": ids[0]})
    assert r.status_code == 200
    others = r.json()["others"]
    assert ids[0] not in [e["player_id"] for e in others]
    assert [e["label"] for e in others] == ["confirmado"] * 12
    db.expire_all()
    assert db.scalars(select(Signup).where(Signup.player_id == ids[0])).one().withdrawn_at == datetime(2026, 12, 9, 17, 45)

    assert client.post(url(WED, "remover"), json={"player_id": ids[0]}).status_code == 404


def test_absences_list_only_confirmed_not_arrived(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia", "Cris")]
    sign_up_all(client, clock, MON, ids)
    sid = start_session(client, clock, MON)
    mark(client, sid, ids[0], "arrived")
    mark(client, sid, ids[1], "arrived")
    mark(client, sid, ids[1], "left")
    walk_in = add_player(db, "Zé de fora")
    mark(client, sid, walk_in, "expected")

    clock(datetime(2026, 12, 7, 21, 0))
    r = client.get(url(MON, "faltas"))
    assert r.status_code == 200
    assert r.json() == [{"player_id": ids[2], "name": "Cris", "confirmada": False}]


def test_absences_use_latest_session_of_the_day(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, MON, ids)
    first = start_session(client, clock, MON)
    mark(client, first, ids[0], "arrived")
    # A second session that same day, opened through the normal dialog, replaces the first one.
    clock(datetime(2026, 12, 7, 18, 0))
    second = client.post("/api/sessions", json={"name": "Outra", "player_ids": ids}).json()["id"]
    assert second != first
    mark(client, second, ids[1], "arrived")

    clock(datetime(2026, 12, 7, 21, 0))
    assert [f["player_id"] for f in client.get(url(MON, "faltas")).json()] == [ids[0]]


def test_absences_empty_without_session(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, MON, ids)
    clock(datetime(2026, 12, 7, 21, 0))
    r = client.get(url(MON, "faltas"))
    assert r.status_code == 200
    assert r.json() == []


def test_confirming_absence_suspends_next_open_game_and_undo_clears(client, db, clock):
    ana, bia = add_player(db, "Ana"), add_player(db, "Bia")
    sign_up_all(client, clock, MON, [ana])
    start_session(client, clock, MON)

    # Confirmada com a lista de quarta já fechada: a suspensão vai para sábado.
    clock(datetime(2026, 12, 9, 17, 30))
    assert set_absence(client, MON, ana).status_code == 200
    absence = db.scalars(select(Absence)).one()
    assert absence.game_date == MON and absence.confirmed_at == datetime(2026, 12, 9, 17, 30)
    assert client.get(url(MON, "faltas")).json() == [{"player_id": ana, "name": "Ana", "confirmada": True}]
    assert client.get(url(WED)).json()["suspended_ids"] == []
    assert client.get(url(SAT)).json()["suspended_ids"] == [ana]

    assert set_absence(client, MON, ana, faltou=False).status_code == 200
    db.expire_all()
    assert db.query(Absence).count() == 0
    assert client.get(url(SAT)).json()["suspended_ids"] == []
    assert client.get(url(MON, "faltas")).json() == [{"player_id": ana, "name": "Ana", "confirmada": False}]

    assert set_absence(client, MON, 999).status_code == 404
    assert bia  # Bia nunca se inscreveu: não aparece nas faltas
    assert [f["player_id"] for f in client.get(url(MON, "faltas")).json()] == [ana]


def test_confirmed_absence_drops_signup_on_suspension_day(client, db, clock):
    ana, bia = add_player(db, "Ana"), add_player(db, "Bia")
    sign_up_all(client, clock, MON, [ana])
    start_session(client, clock, MON)
    sign_up_all(client, clock, WED, [ana, bia])

    clock(datetime(2026, 12, 9, 11, 0))  # confirmada tarde, antes de a lista de quarta fechar
    assert set_absence(client, MON, ana).status_code == 200
    body = client.get(url(WED)).json()
    assert [e["player_id"] for e in body["members"]] == [bia]
    assert body["suspended_ids"] == [ana]

    assert set_absence(client, MON, ana, faltou=False).status_code == 200
    assert [e["player_id"] for e in client.get(url(WED)).json()["members"]] == [ana, bia]


def test_cancelling_day_moves_suspension(client, db, clock):
    ana = add_player(db, "Ana")
    clock(datetime(2026, 12, 7, 22, 0))
    assert set_absence(client, MON, ana).status_code == 200
    assert client.get(url(WED)).json()["suspended_ids"] == [ana]

    r = client.post(url(WED, "cancelar"), json={"cancelled": True})
    assert r.status_code == 200
    assert client.get(url(WED)).json()["cancelled"] is True
    assert client.get(url(WED)).json()["suspended_ids"] == []
    assert client.get(url(SAT)).json()["suspended_ids"] == [ana]
    assert client.post(url(WED, "cancelar"), json={"cancelled": True}).status_code == 200  # idempotente

    assert client.post(url(WED, "cancelar"), json={"cancelled": False}).status_code == 200
    assert client.get(url(WED)).json()["cancelled"] is False
    assert client.get(url(WED)).json()["suspended_ids"] == [ana]
    assert client.get(url(SAT)).json()["suspended_ids"] == []


def test_normal_session_gets_game_date_on_game_day(client, db, clock):
    clock(datetime(2026, 12, 9, 18, 0))
    sid = client.post("/api/sessions", json={"name": "Quarta", "player_ids": []}).json()["id"]
    assert db.get(GameSession, sid).game_date == WED

    clock(datetime(2026, 12, 10, 18, 0))  # quinta: sem jogo
    sid = client.post("/api/sessions", json={"name": "Quinta", "player_ids": []}).json()["id"]
    assert db.get(GameSession, sid).game_date is None

    db.add(CancelledDay(game_date=SAT))
    db.commit()
    clock(datetime(2026, 12, 12, 13, 0))
    sid = client.post("/api/sessions", json={"name": "Sábado", "player_ids": []}).json()["id"]
    assert db.get(GameSession, sid).game_date is None


def test_game_days_last_14(client, db, clock):
    db.add(CancelledDay(game_date=date(2026, 12, 2)))
    db.commit()
    clock(datetime(2026, 12, 9, 8, 0))
    r = client.get("/api/lista/dias")
    assert r.status_code == 200
    days = r.json()
    assert len(days) == 14
    assert days[0] == {"day": "2026-12-09", "weekday_label": "qua 09/12", "cancelled": False}
    assert days[1]["day"] == "2026-12-07"
    assert days[-1]["day"] == "2026-11-09"
    assert {d["day"] for d in days if d["cancelled"]} == {"2026-12-02"}

    clock(datetime(2026, 12, 10, 8, 0))  # quinta: o mais recente é quarta
    assert client.get("/api/lista/dias").json()[0]["day"] == "2026-12-09"


def test_withdraw_is_200_even_if_session_sync_fails(client, db, clock, monkeypatch):
    import app.lista as lista_routes

    def boom(db, day, now):
        raise RuntimeError("sync quebrou")

    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, WED, ids)
    start_session(client, clock, WED)
    monkeypatch.setattr(lista_routes, "sync_session", boom)
    clock(datetime(2026, 12, 9, 17, 10))
    r = withdraw(client, WED, ids[0])
    assert r.status_code == 200
    assert [e["player_id"] for e in r.json()["members"]] == [ids[1]]


class RecordingSocket:
    def __init__(self):
        self.sent = []

    async def send_json(self, data):
        self.sent.append(data)


def test_session_pages_get_refresh_when_sync_changes_prelist(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, WED, ids)
    sid = start_session(client, clock, WED)
    page = RecordingSocket()
    realtime.connections[sid] = {page}
    try:
        clock(datetime(2026, 12, 9, 17, 10))
        assert withdraw(client, WED, ids[0]).status_code == 200
        assert page.sent == [{"type": "refresh"}]
        assert expected_ids(db, sid) == {ids[1]}

        page.sent.clear()
        clock(datetime(2026, 12, 9, 17, 15))
        late = add_player(db, "Cris", is_member=False)
        assert signup(client, WED, late).status_code == 200  # há vaga: entra confirmada e na pré-lista
        assert page.sent == [{"type": "refresh"}]
        assert expected_ids(db, sid) == {ids[1], late}
    finally:
        realtime.connections.pop(sid, None)


def test_start_session_twice_returns_the_same_session(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, MON, ids)
    sid = start_session(client, clock, MON)
    mark(client, sid, ids[0], "arrived")

    again = start_session(client, clock, MON, at=datetime(2026, 12, 7, 18, 40))
    assert again == sid
    db.expire_all()
    assert db.query(GameSession).count() == 1
    assert db.get(GameSession, sid).active is True
    arrived = db.scalars(select(Attendance).where(Attendance.player_id == ids[0])).one()
    assert arrived.status == "arrived" and arrived.arrived_at is not None

    clock(datetime(2026, 12, 7, 21, 0))
    assert [f["player_id"] for f in client.get(url(MON, "faltas")).json()] == [ids[1]]


def test_start_session_only_for_today(client, db, clock):
    ana = add_player(db, "Ana")
    sign_up_all(client, clock, MON, [ana])
    tonight = start_session(client, clock, WED)

    clock(datetime(2026, 12, 9, 17, 10))
    r = client.post(url(MON, "sessao"))  # /lista/<segunda passada> aberta na quarta
    assert r.status_code == 400
    assert client.post(url(SAT, "sessao")).status_code == 400
    db.expire_all()
    assert db.query(GameSession).count() == 1
    assert db.get(GameSession, tonight).active is True


def test_absence_only_for_past_or_today_game_days(client, db, clock):
    ana = add_player(db, "Ana")
    db.add(CancelledDay(game_date=date(2026, 12, 4)))
    db.commit()
    clock(datetime(2026, 12, 9, 21, 0))
    assert set_absence(client, SAT, ana).status_code == 400  # depois de hoje
    assert set_absence(client, date(2026, 12, 8), ana).status_code == 400  # terça: sem jogo
    assert set_absence(client, date(2026, 12, 4), ana).status_code == 400  # sexta cancelada
    db.expire_all()
    assert db.query(Absence).count() == 0
    assert set_absence(client, WED, ana).status_code == 200  # hoje
    assert set_absence(client, MON, ana).status_code == 200


def test_absences_only_after_the_game(client, db, clock):
    ana = add_player(db, "Ana")
    sign_up_all(client, clock, MON, [ana])
    start_session(client, clock, MON)

    clock(datetime(2026, 12, 7, 17, 10))  # lista fechada, jogo ainda não aconteceu
    assert client.get(url(MON, "faltas")).json() == []
    r = set_absence(client, MON, ana)
    assert r.status_code == 400
    assert r.json()["detail"] == "As faltas só podem ser marcadas depois do jogo, a partir das 21:00."
    db.expire_all()
    assert db.query(Absence).count() == 0

    clock(datetime(2026, 12, 7, 21, 0))
    assert client.get(url(MON, "faltas")).json() == [{"player_id": ana, "name": "Ana", "confirmada": False}]
    assert set_absence(client, MON, ana).status_code == 200
    db.expire_all()
    assert db.query(Absence).count() == 1


def test_list_payload_says_when_absences_open(client, db, clock):
    clock(datetime(2026, 12, 7, 12, 0))
    assert client.get(url(MON)).json()["absences_from"] == "2026-12-07T21:00:00"


# --- Sessão automática: num dia de jogo, das 17:00 às 21:00, o primeiro acesso cria a sessão com a lista.

def sessions_of(db, day):
    db.expire_all()
    return db.query(GameSession).filter_by(game_date=day).all()


def test_auto_session_created_on_first_access_after_close(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia", "Cris")]
    sign_up_all(client, clock, WED, ids)

    clock(datetime(2026, 12, 9, 16, 59))
    assert client.get("/api/sessions/active").json() is None
    assert sessions_of(db, WED) == []

    clock(datetime(2026, 12, 9, 17, 0))
    active = client.get("/api/sessions/active").json()
    (s,) = sessions_of(db, WED)
    assert active == {"id": s.id, "name": "Vôlei 09/12"}
    assert s.active is True
    assert expected_ids(db, s.id) == set(ids)


def test_auto_session_also_from_list_page_and_only_once(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, WED, ids)
    clock(datetime(2026, 12, 9, 18, 0))
    assert client.get("/api/lista").status_code == 200
    assert client.get("/api/lista").status_code == 200
    client.get("/api/sessions/active")
    assert len(sessions_of(db, WED)) == 1


def test_auto_session_keeps_a_session_already_made_for_the_day(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana", "Bia")]
    sign_up_all(client, clock, WED, ids)
    clock(datetime(2026, 12, 9, 15, 0))
    special = client.post("/api/sessions", json={"name": "Contra equipe", "player_ids": [], "opponents": ["X"]}).json()["id"]
    clock(datetime(2026, 12, 9, 18, 0))
    assert client.get("/api/sessions/active").json()["id"] == special
    assert [s.id for s in sessions_of(db, WED)] == [special]


def test_no_auto_session_outside_window_or_on_non_game_days(client, db, clock):
    ids = [add_player(db, n) for n in ("Ana",)]
    sign_up_all(client, clock, WED, ids)
    clock(datetime(2026, 12, 9, 21, 0))
    client.get("/api/sessions/active")
    assert sessions_of(db, WED) == []
    clock(datetime(2026, 12, 8, 18, 0))  # terça
    client.get("/api/sessions/active")
    assert db.query(GameSession).count() == 0
    db.add(CancelledDay(game_date=SAT))
    db.commit()
    clock(datetime(2026, 12, 12, 13, 0))
    client.get("/api/sessions/active")
    assert db.query(GameSession).count() == 0


@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
def test_game_day_session_ends_at_midnight(client, db, clock):
    wed = start_session(client, clock, WED)
    clock(datetime(2026, 12, 9, 23, 59))
    assert client.get("/api/sessions/active").json()["id"] == wed
    clock(datetime(2026, 12, 10, 0, 0))
    assert client.get("/api/sessions/active").json() is None
    db.expire_all()
    assert db.get(GameSession, wed).active is False

    # Sessão sem dia de jogo (criada à mão numa quinta) fica até alguém criar outra.
    clock(datetime(2026, 12, 10, 19, 0))
    thu = client.post("/api/sessions", json={"name": "Quinta", "player_ids": []}).json()["id"]
    clock(datetime(2026, 12, 11, 9, 0))
    assert client.get("/api/sessions/active").json()["id"] == thu
