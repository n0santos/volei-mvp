# Lista de presença — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Página `/lista` onde cada jogador coloca o próprio nome para o jogo do dia, com as regras de sócios/não sócios aplicadas pelo app, desistência, ligação com a sessão da noite e suspensão por falta confirmada pela admin.

**Architecture:** Toda a regra mora em `app/services/lista.py` como funções puras (calendário e cálculo da lista por replay das inscrições), testadas sem banco. Um router novo `app/lista.py` persiste inscrições, cancelamentos de dia e faltas, e chama as funções puras a cada leitura. Nada de "lista final" guardada. Login de admin em `app/admin.py`, espelhando `app/arbitro.py` com senha e cookie próprios. Página nova `lista.html` + `lista.js` com WebSocket próprio (`/ws/lista`).

**Tech Stack:** FastAPI, SQLAlchemy 2 + SQLite, pytest, JS puro no navegador, `zoneinfo` + `tzdata`.

**Spec:** `docs/superpowers/specs/2026-12-07-lista-presenca-design.md`

## Global Constraints

- **Dias de jogo:** segunda, quarta e sexta (`weekday()` 0, 2, 4).
- **Horários:**
  - Jogo às 18:30.
  - Lista abre às 10:00 do próprio dia, fecha às 17:00, desistência até 17:30.
  - A lista "atual" troca para o próximo jogo às 21:00.
  - Todos são constantes em `app/services/lista.py`.
- **Fuso:** `America/Sao_Paulo`. Os horários das inscrições são gravados como datetime **ingênuo em hora local de São Paulo**, obtido só por `services.lista.now_local()`. Os testes fazem monkeypatch dessa função. Não usar `datetime.utcnow()` nesse módulo.
- **Vagas:** máximo de 24 por dia. Sócios: 16 prioritárias. Não sócios: 8 garantidas e no máximo 12.
- **Conta de fechamento:** `n = min(N, 12, 24 − min(S, 16))` e `s = min(S, 24 − n)`.
- **Etiquetas:**
  - Antes das 17h: sócio 1–16 `garantido`, 17+ `espera`; não sócio 1–8 `garantido`, 9–12 `aguarda sobra`, 13+ `espera`.
  - Depois das 17h: `confirmado` ou `espera` (com posição na fila).
- **Admin:** `ADMIN_SENHA`, cookie `admin`, 180 dias. Sem `ADMIN_SENHA` definida, todo mundo é admin (dev e testes).
- **Abertura:** inscrição e desistência de jogador não exigem login.
- **Ordem das inscrições:** pela hora em que o servidor recebe o pedido, com microssegundos (`now_local()` sem truncar), e empate pelo `Signup.id`. O relógio do cliente nunca é usado.
- **Textos de interface** em português, como o resto do app.
- **Commits:** sem linhas de atribuição a IA (regra do Nico).
- **Banco:** colunas novas entram em `MISSING_COLUMNS` (`app/database.py`). Tabelas novas entram por `create_all()`.

## Review Focus

1. **Toque duplo / dois celulares no mesmo nome:** a segunda inscrição ativa do mesmo jogador no mesmo dia dá 409, sem criar outra linha. Teste na Task 5.
2. **Celular com relógio errado:** toda regra de horário usa a hora do servidor (`now_local`). Inscrição antes das 10:00 dá 400 mesmo que o cliente insista. Teste na Task 5.
3. **Jogador lembrado no `localStorage` que foi desativado:** a API responde 404 e a página volta para a busca de nome. Teste da API na Task 5; o comportamento da página fica para a verificação manual da Task 7.
4. **Admin sem cookie quando `ADMIN_SENHA` está definida:** ações de admin dão 401, e a inscrição continua funcionando. Teste na Task 4.
5. **Desistência depois das 17h com a espera da própria lista vazia:** promove da outra lista sem passar de 12 não sócios. Teste na Task 2.
6. **Corrida das 10h (spec "A corrida das 10h"):**
   - Inscrições no mesmo segundo são ordenadas por microssegundo e depois por id.
   - Dois pedidos simultâneos do mesmo jogador geram uma única linha (índice único parcial no banco).
   - Teste na Task 2 (ordem) e na Task 5 (duplicata pelo banco).

---

### Task 1: Calendário da lista

**Files:**
- Create: `app/services/lista.py`
- Modify: `pyproject.toml` (dependência `tzdata>=2024.1`)
- Test: `tests/test_lista_calendar.py`

