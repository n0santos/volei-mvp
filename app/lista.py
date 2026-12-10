"""Attendance list API for players: sign up, withdraw, member answer and live refresh."""
import logging
import secrets
import threading
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession, selectinload

from .admin import is_admin, require_admin
from .database import get_db
from .models import Absence, Attendance, CancelledDay, Player, Session as GameSession, Signup
from .realtime import broadcast, broadcast_lista, lista_connections
from .schemas import AbsenceUpdate, CancelUpdate, MemberUpdate, PlayerRef, StaffUpdate
from .session_ops import open_session
from .services import lista as lista_service
from .services.lista import (
    GAME_WEEKDAYS, ListState, SignupIn, closes_at, compute_list, current_game_day, game_at, hhmm,
    is_game_day, opens_at, suspension_day, switch_at, withdraw_until,
)

router = APIRouter()
log = logging.getLogger(__name__)

WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
ALREADY_IN = "Você já está na lista"
RECENT_GAME_DAYS = 14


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
    signups = db.scalars(
        select(Signup).where(Signup.game_date == day).options(selectinload(Signup.player))
    ).all()
    return compute_list([
        SignupIn(s.player_id, s.player.name, s.member, s.created_at, s.withdrawn_at, seq=s.id, staff=s.player.staff)
        for s in signups if s.player_id not in suspended
    ], day, now)


def active_signup(db: DBSession, day: date, player_id: int) -> Signup | None:
    return db.scalars(select(Signup).where(
        Signup.game_date == day, Signup.player_id == player_id, Signup.withdrawn_at.is_(None),
    )).first()


def weekday_label(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day:%d/%m}"


def latest_session(db: DBSession, day: date) -> GameSession | None:
    """The session that counts for a game day: the last one created with that game_date."""
    return db.scalars(
        select(GameSession).where(GameSession.game_date == day).order_by(GameSession.id.desc())
    ).first()


def sync_session(db: DBSession, day: date, now: datetime) -> int | None:
    """Brings the pre-list of the day's session in line with the closed list; returns its id if it changed.

    Confirmed players without an Attendance get one as "expected"; players who signed up that day but
    are no longer confirmed lose theirs while still "expected". Anyone without a Signup that day
    ("+ fora da lista") and anyone already marked otherwise is left alone.
    """
    if now < closes_at(day):  # before the list closes nobody is confirmed yet: skip the queries
        return None
    session = latest_session(db, day)
    if session is None:
        return None
    state = day_state(db, day, now)
    if not state.closed:  # before the list closes nobody is confirmed yet
        return None
    signed_up = set(db.scalars(select(Signup.player_id).where(Signup.game_date == day)))
    rows = {a.player_id: a for a in db.scalars(select(Attendance).where(Attendance.session_id == session.id))}
    changed = False
    for pid in sorted(state.confirmed_ids - rows.keys()):
        db.add(Attendance(session_id=session.id, player_id=pid, status="expected"))
        changed = True
    for pid, a in rows.items():
        if a.status == "expected" and pid in signed_up and pid not in state.confirmed_ids:
            db.delete(a)
            changed = True
    if changed:
        db.commit()
    return session.id if changed else None


async def notify(day: date, session_id: int | None = None, payload: dict | None = None) -> None:
    # Called after the commit: a failed push must not turn a saved change into an error response.
    if session_id is not None:
        try:
            await broadcast(session_id)
        except Exception:
            log.exception("Falha ao avisar as páginas da sessão %s", session_id)
    try:
        await broadcast_lista(payload)
    except Exception:
        log.exception("Falha ao avisar as páginas da lista (%s)", day)


# The write routes are plain `def`, so FastAPI runs them in its thread pool: their blocking DB work
# must stay off the event loop. (As `async def`, at 10:00 the pool ran out and a request blocked the
# loop waiting for a connection that only finished requests, whose cleanup runs on the loop, could
# return: the server froze.) In threads they run in parallel, so each one holds WRITE_LOCK from its
# first read to its commit: check-then-act guards (one active session, one "expected" Attendance per
# player) stay atomic, as they were on the loop. The WebSocket push happens after releasing it.
WRITE_LOCK = threading.Lock()

# Revision of the list data, bumped under WRITE_LOCK after each committed list change. Every payload
# carries the revision read before its queries, so its data is at least that new: a page keeps the
# highest one it has seen and drops older payloads that arrive late (pushes are sent outside the lock,
# and the lock is not taken in arrival order). BOOT tells a restarted server apart (revisions restart).
BOOT = secrets.token_hex(4)
_rev = 0


def bump_rev() -> None:
    """Call under WRITE_LOCK, after the commit."""
    global _rev
    _rev += 1


