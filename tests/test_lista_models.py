from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import Player, Signup


def test_add_missing_columns_adds_is_member_and_game_date(tmp_path, monkeypatch):
    old_engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with old_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE players (id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL)")
        conn.exec_driver_sql("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL)")
    monkeypatch.setattr(database, "engine", old_engine)

    database.add_missing_columns()

    with old_engine.connect() as conn:
        players = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(players)")}
        sessions = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(sessions)")}
    assert "is_member" in players
    assert "staff" in players
    assert "game_date" in sessions


def test_unique_active_signup_per_player_and_day():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    p = Player(name="Ana")
    db.add(p)
    db.commit()
    day = date(2026, 12, 9)
    now = datetime(2026, 12, 7, 10, 0)

    first = Signup(game_date=day, player_id=p.id, member=True, created_at=now)
    db.add(first)
    db.commit()

    db.add(Signup(game_date=day, player_id=p.id, member=True, created_at=now))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    first = db.get(Signup, first.id)
    first.withdrawn_at = now
    db.commit()
    db.add(Signup(game_date=day, player_id=p.id, member=True, created_at=now))
    db.commit()
