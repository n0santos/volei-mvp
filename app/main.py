import json
import random
from collections import Counter
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, delete, func
from sqlalchemy.orm import Session as DBSession

from .database import Base, engine, get_db, SessionLocal, add_missing_columns
from .models import Player, Session as GameSession, Attendance, Match, MatchPlayer, Event, Tournament, Team, TeamPlayer
from .schemas import PlayerCreate, SessionCreate, GenerateRequest, AttendanceUpdate, SubstituteRequest, SwapRequest, FinishRequest
from .services.selection import select_players, eligible_players, BLOCK_AFTER, SHARE_WEIGHT
from .services.versus import opponent_average, best_split, side_gap
from .services.teams import balance_teams, effective_score
from .services.fairness import history
from .services.export import history_rows, history_csv
from .tournament import router as tournament_router
from .tournament_matches import router as tournament_matches_router
from .arbitro import router as arbitro_router, referee_guard
from .admin import router as admin_router, is_admin, player_out, without_scores, require_admin
from .tournament_awards import router as tournament_awards_router
from .realtime import connections, broadcast
from .lista import router as lista_router, cancelled_days, end_past_sessions, ensure_today_session, push
from .session_ops import open_session
from .services import lista as lista_service
from .services.lista import is_game_day

TEAM_SIZE = 6  # players per side

Base.metadata.create_all(bind=engine)
add_missing_columns()

app = FastAPI(title="Vôlei MVP")
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
app.include_router(tournament_router)
app.include_router(tournament_matches_router)
app.include_router(arbitro_router)
app.include_router(admin_router)
app.include_router(tournament_awards_router)
app.include_router(lista_router)  # before /ws/{session_id}, which would also match /ws/lista
app.middleware("http")(referee_guard)


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    # The Cloudflare Tunnel in front of this app caches /static/* at the edge
    # by file extension regardless of a deploy - a CSS/JS fix can go live on
    # the container and still be served stale for a while. no-cache (not
    # no-store) still lets Cloudflare/the browser revalidate via ETag, so a
    # deploy is reflected on the next request instead of waiting out a TTL.
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/__health")
def health():
    return {"status": "ok"}


def get_session(db, session_id):
    s = db.get(GameSession, session_id)
    if not s:
        raise HTTPException(404, "Sessão não encontrada")
    return s


def event(db, session_id, typ, player_id=None, match_id=None, payload=None):
    db.add(Event(
        session_id=session_id,
        type=typ,
        player_id=player_id,
        match_id=match_id,
        payload=json.dumps(payload or {}, ensure_ascii=False),
    ))


@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "templates" / "index.html").read_text()


def has_active_tournament(db):
    return db.execute(select(Tournament.id).where(Tournament.active == True).limit(1)).first() is not None


# With no active tournament the tournament pages are switched off: they send
# people back to the sessions page. Reactivating a tournament brings them back.
@app.get("/torneio", response_class=HTMLResponse)
def torneio_page(db: DBSession = Depends(get_db)):
    if not has_active_tournament(db):
        return RedirectResponse("/", status_code=307)
    return (Path(__file__).parent / "templates" / "torneio.html").read_text()


@app.get("/torneio/partidas/{match_id}", response_class=HTMLResponse)
def partida_page(match_id: int, db: DBSession = Depends(get_db)):
    if not has_active_tournament(db):
        return RedirectResponse("/", status_code=307)
    return (Path(__file__).parent / "templates" / "partida.html").read_text()


@app.get("/api/players")
def players(request: Request, db: DBSession = Depends(get_db)):
    ps = db.execute(select(Player).where(Player.active == True).order_by(Player.name)).scalars().all()
    return [player_out(p, request) for p in ps]


@app.post("/api/players")
def create_player(data: PlayerCreate, request: Request, db: DBSession = Depends(get_db)):
    name = data.name.strip()
    if not name:
        raise HTTPException(400, "Nome obrigatório")
    exists = db.execute(select(Player).where(Player.name == name)).scalar_one_or_none()
    if exists:
        raise HTTPException(409, "Jogador já cadastrado")
    p = Player(name=name, score=data.score, gender=data.gender.upper())
    db.add(p)
    db.commit()
    db.refresh(p)
    return player_out(p, request)


