"""Calendário da lista de presença: dias de jogo e janelas. Funções puras, sem DB."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")
GAME_WEEKDAYS = (0, 2, 4)  # seg, qua, sex
GAME_TIME = time(18, 30)
OPEN_TIME = time(10, 0)
CLOSE_TIME = time(17, 0)
WITHDRAW_DEADLINE = time(17, 30)
SWITCH_TIME = time(21, 0)
MAX_TOTAL = 24
MEMBER_PRIORITY = 16
NONMEMBER_MIN = 8
NONMEMBER_MAX = 12


def now_local() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


def is_game_day(d: date, cancelled: set[date]) -> bool:
    return d.weekday() in GAME_WEEKDAYS and d not in cancelled


def next_game_day(after: date, cancelled: set[date]) -> date:
    d = after + timedelta(days=1)
    while not is_game_day(d, cancelled):
        d += timedelta(days=1)
    return d


def current_game_day(now: datetime, cancelled: set[date]) -> date:
    if is_game_day(now.date(), cancelled) and now.time() < SWITCH_TIME:
        return now.date()
    return next_game_day(now.date(), cancelled)


def at(d: date, t: time) -> datetime:
    return datetime.combine(d, t)


def suspension_day(missed: date, confirmed_at: datetime, cancelled: set[date]) -> date:
    d = next_game_day(missed, cancelled)
    while at(d, CLOSE_TIME) <= confirmed_at:
        d = next_game_day(d, cancelled)
    return d