async def arrival_time() -> datetime:
    """The request's timestamp, read on the event loop as soon as the request arrives.

    Read inside the route it would wait for a free thread (and for WRITE_LOCK): in the 10:00 rush a
    request that arrived at 09:59:59.9 could be stamped after 10:00, and the order would skew.
    """
    return lista_service.now_local()


def sync_after_change(db: DBSession, day: date) -> int | None:
    """Runs after the write is committed, under WRITE_LOCK, in its own transaction.

    If the sync fails, the write still stands and the response is still a success; the next list
    change syncs again. Returns the session to notify, if its pre-list changed.
    """
    session_id = None
    try:
        session_id = sync_session(db, day, lista_service.now_local())
    except Exception:
        db.rollback()
        log.exception("Falha ao sincronizar a sessão com a lista (%s)", day)
    db.commit()  # gives the pooled connection back before waiting on the broadcast
    return session_id


def push(day: date, session_id: int | None = None, payload: dict | None = None) -> None:
    """Sends the WebSocket push from a write route (a pool thread), after the commit: the day's list
    itself when given (pages show it without asking), otherwise a "refresh" (pages refetch)."""
    try:
        from_thread.run(notify, day, session_id, payload)
    except Exception:  # a saved change must never become an error response
        log.exception("Falha ao avisar as páginas (%s)", day)


def list_payload(db: DBSession, day: date, now: datetime, request: Request) -> dict:
    return {**day_payload(db, day, now), "admin": is_admin(request)}


def day_payload(db: DBSession, day: date, now: datetime) -> dict:
    """The day's list as every page shows it (the same for everybody: no admin flag)."""
    rev = _rev  # read before the queries: the data is at least this new
    cancelled = cancelled_days(db)
    suspended = suspended_ids(db, day, cancelled)
    state = _day_state(db, day, now, suspended)
    return {
        "day": day.isoformat(),
        "weekday_label": weekday_label(day),
        "opens_at": opens_at(day).isoformat(),
        "closes_at": closes_at(day).isoformat(),
        "withdraw_until": withdraw_until(day).isoformat(),
        "game_at": game_at(day).isoformat(),
        "absences_from": switch_at(day).isoformat(),
        "now": now.isoformat(timespec="seconds"),
        "cancelled": day in cancelled,
        "members": [asdict(e) for e in state.members],
        "others": [asdict(e) for e in state.others],
        "closed": state.closed,
        "suspended_ids": sorted(suspended),
        "server_now": now.isoformat(timespec="microseconds"),
        "rev": rev,
        "boot": BOOT,
    }


def changed_payload(db: DBSession, day: date, now: datetime) -> dict:
    """After a list change, under WRITE_LOCK: a new revision and the day's list as of this change,
    computed once and both pushed to every page and returned to the one who made it."""
    bump_rev()
    return day_payload(db, day, now)


LISTA_PAGE = Path(__file__).parent / "templates" / "lista.html"


@router.get("/lista", response_class=HTMLResponse)
def lista_page():
    return LISTA_PAGE.read_text(encoding="utf-8")


@router.get("/lista/{data}", response_class=HTMLResponse)
def lista_day_page(data: date):
    return LISTA_PAGE.read_text(encoding="utf-8")


@router.get("/api/lista")
def get_current_list(request: Request, db: DBSession = Depends(get_db)):
    now = lista_service.now_local()
    created = ensure_today_session(db, now)
    if created is not None:
        push(now.date(), created)
    return list_payload(db, current_game_day(now, cancelled_days(db)), now, request)


# Registered before /api/lista/{data}, which would otherwise take "jogadores"/"dias" as a date and answer 422.
@router.get("/api/lista/jogadores")
def list_players(db: DBSession = Depends(get_db)):
    """The name search of the public list page: active players without their skill score."""
    players = db.scalars(select(Player).where(Player.active.is_(True)).order_by(Player.name))
    return [{"id": p.id, "name": p.name, "gender": p.gender, "is_member": p.is_member} for p in players]


@router.get("/api/lista/dias", dependencies=[Depends(require_admin)])
def recent_game_days(db: DBSession = Depends(get_db)):
    """The last game days up to today, most recent first, cancelled ones included and flagged."""
    cancelled = cancelled_days(db)
    day = lista_service.now_local().date()
    days = []
    while len(days) < RECENT_GAME_DAYS:
        if day.weekday() in GAME_WEEKDAYS:
            days.append({"day": day.isoformat(), "weekday_label": weekday_label(day), "cancelled": day in cancelled})
        day -= timedelta(days=1)
    return days


@router.get("/api/lista/{data}")
def get_list(data: date, request: Request, db: DBSession = Depends(get_db)):
    return list_payload(db, data, lista_service.now_local(), request)