@app.patch("/api/players/{player_id}")
def update_player(player_id: int, data: PlayerCreate, request: Request, db: DBSession = Depends(get_db)):
    p = db.get(Player, player_id)
    if not p:
        raise HTTPException(404, "Jogador não encontrado")
    p.name = data.name.strip()
    if is_admin(request):
        # Only the admin sees scores, so only the admin changes them: anyone else editing a
        # name would otherwise overwrite the score with the form's default.
        p.score = data.score
    p.gender = data.gender.upper()
    db.commit()
    return player_out(p, request)


@app.post("/api/sessions")
async def create_session(data: SessionCreate, db: DBSession = Depends(get_db)):
    today = lista_service.now_local().date()
    s = open_session(
        db, data.name, data.player_ids,
        game_date=today if is_game_day(today, cancelled_days(db)) else None,
        opponents=data.opponents, team_affinity=data.team_affinity,
    )
    await broadcast(s.id)
    return {"id": s.id}


@app.get("/api/sessions/active")
def active_session(db: DBSession = Depends(get_db)):
    # On a game day after 17:00 the first look at the session screen opens tonight's session
    # from the closed list (see lista.ensure_today_session).
    now = lista_service.now_local()
    end_past_sessions(db, now)  # from midnight after its game day, the screen shows the next game
    created = ensure_today_session(db, now)
    if created is not None:
        push(now.date(), created)
    s = db.execute(
        select(GameSession).where(GameSession.active == True).order_by(GameSession.id.desc())
    ).scalar_one_or_none()
    return {"id": s.id, "name": s.name} if s else None


# The export carries every player's score: admin only.
@app.get("/api/sessions/{session_id}/history.csv", dependencies=[Depends(require_admin)])
def session_history(session_id: int, db: DBSession = Depends(get_db)):
    s = get_session(db, session_id)
    rows = history_rows(db, s.name, session_id)
    return Response(
        history_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="historico-sessao-{session_id}.csv"'},
    )


@app.get("/api/sessions/{session_id}")
def session_state(session_id: int, db: DBSession = Depends(get_db), request: Request = None):
    show_scores = request is None or is_admin(request)  # None: called in-process, not over HTTP
    s = get_session(db, session_id)
    attendance = db.execute(
        select(Attendance, Player)
        .join(Player, Player.id == Attendance.player_id)
        .where(Attendance.session_id == session_id)
        .order_by(Attendance.arrival_order.nullslast(), Player.name)
    ).all()

    hist = history(db, session_id)
    players_data = []
    for a, p in attendance:
        h = hist[p.id]
        players_data.append({
            "id": p.id,
            "name": p.name,
            **({"score": p.score} if show_scores else {}),
            "gender": p.gender,
            "status": a.status,
            "arrival_order": a.arrival_order,
            "matches": h["matches"],
            "minutes": round(h["minutes"], 1),
            "outside_streak": h["outside_streak"],
            "playing_streak": h["playing_streak"],
        })

    matches = db.execute(
        select(Match).where(Match.session_id == session_id).order_by(Match.number.desc())
    ).scalars().all()

    # The open match, if any - not just the latest one, so a match that blocks
    # the next draft is never hidden from the screen.
    open_match = next((m for m in matches if m.status in ("proposed", "running")), None)
    current = None
    if open_match:
        m = open_match
        mps = db.execute(
            select(MatchPlayer, Player)
            .join(Player, Player.id == MatchPlayer.player_id)
            .where(MatchPlayer.match_id == m.id)
        ).all()
        current = {
            "id": m.id,
            "number": m.number,
            "status": m.status,
            "opponent": m.opponent,
            "started_at": m.started_at.isoformat() if m.started_at else None,
            "teams": {"A": [], "B": []},
        }
        for mp, p in mps:
            if mp.role == "released":
                continue  # a fill-in the opponent no longer needs
            current["teams"][mp.team].append({
                "id": p.id,
                "name": p.name,
                **({"score": p.score} if show_scores else {}),
                "gender": p.gender,
                "role": mp.role,
                "exited": mp.exited_at is not None,
            })
        if m.opponent and show_scores:
            opp_avg = opponent_average(db, m.opponent)
            if opp_avg is not None:
                fill = [p for mp, p in mps if mp.team == "B" and mp.role != "released"]
                ours = [p for mp, p in mps if mp.team == "A"]
                # same maths as the draft: the rest of their side plays at the roster average
                current["balance"] = {
                    "ours_avg": sum(effective_score(p) for p in ours) / TEAM_SIZE,
                    "opponent_avg": (opp_avg * (TEAM_SIZE - len(fill)) + sum(effective_score(p) for p in fill)) / TEAM_SIZE,
                }

    return {
        "session": {
            "id": s.id, "name": s.name,
            "opponents": json.loads(s.opponents) if s.opponents else [],
            "team_affinity": bool(s.team_affinity),
            "next_opponent": next_opponent(db, s.id, json.loads(s.opponents)) if s.opponents else None,
        },
        "players": players_data,
        "current_match": current,
        "match_count": len(matches),
    }