**Interfaces:**
- Produces (em `app/services/lista.py`):
  - Constantes: `TZ = ZoneInfo("America/Sao_Paulo")`, `GAME_WEEKDAYS = (0, 2, 4)`, `GAME_TIME = time(18, 30)`, `OPEN_TIME = time(10, 0)`, `CLOSE_TIME = time(17, 0)`, `WITHDRAW_DEADLINE = time(17, 30)`, `SWITCH_TIME = time(21, 0)`, `MAX_TOTAL = 24`, `MEMBER_PRIORITY = 16`, `NONMEMBER_MIN = 8`, `NONMEMBER_MAX = 12`.
  - `now_local() -> datetime`: hora de São Paulo, sem tzinfo.
  - `is_game_day(d: date, cancelled: set[date]) -> bool`: dia da semana de jogo e não cancelado.
  - `next_game_day(after: date, cancelled: set[date]) -> date`: primeiro dia de jogo depois de `after`, estritamente.
  - `current_game_day(now: datetime, cancelled: set[date]) -> date`: hoje, se for dia de jogo e `now.time() < SWITCH_TIME`; senão, `next_game_day(now.date())`.
  - `at(d: date, t: time) -> datetime`: `datetime.combine`.
  - `suspension_day(missed: date, confirmed_at: datetime, cancelled: set[date]) -> date`: primeiro dia de jogo depois de `missed` cujo `at(d, CLOSE_TIME) > confirmed_at`.

- [ ] **Step 1: Escrever os testes que falham**

```python
from datetime import date, datetime
from app.services.lista import current_game_day, next_game_day, suspension_day, is_game_day

MON, WED, FRI = date(2026, 12, 7), date(2026, 12, 9), date(2026, 12, 11)

def test_next_game_day_skips_non_game_and_cancelled_days():
    assert next_game_day(MON, set()) == WED
    assert next_game_day(MON, {WED}) == FRI
    assert next_game_day(FRI, set()) == date(2026, 12, 14)

def test_current_game_day_is_today_until_21h_then_next():
    assert current_game_day(datetime(2026, 12, 7, 8, 0), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 20, 59), set()) == MON
    assert current_game_day(datetime(2026, 12, 7, 21, 0), set()) == WED
    assert current_game_day(datetime(2026, 12, 8, 12, 0), set()) == WED   # terça
    assert current_game_day(datetime(2026, 12, 7, 12, 0), {MON}) == WED

def test_suspension_is_next_game_still_open_when_confirmed():
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), set()) == WED
    assert suspension_day(MON, datetime(2026, 12, 9, 17, 1), set()) == FRI   # quarta já fechou
    assert suspension_day(MON, datetime(2026, 12, 7, 22, 0), {WED}) == FRI

def test_is_game_day():
    assert is_game_day(WED, set()) and not is_game_day(WED, {WED})
    assert not is_game_day(date(2026, 12, 8), set())
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_lista_calendar.py -v`
Expected: FAIL (`ModuleNotFoundError: app.services.lista`)

- [ ] **Step 3: Implementar as constantes e funções do bloco Interfaces em `app/services/lista.py`, e adicionar `"tzdata>=2024.1"` às dependências do `pyproject.toml`**

- [ ] **Step 4: Rodar e ver passar**

Run: `pip install -e . && pytest tests/test_lista_calendar.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

`git add app/services/lista.py tests/test_lista_calendar.py pyproject.toml && git commit -m "Lista: calendário dos dias de jogo"`

---

### Task 2: Cálculo da lista (replay)

**Files:**
- Modify: `app/services/lista.py`
- Test: `tests/test_lista_compute.py`

**Interfaces:**
- Consumes: constantes da Task 1.
- Produces:
  - `@dataclass(frozen=True) class SignupIn`: `player_id: int`, `name: str`, `member: bool`, `created_at: datetime`, `withdrawn_at: datetime | None = None`, `seq: int = 0` (o `Signup.id`, desempate quando `created_at` é igual). Sempre ordenar por `(created_at, seq)`.
  - `@dataclass class Entry`: `player_id: int`, `name: str`, `member: bool`, `position: int` (1-based dentro da própria lista, entre as inscrições ativas), `label: str` (`"garantido" | "aguarda sobra" | "espera" | "confirmado"`), `wait_position: int | None` (só para `espera` depois do fechamento; 1-based dentro da espera da própria lista).
  - `@dataclass class ListState`: `members: list[Entry]`, `others: list[Entry]` (cada lista em ordem), `closed: bool`, `confirmed_ids: set[int]` (vazio antes do fechamento).
  - `compute_list(signups: list[SignupIn], day: date, now: datetime) -> ListState`

**Algoritmo (não determinado pelos testes sozinhos):**

```
close = at(day, CLOSE_TIME)
if now < close:
    ativos = inscrições com created_at <= now e (withdrawn_at is None ou withdrawn_at > now), por created_at
    etiquetas por posição (Global Constraints); closed=False
