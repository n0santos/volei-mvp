# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Vôlei MVP: a local session manager for pickup volleyball nights (Portuguese UI/docs). Tracks a pre-list of players, check-in by arrival order, fair rotation into matches, score-balanced teams, and in-match substitutions, with real-time sync across devices on the same Wi-Fi via WebSocket. The night-of-game screens have no auth and assume a trusted network. The attendance list page (`/lista`) is the exception: it is meant to be online all day, open to anyone who picks a name, with admin actions behind one shared password (`ADMIN_SENHA`; unset = everyone is admin) — see README.md "Limitações deliberadas do MVP" for the full list of intentional non-goals.

## Commands

```bash
# setup
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# run (serves on all interfaces so phones on the same Wi-Fi can connect)
uvicorn app.main:app --host 0.0.0.0 --port 8000

# tests
pytest
pytest tests/test_teams.py::test_name   # single test
```

There is no lint/format tooling configured in pyproject.toml.

## Architecture

FastAPI monolith, server-rendered single page (`app/templates/index.html` + `app/static/app.js`) that polls state through a REST API and gets invalidated by a WebSocket "refresh" push (`/ws/{session_id}`) — the client refetches full state on that signal rather than receiving deltas. `app/main.py` holds the session/match/player routes; the other features have their own `APIRouter`s included by `main.py`: `app/lista.py` (attendance list), `app/admin.py` (admin login), `app/tournament*.py` (tournaments) and `app/arbitro.py` (referee).

Persistence is SQLite (`volei.db`) via SQLAlchemy ORM (`app/models.py`), one `get_db()` session per request.