@app.patch("/api/sessions/{session_id}/attendance/{player_id}")
async def attendance(session_id: int, player_id: int, data: AttendanceUpdate, db: DBSession = Depends(get_db)):
    get_session(db, session_id)
    a = db.execute(
        select(Attendance).where(
            Attendance.session_id == session_id,
            Attendance.player_id == player_id
        )
    ).scalar_one_or_none()
    if not a:
        # Allow adding a player outside the pre-list.
        if not db.get(Player, player_id):
            raise HTTPException(404, "Jogador não encontrado")
        a = Attendance(session_id=session_id, player_id=player_id)
        db.add(a)

    status = data.status
    if status not in {"expected", "arrived", "absent", "left"}:
        raise HTTPException(400, "Status inválido")

    a.status = status
    if status == "expected":
        # "Expected" means not here yet, so a check-in marked by mistake has to
        # be undone - otherwise the wrong arrival time keeps defining both the
        # opening line-up and the presence window fairness.history() works from.
        a.arrived_at = None
        a.arrival_order = None
    if status == "arrived" and a.arrived_at is None:
        max_order = db.execute(
            select(Attendance.arrival_order)
            .where(Attendance.session_id == session_id)
        ).scalars().all()
        a.arrival_order = max([x for x in max_order if x is not None], default=0) + 1
        a.arrived_at = datetime.utcnow()
    # Only meaningful while the player is actually gone: a left_at left behind
    # after they check in again puts every later match outside their presence
    # window, freezing both streaks at zero so selection never stops picking them.
    a.left_at = datetime.utcnow() if status == "left" else None

    event(db, session_id, f"attendance_{status}", player_id)
    db.commit()
    await broadcast(session_id)
    return {"ok": True}


@app.post("/api/sessions/{session_id}/add-player")
async def add_player_to_session(session_id: int, data: PlayerCreate, db: DBSession = Depends(get_db), request: Request = None):
    get_session(db, session_id)
    name = data.name.strip()
    # Match by name case-insensitively so a mid-session typo in capitalization
    # (e.g. "Maria Souza" vs. the roster's "Maria souza") doesn't spawn a
    # duplicate Player with default score/gender instead of reusing the real one.
    p = db.execute(
        select(Player).where(func.lower(Player.name) == func.lower(name))
    ).scalar_one_or_none()
    if not p:
        p = Player(name=name, score=data.score, gender=data.gender.upper())
        db.add(p)
        db.flush()
    existing = db.execute(
        select(Attendance).where(
            Attendance.session_id == session_id,
            Attendance.player_id == p.id
        )
    ).scalar_one_or_none()
    if not existing:
        db.add(Attendance(session_id=session_id, player_id=p.id, status="expected"))
    db.commit()
    await broadcast(session_id)
    # May be an existing player: no score unless admin. None: called in-process, not over HTTP.
    return p if request is None else player_out(p, request)


def next_opponent(db: DBSession, session_id: int, opponents: list[str]):
    """The opponent after the one of the latest match, in the session's order."""
    last = db.execute(
        select(Match.opponent).where(Match.session_id == session_id).order_by(Match.number.desc()).limit(1)
    ).scalar_one_or_none()
    if last in opponents:
        return opponents[(opponents.index(last) + 1) % len(opponents)]
    return opponents[0]


