"""Skill scores only reach the admin: the night screens are open to the whole group."""
import warnings
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Player, Team, TeamPlayer, Tournament

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")
    from fastapi.testclient import TestClient

pytestmark = pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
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
    monkeypatch.setenv("ADMIN_SENHA", "segredo")
    return TestClient(app)


def login(client):
    assert client.post("/api/admin/login", json={"senha": "segredo"}).status_code == 200


def night_with_a_match(client, db):
    ids = []
    for i in range(14):
        p = Player(name=f"Pessoa {i:02d}", score=50 + i, gender="F" if i % 2 else "M")
        db.add(p)
        db.commit()
        ids.append(p.id)
    sid = client.post("/api/sessions", json={"name": "Noite", "player_ids": ids}).json()["id"]
    for pid in ids:
        assert client.patch(f"/api/sessions/{sid}/attendance/{pid}", json={"status": "arrived"}).status_code == 200
    assert client.post(f"/api/sessions/{sid}/generate").status_code == 200
    return sid


def scores_in(obj):
    if isinstance(obj, dict):
        return ("score" in obj) or any(scores_in(v) for v in obj.values())
    if isinstance(obj, list):
        return any(scores_in(v) for v in obj)
    return False


def test_players_list_has_no_scores_unless_admin(client, db):
    db.add(Player(name="Ana", score=88))
    db.commit()
    (p,) = client.get("/api/players").json()
    assert p["name"] == "Ana" and "score" not in p
    login(client)
    assert client.get("/api/players").json()[0]["score"] == 88


def test_session_screen_and_substitutes_have_no_scores_unless_admin(client, db):
    sid = night_with_a_match(client, db)
    state = client.get(f"/api/sessions/{sid}").json()
    assert state["current_match"]["teams"]["A"]
    assert not scores_in(state)
    match_id = state["current_match"]["id"]
    subs = client.get(f"/api/matches/{match_id}/substitutes").json()
    assert subs and not scores_in(subs)

    login(client)
    state = client.get(f"/api/sessions/{sid}").json()
    assert all("score" in p for p in state["players"])
    assert all("score" in p for p in state["current_match"]["teams"]["A"])
    assert all("score" in s for s in client.get(f"/api/matches/{match_id}/substitutes").json())


def test_history_export_is_admin_only(client, db):
    sid = night_with_a_match(client, db)
    assert client.get(f"/api/sessions/{sid}/history.csv").status_code == 401
    login(client)
    assert client.get(f"/api/sessions/{sid}/history.csv").status_code == 200


def test_editing_a_player_without_login_keeps_the_score(client, db):
    p = Player(name="Bia", score=81, gender="F")
    db.add(p)
    db.commit()
    r = client.patch(f"/api/players/{p.id}", json={"name": "Bia S.", "gender": "F"})
    assert r.status_code == 200 and "score" not in r.json()
    db.refresh(p)
    assert (p.name, p.score) == ("Bia S.", 81)
    login(client)
    client.patch(f"/api/players/{p.id}", json={"name": "Bia S.", "score": 77, "gender": "F"})
    db.refresh(p)
    assert p.score == 77


def test_new_player_answer_has_no_score_unless_admin(client):
    r = client.post("/api/players", json={"name": "Nova", "score": 60, "gender": "F"})
    assert r.status_code == 200 and "score" not in r.json()


def test_tournament_rosters_have_no_scores_unless_admin(client, db):
    t = Tournament(name="Verão", start_date=date(2026, 11, 27), end_date=date(2026, 11, 29))
    p = Player(name="Cris", score=90)
    db.add_all([t, p])
    db.commit()
    team = Team(tournament_id=t.id, code="A")
    db.add(team)
    db.commit()
    db.add(TeamPlayer(team_id=team.id, player_id=p.id))
    db.commit()
    state = client.get(f"/api/tournaments/{t.id}").json()
    assert state["teams"][0]["players"][0]["name"] == "Cris"
    assert not scores_in(state)
    login(client)
    assert client.get(f"/api/tournaments/{t.id}").json()["teams"][0]["players"][0]["score"] == 90


def test_adding_an_existing_player_to_the_night_does_not_reveal_the_score(client, db):
    db.add(Player(name="Duda", score=93, gender="F"))
    db.commit()
    sid = client.post("/api/sessions", json={"name": "Noite", "player_ids": []}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/add-player", json={"name": "duda", "gender": "F"})
    assert r.status_code == 200 and r.json()["name"] == "Duda" and "score" not in r.json()