else:
    base = criadas <= close e não desistidas até close, por created_at
    S, N = sócios/não sócios de base;  n = min(len N, 12, 24 - min(len S, 16));  s = min(len S, 24 - n)
    confirmados = S[:s] + N[:n];  espera_s = S[s:];  espera_n = N[n:]
    eventos depois de close e <= now, em ordem de horário (entrada = created_at, saída = withdrawn_at):
      entrada: se há vaga (total < 24 e (sócio ou não sócios confirmados < 12)) -> confirmado; senão fim da espera da própria lista
      saída de confirmado: remove; promove um: cabeça da espera da mesma lista se couber, senão cabeça da outra lista se couber (respeitando 12 não sócios)
      saída de quem está na espera: remove
```

Uma inscrição que já desistiu e se inscreveu de novo é uma `SignupIn` nova (o registro antigo tem `withdrawn_at`), então vai naturalmente para o fim.

- [ ] **Step 1: Escrever os testes que falham**

Helper no teste: `def su(i, member, minute, out=None)`: `SignupIn(i, f"P{i}", member, datetime(2026,12,9,10,0) + timedelta(minutes=minute), out)`, com `DAY = date(2026,12,9)`. Testes e asserções:

```python
def labels(entries): return [e.label for e in entries]
BEFORE, AFTER = datetime(2026,12,9,16,0), datetime(2026,12,9,18,0)

def test_before_close_labels_by_position():
    st = compute_list([su(i, True, i) for i in range(18)] + [su(100+i, False, 100+i) for i in range(14)], DAY, BEFORE)
    assert labels(st.members) == ["garantido"]*16 + ["espera"]*2
    assert labels(st.others) == ["garantido"]*8 + ["aguarda sobra"]*4 + ["espera"]*2
    assert not st.closed and st.confirmed_ids == set()

def test_close_few_members_fills_with_nonmembers_up_to_12():
    st = compute_list([su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(15)], DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st.others) == 12
    assert len(st.confirmed_ids) == 22

def test_close_few_nonmembers_fills_with_member_waitlist():
    st = compute_list([su(i, True, i) for i in range(20)] + [su(100+i, False, 100+i) for i in range(5)], DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st.members) == 19
    assert [e.wait_position for e in st.members if e.label == "espera"] == [1]

def test_withdrawal_after_close_promotes_same_list_first():
    s = [su(i, True, i) for i in range(17)] + [su(100+i, False, 100+i) for i in range(9)]
    s[0] = su(0, True, 0, out=datetime(2026,12,9,17,10))
    st = compute_list(s, DAY, AFTER)
    assert 16 in st.confirmed_ids and 0 not in st.confirmed_ids and 108 not in st.confirmed_ids

def test_withdrawal_with_empty_own_waitlist_promotes_other_list_within_cap():
    # 16 sócios, 10 não sócios: fecha com 16 + 8; sai um sócio -> entra o 9º não sócio
    s = [su(i, True, i) for i in range(16)] + [su(100+i, False, 100+i) for i in range(10)]
    s[0] = su(0, True, 0, out=datetime(2026,12,9,17,10))
    assert 108 in compute_list(s, DAY, AFTER).confirmed_ids
    # já com 12 não sócios confirmados, sai um sócio e não há sócio na espera -> ninguém da outra lista entra
    s2 = [su(i, True, i) for i in range(12)] + [su(100+i, False, 100+i) for i in range(14)]
    s2[0] = su(0, True, 0, out=datetime(2026,12,9,17,10))
    st2 = compute_list(s2, DAY, AFTER)
    assert sum(e.label == "confirmado" for e in st2.others) == 12

def test_late_signup_confirmed_only_if_room():
    s = [su(i, True, i) for i in range(10)] + [su(100+i, False, 100+i) for i in range(8)]
    s.append(SignupIn(50, "Tarde", True, datetime(2026,12,9,17,15)))
    assert 50 in compute_list(s, DAY, AFTER).confirmed_ids
    full = [su(i, True, i) for i in range(16)] + [su(100+i, False, 100+i) for i in range(8)]
    full.append(SignupIn(50, "Tarde", True, datetime(2026,12,9,17,15)))
    st = compute_list(full, DAY, AFTER)
    assert 50 not in st.confirmed_ids and st.members[-1].label == "espera"

