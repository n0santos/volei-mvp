"""Lista de presença: calendário dos dias de jogo, janelas e cálculo das vagas. Funções puras, sem DB."""
from dataclasses import dataclass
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


@dataclass(frozen=True)
class SignupIn:
    player_id: int
    name: str
    member: bool
    created_at: datetime
    withdrawn_at: datetime | None = None
    seq: int = 0  # Signup.id: desempate quando created_at é igual


@dataclass
class Entry:
    player_id: int
    name: str
    member: bool
    position: int
    label: str
    wait_position: int | None


@dataclass
class ListState:
    members: list[Entry]
    others: list[Entry]
    closed: bool
    confirmed_ids: set[int]


def _order(s: SignupIn) -> tuple[datetime, int]:
    return (s.created_at, s.seq)


def _open_label(member: bool, position: int) -> str:
    if member:
        return "garantido" if position <= MEMBER_PRIORITY else "espera"
    if position <= NONMEMBER_MIN:
        return "garantido"
    if position <= NONMEMBER_MAX:
        return "aguarda sobra"
    return "espera"


def _entries(signups: list[SignupIn], label) -> list[Entry]:
    return [Entry(s.player_id, s.name, s.member, i, *label(s, i)) for i, s in enumerate(signups, 1)]


def compute_list(signups: list[SignupIn], day: date, now: datetime) -> ListState:
    """Recalcula a lista do dia a partir das inscrições, em ordem de (created_at, seq)."""
    ordered = sorted(signups, key=_order)
    close = at(day, CLOSE_TIME)

    if now < close:
        active = [s for s in ordered if s.created_at <= now and (s.withdrawn_at is None or s.withdrawn_at > now)]
        def open_label(s: SignupIn, i: int) -> tuple[str, None]:
            return (_open_label(s.member, i), None)

        return ListState(
            members=_entries([s for s in active if s.member], open_label),
            others=_entries([s for s in active if not s.member], open_label),
            closed=False,
            confirmed_ids=set(),
        )

    base = [s for s in ordered if s.created_at <= close and (s.withdrawn_at is None or s.withdrawn_at > close)]
    S = [s for s in base if s.member]
    N = [s for s in base if not s.member]
    n = min(len(N), NONMEMBER_MAX, MAX_TOTAL - min(len(S), MEMBER_PRIORITY))
    s_count = min(len(S), MAX_TOTAL - n)
    confirmed = {True: S[:s_count], False: N[:n]}
    waiting = {True: S[s_count:], False: N[n:]}

    def fits(member: bool) -> bool:
        total = len(confirmed[True]) + len(confirmed[False])
        return total < MAX_TOTAL and (member or len(confirmed[False]) < NONMEMBER_MAX)

    # Eventos depois do fechamento, ordenados por (horário, seq, tipo): no mesmo instante decide o seq
    # entre inscrições diferentes; o tipo (entrada 0, saída 1) só desempata eventos da mesma inscrição.
    events = [(s.created_at, s.seq, 0, s) for s in ordered if close < s.created_at <= now]
    events += [(s.withdrawn_at, s.seq, 1, s) for s in ordered
               if s.withdrawn_at is not None and close < s.withdrawn_at <= now]
    events.sort(key=lambda e: e[:3])

    for _, _, kind, s in events:
        own = s.member
        if kind == 0:
            (confirmed if fits(own) else waiting)[own].append(s)
        elif s in confirmed[own]:
            confirmed[own].remove(s)
            for side in (own, not own):
                if waiting[side] and fits(side):
                    confirmed[side].append(waiting[side].pop(0))
                    break
        elif s in waiting[own]:
            waiting[own].remove(s)

    def closed_entries(member: bool) -> list[Entry]:
        conf, wait = confirmed[member], waiting[member]
        return _entries(conf + wait, lambda s, i: ("confirmado", None) if i <= len(conf) else ("espera", i - len(conf)))

    return ListState(
        members=closed_entries(True),
        others=closed_entries(False),
        closed=True,
        confirmed_ids={s.player_id for s in confirmed[True] + confirmed[False]},
    )
