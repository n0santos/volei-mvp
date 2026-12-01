from datetime import date

from fastapi.responses import RedirectResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import partida_page, torneio_page
from app.models import Tournament


def make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def add_tournament(db, active):
    db.add(Tournament(name="Torneio", start_date=date(2026, 11, 27), end_date=date(2026, 11, 29), active=active))
    db.commit()


def test_pages_redirect_home_without_an_active_tournament():
    db = make_db()
    add_tournament(db, active=False)
    for response in (torneio_page(db), partida_page(1, db)):
        assert isinstance(response, RedirectResponse)
        assert response.headers["location"] == "/"


def test_pages_render_while_a_tournament_is_active():
    db = make_db()
    add_tournament(db, active=True)
    assert "<html" in torneio_page(db).lower()
    assert "<html" in partida_page(1, db).lower()