def test_same_instant_tie_broken_by_seq():
    t = datetime(2026,12,9,10,0,0,1)
    s = [SignupIn(7, "B", False, t, None, seq=2), SignupIn(8, "A", False, t, None, seq=1),
         SignupIn(9, "C", False, datetime(2026,12,9,10,0,0,0), None, seq=3)]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).others] == [9, 8, 7]

def test_resignup_goes_to_the_end():
    s = [su(1, True, 0, out=datetime(2026,12,9,11,0)), su(2, True, 5), SignupIn(1, "P1", True, datetime(2026,12,9,12,0))]
    assert [e.player_id for e in compute_list(s, DAY, BEFORE).members] == [2, 1]
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_lista_compute.py -v`
Expected: FAIL (`ImportError: compute_list`)

- [ ] **Step 3: Implementar `SignupIn`, `Entry`, `ListState` e `compute_list` em `app/services/lista.py` seguindo o algoritmo acima**

- [ ] **Step 4: Rodar e ver passar**

Run: `pytest tests/test_lista_compute.py tests/test_lista_calendar.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

`git commit -am "Lista: cálculo das vagas por replay das inscrições"` (adicione o arquivo de teste antes)

---

### Task 3: Modelos e migração

**Files:**
- Modify: `app/models.py`, `app/database.py`
- Test: `tests/test_lista_models.py`

**Interfaces:**
- Produces:
  - `Player.is_member: Mapped[bool | None]` (nullable; `None` = ainda não respondeu).
  - `Session.game_date: Mapped[date | None]`.
  - `class Signup` (`__tablename__ = "signups"`): `id`, `game_date: date` (index), `player_id` FK players, `member: bool`, `created_at: datetime`, `withdrawn_at: datetime | None`, `player` relationship.
  - Índice único parcial: `Index("uq_signup_active", Signup.game_date, Signup.player_id, unique=True, sqlite_where=Signup.withdrawn_at.is_(None))`. Garante pelo banco uma só inscrição ativa por jogador e dia.
  - `class CancelledDay` (`"cancelled_days"`): `game_date: date` primary key.
  - `class Absence` (`"absences"`): `id`, `player_id` FK, `game_date: date` (o dia em que faltou), `confirmed_at: datetime`; `UniqueConstraint(player_id, game_date)`.
  - `MISSING_COLUMNS` ganha `("players", "is_member"): "BOOLEAN"` e `("sessions", "game_date"): "DATE"`.

- [ ] **Step 1: Escrever o teste que falha**

