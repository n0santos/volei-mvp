"""Lista de presença: calendário dos dias de jogo, janelas e cálculo das vagas. Funções puras, sem DB."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")


@dataclass(frozen=True)
class Schedule:
    """Horários da lista de um dia de jogo. A lista abre `open_days_before` dias antes, às `open`;
    `switch` é a virada: a página passa para o próximo jogo e as faltas podem ser marcadas."""
    open: time
    close: time
    withdraw: time
    game: time
    switch: time
    open_days_before: int = 0


WEEKNIGHT = Schedule(open=time(10, 0), close=time(17, 0), withdraw=time(17, 30), game=time(18, 30), switch=time(21, 0))
# Sábado 14h (desde 12/12/2026, no lugar da sexta): a lista abre na sexta às 10h.
SATURDAY = Schedule(open=time(10, 0), close=time(12, 30), withdraw=time(13, 0), game=time(14, 0), switch=time(16, 30),
                    open_days_before=1)
# Dia da semana (0 = seg) -> horários. Para voltar à sexta 18:30: troque `5: SATURDAY` por `4: WEEKNIGHT`.
SCHEDULES = {0: WEEKNIGHT, 2: WEEKNIGHT, 5: SATURDAY}
GAME_WEEKDAYS = tuple(sorted(SCHEDULES))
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
    if is_game_day(now.date(), cancelled) and now < switch_at(now.date()):
        return now.date()
    return next_game_day(now.date(), cancelled)


def at(d: date, t: time) -> datetime:
    return datetime.combine(d, t)


def schedule(d: date) -> Schedule:
    """Horários do dia de jogo `d` (um dia sem jogo usa os da semana, só para a página não quebrar)."""
    return SCHEDULES.get(d.weekday(), WEEKNIGHT)


def opens_at(d: date) -> datetime:
    s = schedule(d)
    return at(d - timedelta(days=s.open_days_before), s.open)


def closes_at(d: date) -> datetime:
    return at(d, schedule(d).close)


def withdraw_until(d: date) -> datetime:
    return at(d, schedule(d).withdraw)


def game_at(d: date) -> datetime:
    return at(d, schedule(d).game)


def switch_at(d: date) -> datetime:
    return at(d, schedule(d).switch)


def hhmm(dt: datetime) -> str:
    return f"{dt:%H:%M}"


def suspension_day(missed: date, confirmed_at: datetime, cancelled: set[date]) -> date:
    d = next_game_day(missed, cancelled)
    while closes_at(d) <= confirmed_at:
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
    staff: bool = False  # funcionário: aparece com os não sócios, mas a vaga segue a fila dos sócios


@dataclass
class Entry:
    player_id: int
    name: str
    member: bool
    position: int
    label: str
    wait_position: int | None
    staff: bool = False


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


def _queue(s: SignupIn) -> bool:
    """A fila da vaga: True = sócios (sócios e funcionários), False = não sócios (limite de 8 a 12)."""
    return s.member or s.staff


def _entries(signups: list[SignupIn], labels: dict[int, tuple[str, int | None]]) -> list[Entry]:
    return [Entry(s.player_id, s.name, s.member, i, *labels[id(s)], s.staff) for i, s in enumerate(signups, 1)]


def _merge_staff(base: list[SignupIn], staff: list[SignupIn]) -> list[SignupIn]:
    """Põe cada funcionário na lista dos não sócios pela ordem de inscrição, sem mexer na ordem dos outros."""
    out = list(base)
    for f in staff:
        i = next((k for k, s in enumerate(out) if not s.staff and _order(s) > _order(f)), len(out))
        out.insert(i, f)
    return out


def compute_list(signups: list[SignupIn], day: date, now: datetime) -> ListState:
    """Recalcula a lista do dia a partir das inscrições, em ordem de (created_at, seq).

    As vagas são decididas por fila (_queue); a tela mostra por `member`: o funcionário fica
    na coluna dos não sócios com o rótulo que ganhou na fila dos sócios.
    """
    ordered = sorted(signups, key=_order)
    close = closes_at(day)

    if now < close:
        active = [s for s in ordered if s.created_at <= now and (s.withdrawn_at is None or s.withdrawn_at > now)]
        labels = {}
        for queue in (True, False):
            for i, s in enumerate([s for s in active if _queue(s) == queue], 1):
                labels[id(s)] = (_open_label(queue, i), None)
        return ListState(
            members=_entries([s for s in active if s.member], labels),
            others=_entries([s for s in active if not s.member], labels),
            closed=False,
            confirmed_ids=set(),
        )

    base = [s for s in ordered if s.created_at <= close and (s.withdrawn_at is None or s.withdrawn_at > close)]
    S = [s for s in base if _queue(s)]
    N = [s for s in base if not _queue(s)]
    n = min(len(N), NONMEMBER_MAX, MAX_TOTAL - min(len(S), MEMBER_PRIORITY))
    s_count = min(len(S), MAX_TOTAL - n)
    confirmed = {True: S[:s_count], False: N[:n]}
    waiting = {True: S[s_count:], False: N[n:]}

    def fits(queue: bool) -> bool:
        total = len(confirmed[True]) + len(confirmed[False])
        return total < MAX_TOTAL and (queue or len(confirmed[False]) < NONMEMBER_MAX)

    # Eventos depois do fechamento, ordenados por (horário, seq, tipo): no mesmo instante decide o seq
    # entre inscrições diferentes; o tipo (entrada 0, saída 1) só desempata eventos da mesma inscrição.
    events = [(s.created_at, s.seq, 0, s) for s in ordered if close < s.created_at <= now]
    events += [(s.withdrawn_at, s.seq, 1, s) for s in ordered
               if s.withdrawn_at is not None and close < s.withdrawn_at <= now]
    events.sort(key=lambda e: e[:3])

    for _, _, kind, s in events:
        own = _queue(s)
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

    labels = {}
    for queue in (True, False):
        labels.update({id(s): ("confirmado", None) for s in confirmed[queue]})
        labels.update({id(s): ("espera", i) for i, s in enumerate(waiting[queue], 1)})

    staff_conf = [s for s in confirmed[True] if not s.member]
    staff_wait = [s for s in waiting[True] if not s.member]
    others = _merge_staff(confirmed[False], staff_conf) + _merge_staff(waiting[False], staff_wait)

    return ListState(
        members=_entries([s for s in confirmed[True] + waiting[True] if s.member], labels),
        others=_entries(others, labels),
        closed=True,
        confirmed_ids={s.player_id for s in confirmed[True] + confirmed[False]},
    )