Domain model: `Player` (persistent, with a `score` skill rating and `gender`) → `Session` (one night; only one can be `active` at a time — creating a new session deactivates the rest) → `Attendance` (per-session per-player status: `expected`/`arrived`/`absent`/`left`, plus arrival order) → `Match` (`proposed`/`running`/`finished`, only one non-finished match per session allowed at a time) → `MatchPlayer` (a player's stint in a match: team, `starter`/`substitute` role, entered/exited timestamps). `Event` is an append-only audit log of everything that happens, written alongside each state change but not currently read back by the app.

The core logic lives in `app/services/`, deliberately split from persistence and skill score:

- `fairness.py` (`history()`) — derives per-player stats for the current session from `MatchPlayer`/`Match` rows: total matches, minutes played, and *consecutive* outside/playing streaks (computed by walking finished match numbers backward per player). This is the shared input to both selection and substitution ranking — always recomputed from event/match data, never stored.
- `selection.py` (`select_players()`) — picks who plays the next match from `arrived` players. Ranks by a priority score that heavily rewards wait streak and penalizes recent playing streak, then brute-forces over `combinations()` of a small candidate pool (top N+6) to find the lowest-cost subset, honoring a hard-ish rule that anyone with `outside_streak >= 2` must be included when mathematically possible. This is O(C(n+6, n)) — fine for pool sizes in this MVP's range, but don't grow the pool window without reconsidering the approach.
- Winner tap: `Match.winner` (`A`/`B`, optional) is recorded when a match is finished (`POST /api/matches/{id}/finish` with `{"winner": ...}`; no body = no winner) and logged in the `match_finished` event. It is **analysis-only** — nothing in selection or team balancing reads it, on purpose (a few matches per night are too noisy to steer rotation). The old "ranking do dia" panel and `ranking.py` were removed on 2026-09-17 as too much flow for too little value; don't bring the panel back. `add_missing_columns()` in `database.py` ALTERs the column into existing DBs since `create_all()` won't.
- `teams.py` (`balance_teams()`) — splits a chosen set of players into two teams by brute-forcing all bipartitions (`combinations()` again) to minimize score-sum difference plus a gender-balance penalty. Same combinatorial-blowup caveat applies.
  - Optional **tournament-team affinity** (`Session.team_affinity`, chosen in the new-session dialog, 6×6 only, off by default; `add_missing_columns()` ALTERs it into old DBs): `balance_teams(players, groups)` adds `AFFINITY_WEIGHT` (10) per tournament-teammate pair split across sides and drops splits whose score gap exceeds `AFFINITY_MAX_DIFF` (20) unless nothing is closer. Groups come from the active tournament's `TeamPlayer` rows (`tournament_groups()` in `main.py`). It only changes how the already-chosen players are split — `selection.py` and the playing-time fairness are untouched. Validated on the 2026-11-04 session: ~90% of teammate pairs together vs ~45% by chance, mean score gap ~5.

Key invariants enforced in `main.py` rather than at the DB layer: only one active `Session`; only one `proposed`/`running` `Match` per session; substitution (`/api/matches/{id}/substitute`) fills the most recently vacated slot (last `MatchPlayer` with `exited_at` set) rather than a specified one.

**Attendance list (`/lista`)** — players sign up for the Mon/Wed 18:30 and Sat 14:00 game (Saturday replaced Friday on 2026-12-12; per-weekday times in `SCHEDULES`, Saturday's list opens Friday 10:00 — use `opens_at()`/`closes_at()`/`withdraw_until()`/`game_at()`/`switch_at()`, never fixed times) on `app/templates/lista.html` + `app/static/lista.js`. `services/lista.py` is pure (no DB): the calendar (game days, open/close/withdraw times, cancelled days) and `compute_list`, which **replays** signups/withdrawals in time order and applies the closing rules; the final list is never stored, always recomputed. Slots are allocated per *queue* (`_queue`: member or `Player.staff`), display is per `member`: a staff player (club employee, admin-only tag) shows among non-members but takes a member-queue slot and never counts toward the 8–12 non-member cap. `staff` is read live from `Player` (not snapshotted in `Signup` like `member`), so toggling it re-runs the day's list. All times are naive São Paulo local time from `now_local()` only (never `datetime.now()`/UTC; the client compares server timestamps with its own offset, never the phone's time zone). `app/lista.py` holds the routes: every write takes `WRITE_LOCK` (a `threading.Lock`, so it assumes a **single uvicorn worker**), the `arrival_time` dependency stamps the arrival time in the event loop before the request waits for a thread (signup order = arrival order), `ensure_today_session` opens tonight's session by itself on the first `/api/sessions/active` or `/api/lista` call on a game day between the list closing and `switch_at()` when that day has no session yet (lazy, no scheduler) — and `end_past_sessions`, on the same `/api/sessions/active` call, deactivates a game day's session from the following midnight (sessions without `game_date` are left alone), so the session screen shows a "Próximo jogo" panel (built from `/api/lista`: countdown to the list opening/closing, link to `/lista`) until the next session is born at the list closing — and after each change `sync_after_change` keeps the day's active `Session` pre-list in line (promoted players become `expected`, removed non-arrived ones leave). `app/admin.py` is the shared-password admin login (cookie `admin`, separate from the referee login in `arbitro.py`); routes opt in with `Depends(require_admin)`, and `is_admin()` is true for everyone when `ADMIN_SENHA` is unset. `app/realtime.py` holds the WebSocket registries and the "refresh" push for both the session (`/ws/{id}`) and the list (`/ws/lista`).

**Skill scores are admin-only.** `admin.player_out`/`without_scores` and the `show_scores` checks in `session_state`, `substitutes`, `add_player_to_session` and `tournament_state` leave `score` out unless `is_admin(request)`; a non-admin `PATCH /api/players/{id}` keeps the stored score; `history.csv` requires admin. The routes take `request: Request = None` so tests can still call them in-process (None = trusted, scores shown). The main screen hides team totals when scores are missing. Never add a public response that carries `score`.

Fairness explicitly separates **skill score** (used only to balance team strength) from **playing-time fairness** (used only to decide who plays next) — don't conflate the two when touching selection logic.