@router.post("/api/lista/{data}/inscrever")
def sign_up(data: date, req: PlayerRef, request: Request,
            now: datetime = Depends(arrival_time), db: DBSession = Depends(get_db)):
    # `now` first: the 10:00 race is decided by receive time.
    with WRITE_LOCK:
        player = db.get(Player, req.player_id)
        if not player or not player.active:
            raise HTTPException(404, "Jogador não encontrado")
        cancelled = cancelled_days(db)
        if not is_game_day(data, cancelled):
            raise HTTPException(400, "Sem jogo neste dia")
        if now < opens_at(data):
            opening = opens_at(data)
            on_day = "" if opening.date() == data else f"{weekday_label(opening.date())} "
            raise HTTPException(400, f"A lista abre {on_day}às {hhmm(opening)}")
        if now >= game_at(data):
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
        session_id = sync_after_change(db, data)
        payload = changed_payload(db, data, now)
    push(data, session_id, payload)
    return {**payload, "admin": is_admin(request)}


@router.post("/api/lista/{data}/desistir")
def withdraw(data: date, req: PlayerRef, request: Request,
             now: datetime = Depends(arrival_time), db: DBSession = Depends(get_db)):
    with WRITE_LOCK:
        signup = active_signup(db, data, req.player_id)
        if not signup:
            raise HTTPException(404, "Você não está na lista")
        if now >= withdraw_until(data) and not is_admin(request):
            if req.player_id in day_state(db, data, now).confirmed_ids:
                raise HTTPException(403, "Não dá mais para desistir pelo app. Fale com a admin.")
        signup.withdrawn_at = now
        db.commit()
        session_id = sync_after_change(db, data)
        payload = changed_payload(db, data, now)
    push(data, session_id, payload)
    return {**payload, "admin": is_admin(request)}


@router.post("/api/lista/{data}/remover", dependencies=[Depends(require_admin)])
def remove(data: date, req: PlayerRef, request: Request,
           now: datetime = Depends(arrival_time), db: DBSession = Depends(get_db)):
    """The admin takes someone off the list at any time; promotion follows as for a withdrawal."""
    with WRITE_LOCK:
        signup = active_signup(db, data, req.player_id)
        if not signup:
            raise HTTPException(404, "Essa pessoa não está na lista")
        signup.withdrawn_at = now
        db.commit()
        session_id = sync_after_change(db, data)
        payload = changed_payload(db, data, now)
    push(data, session_id, payload)
    return {**payload, "admin": is_admin(request)}


@router.post("/api/lista/{data}/cancelar", dependencies=[Depends(require_admin)])
def set_cancelled(data: date, req: CancelUpdate, db: DBSession = Depends(get_db)):
    with WRITE_LOCK:
        existing = db.get(CancelledDay, data)
        if req.cancelled and not existing:
            db.add(CancelledDay(game_date=data))
        elif not req.cancelled and existing:
            db.delete(existing)
        try:
            db.commit()
        except IntegrityError:  # two taps at once: the other request already cancelled it
            db.rollback()
        bump_rev()
    # Suspensions are computed from the cancelled days, so other days' lists may have changed too.
    push(data)
    return {"day": data.isoformat(), "cancelled": req.cancelled}


def end_past_sessions(db: DBSession, now: datetime) -> None:
    """Ends a game day's session at the following midnight, so the session screen stops showing last
    night's game (and shows the next one instead). Sessions with no game day are left alone."""
    with WRITE_LOCK:
        old = db.scalars(select(GameSession).where(
            GameSession.active.is_(True), GameSession.game_date.is_not(None), GameSession.game_date < now.date(),
        )).all()
        for s in old:
            s.active = False
        if old:
            db.commit()


def ensure_today_session(db: DBSession, now: datetime) -> int | None:
    """Opens tonight's session by itself: on a game day, from the list closing until the switch time,
    the first access to the session screen or the list creates it from the closed list.

    Never touches a day that already has a session (a special one made by hand, or one the admin
    started), so the button stays only as a fallback. Returns the new session's id, or None.
    """
    today = now.date()
    if not (closes_at(today) <= now < switch_at(today)):
        return None
    with WRITE_LOCK:
        cancelled = cancelled_days(db)
        if not is_game_day(today, cancelled) or latest_session(db, today) is not None:
            return None
        state = _day_state(db, today, now, suspended_ids(db, today, cancelled))
        return open_session(db, f"Vôlei {today:%d/%m}", sorted(state.confirmed_ids), game_date=today).id