@app.post("/api/sessions/{session_id}/generate")
async def generate_match(session_id: int, db: DBSession = Depends(get_db), data: GenerateRequest | None = None):
    session = get_session(db, session_id)
    data = data or GenerateRequest()
    # Only one proposed/running match at a time.
    current = db.execute(
        select(Match).where(
            Match.session_id == session_id,
            Match.status.in_(["proposed", "running"])
        )
    ).scalar_one_or_none()
    if current:
        raise HTTPException(409, "Já existe uma partida aberta")

    opponents = json.loads(session.opponents) if session.opponents else []
    opponent = None
    missing = 0
    if opponents:
        opponent = data.opponent or next_opponent(db, session_id, opponents)
        if opponent not in opponents:
            raise HTTPException(400, "Adversário desconhecido nesta sessão")
        if not 0 <= data.missing < TEAM_SIZE:
            raise HTTPException(400, f"Faltam entre 0 e {TEAM_SIZE - 1} jogadores na equipe")
        missing = data.missing
    # Against a team the app drafts our side (6, no balancing) plus whoever the
    # team is short of, so both sides are full.
    # Who plays is decided by turns alone; the opponent's average only breaks ties.
    opponent_avg = opponent_average(db, opponent) if opponent else None
    balance = (lambda squad: side_gap(squad, missing, opponent_avg)) if opponent_avg is not None else None
    chosen = select_players(db, session_id, TEAM_SIZE + missing if opponents else 12, balance=balance)
    if len(chosen) < 2:
        raise HTTPException(400, "É preciso ter pelo menos 2 jogadores presentes")

    last_num = db.execute(
        select(Match.number).where(Match.session_id == session_id)
    ).scalars().all()
    number = max(last_num, default=0) + 1

    if opponents:
        m = Match(session_id=session_id, number=number, status="proposed", opponent=opponent)
        db.add(m)
        db.flush()
        # Who fills in for the team: the split closest in average to the opponent
        # (a draw among equals); with no known roster, plain luck.
        if opponent_avg is not None:
            ours, fill_ins, gap = best_split(chosen, missing, opponent_avg)
        else:
            random.shuffle(chosen)
            ours, fill_ins, gap = chosen[:TEAM_SIZE], chosen[TEAM_SIZE:], None
        for p in ours:
            db.add(MatchPlayer(match_id=m.id, player_id=p.id, team="A", role="starter"))
        for p in fill_ins:
            db.add(MatchPlayer(match_id=m.id, player_id=p.id, team="B", role="starter"))
        event(db, session_id, "match_generated", match_id=m.id, payload={
            "opponent": opponent, "missing": missing, "opponent_avg": opponent_avg, "gap": gap,
        })
        db.commit()
        await broadcast(session_id)
        return {"match_id": m.id}

    a, b, diff = balance_teams(chosen, tournament_groups(db) if session.team_affinity else {})

    m = Match(session_id=session_id, number=number, status="proposed")
    db.add(m)
    db.flush()

    for p in a:
        db.add(MatchPlayer(match_id=m.id, player_id=p.id, team="A", role="starter"))
    for p in b:
        db.add(MatchPlayer(match_id=m.id, player_id=p.id, team="B", role="starter"))

    event(db, session_id, "match_generated", match_id=m.id, payload={
        "team_a_score": sum(p.score for p in a),
        "team_b_score": sum(p.score for p in b),
        "difference": diff,
    })
    db.commit()
    await broadcast(session_id)
    return {"match_id": m.id}


def tournament_groups(db):
    """{player_id: team id} for the active tournament; {} when there is none."""
    rows = db.execute(
        select(TeamPlayer.player_id, TeamPlayer.team_id)
        .join(Team, Team.id == TeamPlayer.team_id)
        .join(Tournament, Tournament.id == Team.tournament_id)
        .where(Tournament.active == True)
    ).all()
    return {pid: tid for pid, tid in rows}


