"""Opening a game session, shared by the new-session dialog (main.py) and the attendance list (lista.py).

Kept out of main.py so lista.py can use it without a circular import.
"""
import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from .models import Attendance, Player, Session as GameSession


def open_session(db: DBSession, name: str, player_ids: list[int] | None, game_date: date | None,
                 opponents: list[str] | None = None, team_affinity: bool = False) -> GameSession:
    """Creates and commits the session with its pre-list (`player_ids` None = every active player)."""
    # Only one active session in the MVP.
    for old in db.scalars(select(GameSession).where(GameSession.active == True)):
        old.active = False

    opponents = [o.strip() for o in (opponents or []) if o.strip()]
    s = GameSession(
        name=name,
        opponents=json.dumps(opponents, ensure_ascii=False) if opponents else None,
        team_affinity=bool(team_affinity) and not opponents,
        game_date=game_date,
    )
    db.add(s)
    db.flush()

    if player_ids is not None:
        players = db.scalars(select(Player).where(Player.id.in_(player_ids), Player.active == True)).all()
    else:
        players = db.scalars(select(Player).where(Player.active == True).order_by(Player.name)).all()

    for p in players:
        db.add(Attendance(session_id=s.id, player_id=p.id, status="expected"))

    db.commit()
    return s