`test_add_missing_columns_adds_is_member_and_game_date`: cria um SQLite temporário com tabelas `players`/`sessions` no formato antigo (sem as colunas novas, via `CREATE TABLE` cru), aponta `app.database.engine` para ele via monkeypatch, chama `add_missing_columns()` e verifica com `PRAGMA table_info` que `is_member` e `game_date` existem. Siga o padrão de `tests/test_tournament_migrations.py`.

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_lista_models.py -v`. Expected: FAIL (colunas ausentes).

- [ ] **Step 3: Adicionar as colunas, as classes e as entradas de `MISSING_COLUMNS` do bloco Interfaces**

- [ ] **Step 4: Rodar a suíte inteira**

Run: `pytest -q`. Expected: tudo passa.

- [ ] **Step 5: Commit**

`git commit -m "Lista: modelos de inscrição, dia cancelado e falta"`

---

### Task 4: Login de admin

**Files:**
- Create: `app/admin.py`
- Modify: `app/main.py` (`include_router`)
- Test: `tests/test_admin.py`

**Interfaces:**
- Produces (em `app/admin.py`, espelhando `app/arbitro.py`):
  - `COOKIE = "admin"`, `COOKIE_MAX_AGE = 180 * 24 * 3600`.
  - `is_admin(request: Request) -> bool`: verdadeiro quando `ADMIN_SENHA` não está definida. O token é `hmac(senha, b"admin")`.
  - `require_admin(request: Request) -> None`: dependência FastAPI que levanta `HTTPException(401, "Só a admin pode fazer isso. Toque em “Entrar como admin”.")`.
  - Rotas: `GET /api/admin` → `{"admin": bool, "login_ativo": bool}`; `POST /api/admin/login` `{senha}`; `POST /api/admin/logout`.

- [ ] **Step 1: Escrever os testes que falham**, no mesmo estilo de `tests/test_arbitro.py`:
  - `test_without_password_everyone_is_admin`
  - `test_with_password_viewer_is_not_admin`
  - `test_wrong_password_is_refused` (401)
  - `test_login_cookie_makes_admin`
  - `test_referee_cookie_is_not_admin`: com `ARBITRO_SENHA` e `ADMIN_SENHA` iguais, o cookie `arbitro` não dá `is_admin`.
  - `test_require_admin_raises_401_without_cookie`

- [ ] **Step 2: Rodar e ver falhar.** `pytest tests/test_admin.py -v` → FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implementar `app/admin.py` e incluir o router em `app/main.py`**

- [ ] **Step 4: Rodar e ver passar.** `pytest tests/test_admin.py tests/test_arbitro.py -v` → PASS.

- [ ] **Step 5: Commit.** `git commit -m "Login de admin com senha e cookie próprios"`

---

### Task 5: API da lista para o jogador

**Files:**
- Create: `app/lista.py` (router), `app/realtime.py`
- Modify: `app/main.py` (`connections` e `broadcast` passam a morar em `app/realtime.py` e `main.py` os importa de lá, para `app/lista.py` usar `broadcast` sem import circular; `include_router(lista_router)` **antes** da rota `/ws/{session_id}`; a ordem de registro importa porque `/ws/lista` também casaria com `/ws/{session_id}`)
- Test: `tests/test_lista_api.py`

**Interfaces:**
- Consumes: `compute_list`, `SignupIn`, calendário (Tasks 1–2); modelos (Task 3); `is_admin` (Task 4).
- Produces (em `app/lista.py`):
  - `day_state(db, day: date, now: datetime) -> ListState`: carrega `Signup` do dia, **exclui inscrições de jogadores suspensos naquele dia** e chama `compute_list`.
  - `suspended_day_for(db, player_id, cancelled) -> set[date]`: datas de suspensão do jogador, calculadas com `suspension_day(a.game_date, a.confirmed_at, cancelled)` para cada `Absence`. Nada de data de suspensão guardada.
  - `cancelled_days(db) -> set[date]`.
  - Em `app/realtime.py`: `connections`, `async def broadcast(session_id)` (movidos de `main.py`, sem mudar o comportamento), `lista_connections: set[WebSocket]` e `async def broadcast_lista()`, que envia `{"type": "refresh"}` a cada um e descarta os mortos.
  - `after_list_change(db, day)` (hook). Nesta task só chama `broadcast_lista()`. A Task 6 acrescenta a sincronização com a sessão.
- Rotas:
  - `GET /api/lista` (sem `data`, usa `current_game_day`) e `GET /api/lista/{data}` → JSON com:
    - `day` (ISO) e `weekday_label` (ex. `"qua 09/12"`);
    - `opens_at`, `closes_at`, `withdraw_until`, `game_at` (ISO);
    - `now` (hora do servidor) e `cancelled: bool`;
    - `members`, `others` (listas de `Entry` como dict), `closed`;
    - `suspended_ids: list[int]` (suspensos naquele dia);
    - `admin: bool`;
    - `server_now` (ISO com microssegundos), para a página calcular a diferença de relógio.
  - `POST /api/lista/{data}/inscrever` `{player_id}`. Erros, nesta ordem:
    - 404 se o jogador não existe ou está inativo;
    - 400 "Sem jogo neste dia" se o dia está cancelado ou não é dia de jogo;
    - 400 "A lista abre às 10:00" se `now < at(day, OPEN_TIME)`;
    - 400 "A lista deste jogo já foi encerrada" se `now >= at(day, GAME_TIME)`;
    - 400 "Responda se é sócio(a)" se `player.is_member is None`;
    - 403 "Você está suspenso(a) neste jogo";
    - 409 "Você já está na lista" se já existe `Signup` ativa.
    - Grava com `member=player.is_member` e `created_at=now_local()`.
    - Se o `commit` levantar `IntegrityError` (índice único parcial), faz rollback e responde 409, como na verificação anterior.
    - A resposta de sucesso traz o mesmo JSON de `GET /api/lista/{data}`, para a página não precisar buscar de novo.
  - `POST /api/lista/{data}/desistir` `{player_id}`. Erros:
    - 404 se não houver inscrição ativa;
    - 403 "Não dá mais para desistir pelo app. Fale com a admin." se o jogador está **confirmado**, `now >= at(day, WITHDRAW_DEADLINE)` e não é admin. Quem está só na espera pode sair a qualquer hora.
    - No caso normal, grava `withdrawn_at=now_local()`.
  - `POST /api/players/{player_id}/socio` `{is_member: bool}`: livre se o valor atual é `None`; senão exige admin (401).
  - `WS /ws/lista`.
- Esquemas novos em `app/schemas.py`: `PlayerRef(player_id: int)` e `MemberUpdate(is_member: bool)`.

- [ ] **Step 1: Escrever os testes que falham.** Sem `ADMIN_SENHA` todo mundo é admin. Por isso, os testes que esperam um "não admin" fazem `monkeypatch.setenv("ADMIN_SENHA", "x")`. Use `fastapi.testclient.TestClient(app)` com `app.dependency_overrides[get_db]` apontando para um SQLite em memória (`StaticPool`) e `monkeypatch.setattr("app.services.lista.now_local", lambda: <datetime>)`. Testes:
  - `test_signup_before_10_is_refused` → 400 às 09:59 de 09/12.
  - `test_signup_and_list_order`: três inscrições às 10:01, 10:02 e 10:03 → `members` na ordem, label `garantido`.
  - `test_double_signup_is_409` (Review Focus 1).
  - `test_db_rejects_second_active_signup`: inserir direto duas `Signup` ativas iguais com a sessão do SQLAlchemy levanta `IntegrityError`; com a primeira desistida, a segunda entra (Review Focus 6).
  - `test_signup_at_exactly_10_is_accepted`: `now` às 10:00:00.000000 → 200; às 09:59:59.999999 → 400.
  - `test_inactive_player_is_404` (Review Focus 3).
  - `test_member_question_required`: `is_member=None` → 400; depois `POST /api/players/{id}/socio {"is_member": true}` → 200; a inscrição passa.
  - `test_changing_member_needs_admin`: com `ADMIN_SENHA` definida, segunda chamada a `/socio` → 401 (Review Focus 4: e a inscrição do mesmo jogador continua 200).
  - `test_confirmed_cannot_withdraw_after_1730`: inscrito às 11:00, `now` às 17:31 → 403; com `now` às 17:29 → 200.
  - `test_waitlisted_can_withdraw_after_1730`.
  - `test_suspended_player_cannot_sign_up`: `Absence(game_date=07/12, confirmed_at=07/12 22:00)` → inscrição em 09/12 dá 403 e em 11/12 é aceita.
  - `test_cancelled_day_refuses_signup`.

- [ ] **Step 2: Rodar e ver falhar.** `pytest tests/test_lista_api.py -v` → FAIL (404 nas rotas).

- [ ] **Step 3: Implementar `app/lista.py`, os esquemas e o `include_router`**

- [ ] **Step 4: Rodar e ver passar.** `pytest -q` → tudo passa.

- [ ] **Step 5: Commit.** `git commit -m "Lista: API de inscrição e desistência"`

---

### Task 6: Ações de admin — dia cancelado, sessão, faltas

**Files:**
- Modify: `app/lista.py`, `app/main.py` (`create_session` grava `game_date`)
- Test: `tests/test_lista_admin.py`

**Interfaces:**
- Consumes: Tasks 1–5. A lógica de criação de sessão está em `create_session` de `app/main.py`. Extrair o corpo para um módulo novo, `app/session_ops.py` (que não importa `app.main`, para evitar import circular): `def open_session(db, name: str, player_ids: list[int] | None, game_date: date | None, opponents=None, team_affinity=False) -> GameSession` e chamá-lo das duas rotas. Mantém o comportamento de desativar as outras sessões.
- Produces (todas com `Depends(require_admin)`):
  - `POST /api/lista/{data}/cancelar` `{cancelled: bool}`: cria ou remove a `CancelledDay`.
  - `POST /api/lista/{data}/sessao` → `{"id": session_id}`:
    - Só a partir de `at(day, CLOSE_TIME)`; antes disso, 400.
    - Nome `"Vôlei dd/mm"`.
    - `player_ids` = `confirmed_ids`, `game_date=day`. Faz broadcast da sessão e da lista.
  - `GET /api/lista/{data}/faltas` → `[{player_id, name, confirmada: bool}]`:
    - Candidatos: confirmados do dia cuja `Attendance` na **última** sessão com `game_date == day` tem `arrived_at is None`, mais quem já tem `Absence` naquele dia.
    - `[]` se não existe sessão do dia.
  - `POST /api/lista/{data}/faltas` `{player_id, faltou: bool}`: cria a `Absence` (`confirmed_at=now_local()`) ou a remove.
  - `GET /api/lista/dias` → últimos 14 dias de jogo até hoje: `[{day, weekday_label, cancelled}]`.
  - `POST /api/lista/{data}/remover` `{player_id}`: a admin tira alguém a qualquer hora, gravando `withdrawn_at`.
  - `after_list_change(db, day)` passa a sincronizar a última sessão com `game_date == day`, se existir:
    - cria `Attendance(status="expected")` para cada confirmado que não tem;
    - apaga a `Attendance` com `status == "expected"` de quem tem `Signup` naquele dia mas não está mais confirmado;
    - nunca mexe em quem não tem `Signup` (gente de "+ fora da lista").
  - `create_session` em `app/main.py` grava `game_date = now_local().date()` quando hoje é dia de jogo, e `None` caso contrário.

- [ ] **Step 1: Escrever os testes que falham:**
  - `test_admin_routes_need_admin`: com `ADMIN_SENHA` definida → 401 em `cancelar`, `sessao`, `faltas` (POST) e `remover`.
  - `test_start_session_uses_confirmed_list`: 3 confirmados e 1 desistente → a sessão criada tem 3 `Attendance expected` e `game_date` igual ao dia.
  - `test_promotion_after_session_syncs_attendance`: com a sessão criada, um confirmado desiste às 17:10 e o primeiro da espera é promovido → a `Attendance` dele aparece como `expected`, e a de quem saiu some.
  - `test_absences_list_only_confirmed_not_arrived`: entre os confirmados, um tem `arrived`, outro tem `left` com `arrived_at` e outro tem `expected`. Só o último aparece.
  - `test_absences_empty_without_session`.
  - `test_confirming_absence_suspends_next_open_game_and_undo_clears`.
  - `test_cancelling_day_moves_suspension`: falta na segunda e quarta cancelada → suspenso na sexta.
  - `test_normal_session_gets_game_date_on_game_day`.

- [ ] **Step 2: Rodar e ver falhar.** `pytest tests/test_lista_admin.py -v` → FAIL.

- [ ] **Step 3: Implementar.**

- [ ] **Step 4: Rodar e ver passar.** `pytest -q` → tudo passa.

- [ ] **Step 5: Commit.** `git commit -m "Lista: dia cancelado, sessão a partir da lista e faltas"`

---

### Task 7: Página do jogador (`/lista`)

**Files:**
- Create: `app/templates/lista.html`, `app/static/lista.js`
- Modify: `app/lista.py` (rotas `GET /lista` e `GET /lista/{data}`, que devolvem `lista.html`)
- Test: `tests/test_lista_page.py` (só que `/lista` e `/lista/2026-12-09` respondem 200 com `id="lista-app"`)

**Interfaces:**
- Consumes: rotas da Task 5. Lista de jogadores para a busca: `GET /api/players` (já traz `is_member`).
- Produces: `localStorage["volei.me"]` = id do jogador.

Comportamento (spec, seção "Tela do jogador"):
- **Sem `volei.me`:** campo "Digite seu nome" (filtra os ativos sem ligar para acento nem maiúscula; mostra a partir de 1 letra). Tocar num nome grava `volei.me`.
  - Se `is_member === null`, pergunta "Você é sócio(a) do clube?" com dois botões grandes e chama `/socio`.
- **Com `volei.me`:**
  - "Olá, Nome 👋" + link "não sou eu" (limpa e volta à busca).
  - Botão principal "✋ VOU HOJE" ou "DESISTIR" (este com `confirm("Tem certeza? Sua vaga vai para o próximo.")`).
  - **Antes das 10:00:** o botão "✋ VOU HOJE" aparece desabilitado com "abre em M:SS". A página calcula `offset = server_now − Date.now()` a cada resposta da API e habilita o botão sozinha quando `Date.now() + offset >= opens_at`. Nos últimos 2 minutos, a contagem atualiza a cada 200ms. Escolher o nome e responder se é sócio funcionam antes das 10:00.
  - Outras mensagens no lugar do botão: suspenso, "Você está suspenso(a) neste jogo"; confirmado depois das 17:30, "Não dá mais para desistir pelo app. Fale com a admin"; dia cancelado, "Sem jogo neste dia".
  - Abaixo do botão: "Você é o/a Nº dos sócios · {label}".
- **Lista:** blocos "SÓCIOS (x/16)" e "NÃO SÓCIOS (y)". Cada linha tem "posição. nome" e uma etiqueta colorida. O próprio nome fica destacado.
  - Depois do fechamento, a espera mostra "espera N".
- **Cabeçalho:** "Vôlei {weekday_label} · 18:30" e, antes das 17h, a faixa "Lista fecha às 17:00 (faltam XhYY)".
- **Visual:**
  - Fonte base de 18px, botões com largura total e no mínimo 56px de altura, contraste alto, cabe em 360px. Use as cores dos mockups (verde `#1a8f3c`, vermelho `#b3261e`, etiquetas verde-claro e amarelo-claro).
  - Botão desabilitado durante a requisição (Review Focus 1).