@app.post("/api/matches/{match_id}/start")
async def start_match(match_id: int, db: DBSession = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        raise HTTPException(404, "Partida não encontrada")
    if m.status != "proposed":
        # A stale screen or a double tap must never reopen a finished match.
        raise HTTPException(409, f"A partida {m.number} já {'terminou' if m.status == 'finished' else 'começou'}")
    now = datetime.utcnow()
    m.status = "running"
    m.started_at = now
    for mp in db.execute(select(MatchPlayer).where(MatchPlayer.match_id == m.id)).scalars():
        mp.entered_at = now
    event(db, m.session_id, "match_started", match_id=m.id)
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.post("/api/matches/{match_id}/exit/{player_id}")
async def exit_player(match_id: int, player_id: int, db: DBSession = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m or m.status != "running":
        raise HTTPException(400, "Partida não está em andamento")
    mp = db.execute(
        select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.player_id == player_id
        )
    ).scalar_one_or_none()
    if not mp:
        raise HTTPException(404, "Jogador não está na partida")
    mp.exited_at = datetime.utcnow()
    event(db, m.session_id, "player_left_match", player_id, match_id)
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.post("/api/matches/{match_id}/release/{player_id}")
async def release_fill_in(match_id: int, player_id: int, db: DBSession = Depends(get_db)):
    """The opponent's own player showed up: let one of the people drafted to fill
    in for the team go, without calling a replacement. Not a match played for them
    (the draft counts only starters of a finished match), so they keep their turn."""
    m = db.get(Match, match_id)
    if not m or not m.opponent:
        raise HTTPException(400, "Só vale para partida contra uma equipe")
    if m.status == "finished":
        raise HTTPException(400, "A partida já terminou")
    mp = db.execute(
        select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.player_id == player_id,
            MatchPlayer.team == "B",
            MatchPlayer.exited_at.is_(None),
        )
    ).scalar_one_or_none()
    if not mp:
        raise HTTPException(404, "Esse jogador não está completando a equipe")

    if m.status == "proposed":
        db.delete(mp)  # never took the court
    else:
        mp.role = "released"
        mp.exited_at = datetime.utcnow()
    event(db, m.session_id, "fill_in_released", player_id, match_id)
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.get("/api/matches/{match_id}/substitutes")
def substitutes(match_id: int, db: DBSession = Depends(get_db), out_player_id: int | None = None, request: Request = None):
    m = db.get(Match, match_id)
    if not m:
        raise HTTPException(404, "Partida não encontrada")
    found = substitute_candidates(db, m, out_player_id)[:8]
    return found if request is None else without_scores(found, request)


def substitute_candidates(db: DBSession, m: Match, out_player_id: int | None = None):
    current = {
        mp.player_id for mp in db.execute(
            select(MatchPlayer).where(MatchPlayer.match_id == m.id)
        ).scalars()
    }

    candidates = []
    resting = []
    hist = history(db, m.session_id)
    for a, p in eligible_players(db, m.session_id):
        if p.id in current:
            continue
        h = hist[p.id]
        # Substitution score: prioritize waiting, then whoever has been skipped most.
        cost = h["playing_streak"] * 100 + h["share"] * SHARE_WEIGHT - h["outside_streak"] * 500
        entry = {
            "id": p.id,
            "name": p.name,
            "score": p.score,
            "outside_streak": h["outside_streak"],
            "playing_streak": h["playing_streak"],
            "matches": h["matches"],
            "cost": cost,
        }
        # Walking on would be a third match in a row, which the group rules out.
        (resting if h["playing_streak"] >= BLOCK_AFTER else candidates).append(entry)

    # Mid-match the alternative is playing a man short, so an emergency can
    # override the bench. Before the start it's only an emergency when the one
    # going out has left: a voluntary swap never buys anyone a third in a row.
    if not candidates and (m.status == "running" or has_left(db, m.session_id, out_player_id)):
        candidates = resting

    return sorted(candidates, key=lambda x: x["cost"])


def has_left(db: DBSession, session_id: int, player_id: int | None):
    if player_id is None:
        return False
    a = db.execute(
        select(Attendance).where(
            Attendance.session_id == session_id,
            Attendance.player_id == player_id,
        )
    ).scalar_one_or_none()
    return a is not None and a.status != "arrived"