@router.post("/api/lista/{data}/sessao", dependencies=[Depends(require_admin)])
def start_session(data: date, now: datetime = Depends(arrival_time), db: DBSession = Depends(get_db)):
    with WRITE_LOCK:
        cancelled = cancelled_days(db)
        if not is_game_day(data, cancelled):
            raise HTTPException(400, "Sem jogo neste dia")
        if data != now.date():
            # A past day's page must not replace tonight's session (and its check-ins).
            raise HTTPException(400, "Só dá para começar a sessão de hoje")
        if now < closes_at(data):
            raise HTTPException(400, f"A sessão só pode começar depois que a lista fecha, às {hhmm(closes_at(data))}")
        existing = latest_session(db, data)
        if existing is not None and existing.active:
            # Double tap or a second phone: keep the live session; a new empty one would lose the
            # check-ins and turn everyone into a "Faltaram?" candidate.
            return {"id": existing.id}
        state = _day_state(db, data, now, suspended_ids(db, data, cancelled))
        s = open_session(db, f"Vôlei {data:%d/%m}", sorted(state.confirmed_ids), game_date=data)
        session_id = s.id
    push(data, session_id)
    return {"id": session_id}


def absences_too_early(day: date) -> str:
    return f"As faltas só podem ser marcadas depois do jogo, a partir das {hhmm(switch_at(day))}."


def absences_open(day: date, now: datetime) -> bool:
    """ "Faltaram?" only exists after the game: from the day's switch time (21:00, sábado 16:30) on."""
    return now >= switch_at(day)


def absences_payload(db: DBSession, day: date, now: datetime) -> list[dict]:
    """ "Faltaram?": confirmed players never checked in at the day's session, plus absences already confirmed."""
    if not absences_open(day, now):
        return []
    session = latest_session(db, day)
    if session is None:
        return []
    arrived = set(db.scalars(select(Attendance.player_id).where(
        Attendance.session_id == session.id, Attendance.arrived_at.is_not(None),
    )))
    confirmed = set(db.scalars(select(Absence.player_id).where(Absence.game_date == day)))
    candidates = (day_state(db, day, now).confirmed_ids - arrived) | confirmed
    players = db.scalars(select(Player).where(Player.id.in_(candidates)).order_by(Player.name))
    return [{"player_id": p.id, "name": p.name, "confirmada": p.id in confirmed} for p in players]


@router.get("/api/lista/{data}/faltas", dependencies=[Depends(require_admin)])
def get_absences(data: date, db: DBSession = Depends(get_db)):
    return absences_payload(db, data, lista_service.now_local())


@router.post("/api/lista/{data}/faltas", dependencies=[Depends(require_admin)])
def set_absence(data: date, req: AbsenceUpdate,
                now: datetime = Depends(arrival_time), db: DBSession = Depends(get_db)):
    with WRITE_LOCK:
        if not db.get(Player, req.player_id):
            raise HTTPException(404, "Jogador não encontrado")
        if not is_game_day(data, cancelled_days(db)) or data > now.date():
            raise HTTPException(400, "Só dá para marcar falta num dia de jogo que já aconteceu")
        if not absences_open(data, now):
            raise HTTPException(400, absences_too_early(data))
        absence = db.scalars(select(Absence).where(
            Absence.player_id == req.player_id, Absence.game_date == data,
        )).first()
        if req.faltou and not absence:
            absence = Absence(player_id=req.player_id, game_date=data, confirmed_at=now)
            db.add(absence)
        elif not req.faltou and absence:
            db.delete(absence)
        elif absence is None:  # un-confirming an absence that was never confirmed
            return absences_payload(db, data, now)
        affected = suspension_day(data, absence.confirmed_at, cancelled_days(db))
        try:
            db.commit()
        except IntegrityError:  # two taps at once: the other request already confirmed it
            db.rollback()
        bump_rev()
        # The suspension day's list gains or loses this player's signup.
        session_id = sync_after_change(db, affected)
    push(affected, session_id)
    return absences_payload(db, data, now)


@router.post("/api/players/{player_id}/socio")
def set_member(player_id: int, req: MemberUpdate, request: Request, db: DBSession = Depends(get_db)):
    with WRITE_LOCK:
        player = db.get(Player, player_id)
        if not player:
            raise HTTPException(404, "Jogador não encontrado")
        if player.is_member is not None:
            require_admin(request)
        player.is_member = req.is_member
        db.commit()
        return {"id": player.id, "is_member": player.is_member}


@router.post("/api/players/{player_id}/funcionario", dependencies=[Depends(require_admin)])
def set_staff(player_id: int, req: StaffUpdate, db: DBSession = Depends(get_db)):
    """Lido na hora (não fica guardado na inscrição): mudar a etiqueta já refaz a lista do dia."""
    with WRITE_LOCK:
        player = db.get(Player, player_id)
        if not player:
            raise HTTPException(404, "Jogador não encontrado")
        player.staff = req.staff
        db.commit()
        now = lista_service.now_local()
        day = current_game_day(now, cancelled_days(db))
        session_id = sync_after_change(db, day)
        payload = changed_payload(db, day, now)
    push(day, session_id, payload)
    return {"id": player_id, "staff": req.staff}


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