- **Erros da API:** aparecem em texto grande abaixo do botão. Um 404 na inscrição limpa `volei.me` (Review Focus 3).
- **Tempo real:**
  - WebSocket em `/ws/lista`; a cada `refresh`, chama `GET /api/lista[/{data}]` de novo, com no máximo uma busca a cada 500ms (avisos seguidos são agrupados). Reconecta após 2s se cair.
  - Depois de inscrever ou desistir, usa o JSON da própria resposta, sem buscar de novo.
  - Também recarrega o estado a cada 60s, para virar as etiquetas às 17:00 e 17:30 e o contador.

- [ ] **Step 1: Escrever `tests/test_lista_page.py` e ver falhar** (`pytest tests/test_lista_page.py -v` → FAIL)
- [ ] **Step 2: Implementar `lista.html` e `lista.js`**
- [ ] **Step 3: Rodar `pytest -q`** → tudo passa
- [ ] **Step 4: Verificação manual:**
  - Rodar `uvicorn app.main:app --port 8000` com um banco de teste e `now_local` real.
  - Abrir `/lista` com largura de 360px em duas abas.
  - Inscrever numa aba e ver a outra atualizar em menos de 1s.
  - Testar o "não sou eu" e um id inexistente no `localStorage` (deve voltar para a busca).
  - **Corrida:**
    - Com `now_local` fixado para 10:00 daqui a 1 minuto (via variável de ambiente só de desenvolvimento, ou ajuste temporário), ver o botão habilitar sozinho na hora certa.
    - Disparar 30 inscrições simultâneas (script com `httpx`/`asyncio` contra o servidor local) e conferir que a lista sai na ordem de chegada, sem duplicatas, e que as abas abertas atualizam.
  - Registrar o resultado no commit.