@app.post("/api/matches/{match_id}/substitute")
async def substitute(match_id: int, data: SubstituteRequest, db: DBSession = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m or m.status != "running":
        raise HTTPException(400, "Partida não está em andamento")

    rows = db.execute(
        select(MatchPlayer).where(MatchPlayer.match_id == match_id)
    ).scalars().all()

    # A team whose replacement already walked on is back to full, so the next
    # substitute belongs to the other one - otherwise two people leaving before
    # anyone comes back would both be replaced on the same side.
    team_size = Counter(mp.team for mp in rows if mp.role == "starter")
    on_court = Counter(mp.team for mp in rows if mp.exited_at is None)
    vacancies = sorted(
        (mp for mp in rows if mp.exited_at is not None),
        key=lambda mp: mp.exited_at,
        reverse=True,
    )
    mp_exit = next(
        (mp for mp in vacancies if on_court[mp.team] < team_size[mp.team]), None
    )
    if not mp_exit:
        raise HTTPException(400, "Nenhuma vaga de substituição registrada")
    player = db.get(Player, data.player_id)
    if not player:
        raise HTTPException(404, "Jogador não encontrado")

    existing = db.execute(
        select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.player_id == data.player_id
        )
    ).scalar_one_or_none()
    if existing and existing.exited_at is None:
        raise HTTPException(400, "Jogador já está em quadra")

    now = datetime.utcnow()
    new_mp = MatchPlayer(
        match_id=match_id,
        player_id=data.player_id,
        team=mp_exit.team,
        role="substitute",
        entered_at=now,
    )
    db.add(new_mp)
    event(db, m.session_id, "player_substituted", data.player_id, match_id, {
        "replaced_player_id": mp_exit.player_id,
        "team": mp_exit.team,
    })
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.post("/api/matches/{match_id}/swap")
async def swap_player(match_id: int, data: SwapRequest, db: DBSession = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m or m.status != "proposed":
        raise HTTPException(400, "Só dá para trocar antes da partida começar")

    slot = db.execute(
        select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.player_id == data.out_player_id,
        )
    ).scalar_one_or_none()
    if not slot:
        raise HTTPException(404, "Jogador não está na partida")

    taken = db.execute(
        select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.player_id == data.in_player_id,
        )
    ).scalar_one_or_none()
    if taken:
        raise HTTPException(400, "Jogador já está na partida")

    present = db.execute(
        select(Attendance).where(
            Attendance.session_id == m.session_id,
            Attendance.player_id == data.in_player_id,
            Attendance.status == "arrived",
        )
    ).scalar_one_or_none()
    if not present:
        raise HTTPException(400, "Jogador não está presente")

    allowed = {c["id"] for c in substitute_candidates(db, m, data.out_player_id)}
    if data.in_player_id not in allowed:
        raise HTTPException(400, "Jogador já jogou duas seguidas e está de fora desta")

    slot.player_id = data.in_player_id
    event(db, m.session_id, "player_swapped", data.in_player_id, match_id, {
        "replaced_player_id": data.out_player_id,
        "team": slot.team,
    })
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.post("/api/matches/{match_id}/finish")
async def finish_match(match_id: int, db: DBSession = Depends(get_db), data: FinishRequest | None = None):
    m = db.get(Match, match_id)
    if not m:
        raise HTTPException(404, "Partida não encontrada")
    if m.status != "running":
        raise HTTPException(409, f"A partida {m.number} {'já terminou' if m.status == 'finished' else 'ainda não começou'}")
    now = datetime.utcnow()
    m.status = "finished"
    m.ended_at = now
    if data and data.winner:
        m.winner = data.winner

    for mp in db.execute(select(MatchPlayer).where(MatchPlayer.match_id == m.id)).scalars():
        if mp.entered_at and mp.exited_at is None:
            mp.exited_at = now

    event(db, m.session_id, "match_finished", match_id=m.id, payload={"winner": m.winner})
    db.commit()
    await broadcast(m.session_id)
    return {"ok": True}


@app.post("/api/sessions/{session_id}/reset-current")
async def reset_current(session_id: int, db: DBSession = Depends(get_db)):
    m = db.execute(
        select(Match).where(
            Match.session_id == session_id,
            Match.status.in_(["proposed", "running"])
        )
    ).scalar_one_or_none()
    if m:
        db.execute(delete(MatchPlayer).where(MatchPlayer.match_id == m.id))
        db.delete(m)
        db.commit()
    await broadcast(session_id)
    return {"ok": True}


@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: int):
    await websocket.accept()
    connections.setdefault(session_id, set()).add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        connections.get(session_id, set()).discard(websocket)
