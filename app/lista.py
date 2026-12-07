"""Attendance list API for players: sign up, withdraw, member answer and live refresh."""
import logging
from dataclasses import asdict
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession

from .admin import is_admin, require_admin
from .database import get_db
from .models import Absence, CancelledDay, Player, Signup
from .realtime import broadcast_lista, lista_connections
from .schemas import MemberUpdate, PlayerRef
from .services import lista as lista_service
from .services.lista import (
    CLOSE_TIME, GAME_TIME, OPEN_TIME, WITHDRAW_DEADLINE, ListState, SignupIn,
    at, compute_list, current_game_day, is_game_day, suspension_day,
)

router = APIRouter()
log = logging.getLogger(__name__)

WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
ALREADY_IN = "Você já está na lista"


def cancelled_days(db: DBSession) -> set[date]:
    return set(db.scalars(select(CancelledDay.game_date)))


def suspended_day_for(db: DBSession, player_id: int, cancelled: set[date]) -> set[date]:
    absences = db.scalars(select(Absence).where(Absence.player_id == player_id))
    return {suspension_day(a.game_date, a.confirmed_at, cancelled) for a in absences}


def suspended_ids(db: DBSession, day: date, cancelled: set[date]) -> set[int]:
    absences = db.scalars(select(Absence).where(Absence.game_date < day))
    return {a.player_id for a in absences if suspension_day(a.game_date, a.confirmed_at, cancelled) == day}


def day_state(db: DBSession, day: date, now: datetime) -> ListState:
    return _day_state(db, day, now, suspended_ids(db, day, cancelled_days(db)))


def _day_state(db: DBSession, day: date, now: datetime, suspended: set[int]) -> ListState:
    signups = db.scalars(select(Signup).where(Signup.game_date == day)).all()
    return compute_list([
        SignupIn(s.player_id, s.player.name, s.member, s.created_at, s.withdrawn_at, seq=s.id)
        for s in signups if s.player_id not in suspended
    ], day, now)


def active_signup(db: DBSession, day: date, player_id: int) -> Signup | None:
    return db.scalars(select(Signup).where(
        Signup.game_date == day, Signup.player_id == player_id, Signup.withdrawn_at.is_(None),
    )).first()


async def after_list_change(db: DBSession, day: date) -> None:
    # Runs after the commit: a failure here must not turn a saved signup into an error response.
    try:
        await broadcast_lista()
    except Exception:
        log.exception("Falha ao avisar as páginas da lista (%s)", day)


def list_payload(db: DBSession, day: date, now: datetime, request: Request) -> dict:
    cancelled = cancelled_days(db)
    suspended = suspended_ids(db, day, cancelled)
    state = _day_state(db, day, now, suspended)
    return {
        "day": day.isoformat(),
        "weekday_label": f"{WEEKDAYS[day.weekday()]} {day:%d/%m}",
        "opens_at": at(day, OPEN_TIME).isoformat(),
        "closes_at": at(day, CLOSE_TIME).isoformat(),
        "withdraw_until": at(day, WITHDRAW_DEADLINE).isoformat(),
        "game_at": at(day, GAME_TIME).isoformat(),
        "now": now.isoformat(timespec="seconds"),
        "cancelled": day in cancelled,
        "members": [asdict(e) for e in state.members],
        "others": [asdict(e) for e in state.others],
        "closed": state.closed,
        "suspended_ids": sorted(suspended),
        "admin": is_admin(request),
        "server_now": now.isoformat(timespec="microseconds"),
    }


@router.get("/api/lista")
def get_current_list(request: Request, db: DBSession = Depends(get_db)):
    now = lista_service.now_local()
    return list_payload(db, current_game_day(now, cancelled_days(db)), now, request)


@router.get("/api/lista/{data}")
def get_list(data: date, request: Request, db: DBSession = Depends(get_db)):
    return list_payload(db, data, lista_service.now_local(), request)


@router.post("/api/lista/{data}/inscrever")
async def sign_up(data: date, req: PlayerRef, request: Request, db: DBSession = Depends(get_db)):
    now = lista_service.now_local()  # first: the 10:00 race is decided by receive time
    player = db.get(Player, req.player_id)
    if not player or not player.active:
        raise HTTPException(404, "Jogador não encontrado")
    cancelled = cancelled_days(db)
    if not is_game_day(data, cancelled):
        raise HTTPException(400, "Sem jogo neste dia")
    if now < at(data, OPEN_TIME):
        raise HTTPException(400, "A lista abre às 10:00")
    if now >= at(data, GAME_TIME):
        raise HTTPException(400, "A lista deste jogo já foi encerrada")
    if player.is_member is None:
        raise HTTPException(400, "Responda se é sócio(a)")
    if data in suspended_day_for(db, player.id, cancelled):
        raise HTTPException(403, "Você está suspenso(a) neste jogo")
    if active_signup(db, data, player.id):
        raise HTTPException(409, ALREADY_IN)
    db.add(Signup(game_date=data, player_id=player.id, member=player.is_member, created_at=now))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, ALREADY_IN)
    await after_list_change(db, data)
    return list_payload(db, data, now, request)


@router.post("/api/lista/{data}/desistir")
async def withdraw(data: date, req: PlayerRef, request: Request, db: DBSession = Depends(get_db)):
    signup = active_signup(db, data, req.player_id)
    if not signup:
        raise HTTPException(404, "Você não está na lista")
    now = lista_service.now_local()
    if now >= at(data, WITHDRAW_DEADLINE) and not is_admin(request):
        if req.player_id in day_state(db, data, now).confirmed_ids:
            raise HTTPException(403, "Não dá mais para desistir pelo app. Fale com a admin.")
    signup.withdrawn_at = now
    db.commit()
    await after_list_change(db, data)
    return list_payload(db, data, now, request)


@router.post("/api/players/{player_id}/socio")
def set_member(player_id: int, req: MemberUpdate, request: Request, db: DBSession = Depends(get_db)):
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "Jogador não encontrado")
    if player.is_member is not None:
        require_admin(request)
    player.is_member = req.is_member
    db.commit()
    return {"id": player.id, "is_member": player.is_member}


@router.websocket("/ws/lista")
async def lista_ws(websocket: WebSocket):
    await websocket.accept()
    lista_connections.add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        lista_connections.discard(websocket)