- [ ] **Step 5: Commit.** `git commit -m "Lista: página do jogador"`

---

### Task 8: Telas de admin e documentação

**Files:**
- Modify: `app/templates/lista.html`, `app/static/lista.js`, `app/templates/index.html`, `app/static/app.js`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Consumes: rotas de admin (Tasks 4 e 6).

Comportamento:
- **Rodapé da `/lista`:** "Entrar como admin" (pede a senha e chama `POST /api/admin/login`) ou "Sair (admin)".
- **Com admin:**
  - Botão "Marcar sem jogo / Desfazer".
  - A partir das 17:00, "Começar a sessão de hoje com esta lista", que leva a `/` depois de criada.
  - Um "✕" em cada linha para remover (com `confirm`).
  - Link "dias anteriores" (lista de `GET /api/lista/dias`, cada um abre `/lista/{data}`).
  - Num dia com sessão, a seção "Faltaram?", com um checkbox por pessoa ligado a `POST /faltas`.
- **⚙ Jogadores (`app.js` `loadPlayers`):**
  - Cada jogador ganha a etiqueta "Sócio", "Não sócio" ou "?".
  - Com admin, tocar nela alterna entre sócio e não sócio via `/socio`.
  - Perto de ⚙ Jogadores, o link "Entrar como admin".
- **README:**
  - Seção "Lista de presença": como funciona, as regras, `ADMIN_SENHA` no `.env` da VM e o link `/lista` para mandar no grupo.
  - Atualizar "Limitações deliberadas": o app agora fica no ar o dia todo, a lista é aberta e as ações de admin têm senha.
- **CLAUDE.md:** um parágrafo sobre `services/lista.py` (replay, sem lista guardada, hora local de São Paulo) e `app/admin.py`.
- **`docker-compose.yml`:** passar `ADMIN_SENHA=${ADMIN_SENHA:-}` como já se faz com `ARBITRO_SENHA`.

- [ ] **Step 1: Implementar as telas de admin, `docker-compose.yml` e a documentação**
- [ ] **Step 2: Rodar `pytest -q`** → tudo passa
- [ ] **Step 3: Verificação manual:**
  - Com `ADMIN_SENHA=x`, sem login: os controles de admin não aparecem e a inscrição funciona.
  - Depois do login: marcar o dia como sem jogo e desfazer; com `now` depois das 17h, começar a sessão e ver a pré-lista em `/`.
  - Marcar uma falta e ver a suspensão no próximo jogo.
- [ ] **Step 4: Commit.** `git commit -m "Lista: telas de admin e documentação"`
