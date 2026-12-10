# Vôlei MVP

Gerenciador de sessões de vôlei para um grupo fixo: check-in por ordem de chegada, rodízio justo de quem joga, times equilibrados e substituições, sincronizado em tempo real entre celulares.

Feito para um grupo real que joga 6x6 com 15–25 pessoas por sessão, onde quem fica de fora precisa conseguir entender por que ficou.

## Antes de usar: a lista de jogadores

O app **não funciona sem um cadastro prévio**. Para cada pessoa do grupo você precisa de:

| Campo | O que é |
|---|---|
| **Nome** | Único. Se houver dois nomes iguais, diferencie (ex.: `Ana (2)`). |
| **Gênero** | `M` ou `F` — usado para distribuir homens e mulheres entre os times. |
| **Score** | Nível de jogo, numa escala de ~40 (iniciante) a ~95 (muito forte). |

Sobre o score:

- Ele **só serve para equilibrar os times**. Nunca decide quem joga — isso é só pelo rodízio.
- Compare homens com homens e mulheres com mulheres. Internamente os homens recebem +5 na hora de montar os times (`MALE_ADJUSTMENT` em `app/services/teams.py`), calibrado a partir de equivalências entre jogadoras e jogadores apontadas pelo próprio grupo. Ajuste para o seu grupo.
- Não precisa ser preciso. Chute (70 para intermediário) e corrija depois de ver a pessoa jogar.

Dá para cadastrar pela tela (**⚙ Jogadores**) ou pela API:

```bash
curl -X POST http://localhost:8000/api/players \
  -H 'Content-Type: application/json' \
  -d '{"name": "Ana", "score": 70, "gender": "F"}'
```

## Rodar

Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Abra `http://127.0.0.1:8000`. Para usar nos celulares na mesma rede Wi-Fi, abra `http://IP_DO_COMPUTADOR:8000` (no Mac: `ipconfig getifaddr en0`).

Ou com Docker (o banco fica em `./data/volei.db`):

```bash
docker compose up -d --build
```

Testes: `pytest`.

## Um dia de jogo

1. **Crie a sessão do dia** com quem confirmou presença (o botão na tela fica desabilitado para ninguém resetar a sessão sem querer):

   ```bash
   curl -X POST http://localhost:8000/api/sessions \
     -H 'Content-Type: application/json' \
     -d '{"name": "Vôlei 14/09", "player_ids": [1, 2, 3]}'
   ```

   Sem `player_ids`, todos os jogadores cadastrados entram na pré-lista.
2. Conforme as pessoas chegam, marque **Chegou** — a ordem de chegada importa na primeira partida.
3. **Gerar próxima partida** → o app escolhe 12 pessoas e monta os times, mostrando o motivo de cada escolha.
4. **Iniciar**. Se alguém se machucar ou for embora no meio, toque em **Saiu** e escolha o substituto sugerido.
5. Ao terminar, toque em **Encerrar** e repita.

Quem chega sem estar na lista entra por **+ Pessoa fora da lista**.

## Regras do rodízio

Combinadas com o grupo:

1. **Ninguém joga 3 partidas seguidas.** Quem jogou 2 fica de fora da próxima. (Abaixo de 18 presentes isso não cabe no 6x6; aí o app libera o mínimo de gente necessário.)
2. **Quem esperou entra.** Na prática, ninguém espera mais de uma partida seguida enquanto houver até ~24 presentes.
3. **As vagas que sobram** vão para quem jogou a menor *fração* das partidas em que estava presente — proporcional, para não favorecer nem punir quem chegou tarde. Empates são sorteados.
4. **Sempre 6x6.**
5. **Entrar como substituto é emergência:** não conta como partida jogada nem prende a pessoa na regra das seguidas.

Os critérios são baseados em contagem de partidas, não em minutos jogados — depender de alguém apertar iniciar/encerrar na hora certa se mostrou frágil.

O raciocínio e as simulações que validaram essas regras estão em [SIMULATION.md](SIMULATION.md).

## Lista de presença

Além da noite de jogo, o app tem uma página para o grupo se inscrever: **`/lista`**. É esse o link para mandar no grupo. Cada pessoa abre, digita as primeiras letras do nome, toca nele e depois só aperta **VOU HOJE** (ou **DESISTIR**). O celular lembra quem é a pessoa; "não sou eu" volta à busca. A lista aparece igual e na hora em todos os aparelhos.

Regras (as do aviso do grupo, aplicadas pelo app):

- Jogo às segundas e quartas, 18:30, e aos **sábados, 14:00** (no lugar da sexta desde 12/12/2026, pelo menos até o fim de janeiro), no horário de São Paulo. A ordem de inscrição é a hora em que o pedido chega ao servidor. Horários de cada dia (`SCHEDULES` em `app/services/lista.py`; para voltar à sexta, troque `5: SATURDAY` por `4: WEEKNIGHT`):

  | | abre | fecha | desistir até | jogo | faltas / próximo jogo |
  |---|---|---|---|---|---|
  | seg, qua | 10:00 do dia | 17:00 | 17:30 | 18:30 | 21:00 |
  | sáb | **sexta** 10:00 | 12:30 | 13:00 | 14:00 | 16:30 |

- No máximo **24** pessoas. Sócios: posições 1 a 16 garantidas, o resto fica na espera. Não sócios: 1 a 8 garantidas, 9 a 12 aguardam sobra, nunca mais de 12.
- **No fechamento** (17:00; sábado 12:30) a lista fecha e as vagas que sobraram de um lado vão para a espera do outro. Quem se inscreve depois disso entra na hora se houver vaga; senão, vai para o fim da espera.
- **Desistir:** quem está confirmado pode até 17:30 (sábado 13:00); depois, só a admin tira. Quem desiste dá a vez ao próximo da fila.
- **Suspensão:** quem deu o nome e não foi fica sem poder se inscrever no próximo jogo (a admin confirma as faltas, uma por uma).
- A lista é sempre recalculada a partir das inscrições: não existe "lista final" guardada.
- Cada jogador responde uma vez se é sócio ou não. Depois, só a admin muda.
- **Funcionário** (etiqueta da admin em **⚙ Jogadores**, só para não sócio): aparece na lista dos não sócios, mas não conta no limite de 8 a 12; a vaga dele segue a fila dos sócios, pela ordem de inscrição. A etiqueta é lida na hora, então mudar refaz a lista do dia.

Quem não está cadastrado vê "peça para a admin te cadastrar": o cadastro continua em **⚙ Jogadores**.

### Admin

As ações de admin têm senha. No rodapé da `/lista` (e em **⚙ Jogadores**, na tela principal) há o link **Entrar como admin**. Com a senha, a pessoa ganha:

- **Marcar sem jogo** (feriado, por exemplo) e **Desfazer**;
- **✕** em cada linha, para tirar alguém da lista;
- depois do fechamento, **Começar a sessão de hoje com esta lista**, que abre a tela principal com a sessão do dia. Normalmente não é preciso: num dia de jogo, entre o fechamento e a virada (17:00–21:00; sábado 12:30–16:30), o primeiro acesso à tela da sessão ou à `/lista` já cria a sessão sozinho, com os confirmados como pré-lista (a menos que já exista uma sessão do dia, por exemplo uma de modo especial criada à mão antes do fechamento);
- à meia-noite depois do jogo a sessão daquele dia é encerrada sozinha (fica no histórico). Até a próxima nascer, no fechamento da lista, a tela da sessão mostra **Próximo jogo**: dia e hora, quanto falta para a lista abrir (ou fechar) e um botão para a `/lista`. Uma sessão criada à mão fora de dia de jogo não é encerrada assim;
- **dias anteriores** (últimos 14 jogos), onde, num dia que teve sessão, aparece **Faltaram?**: quem estava confirmado e nunca teve "Chegou" marcado. Cada falta confirmada suspende a pessoa no próximo jogo ainda aberto;
- mudar sócio/não sócio de quem já respondeu (a etiqueta em **⚙ Jogadores**).

A senha vem da variável de ambiente `ADMIN_SENHA`. No Docker, ponha no `.env` ao lado do `docker-compose.yml` (o compose repassa para o contêiner, como `ARBITRO_SENHA`):

```
ADMIN_SENHA=uma-senha-que-so-a-admin-sabe
```

**Sem `ADMIN_SENHA`, todo mundo é admin.** Isso é de propósito para desenvolvimento e testes, mas em produção deixa qualquer pessoa com o link tirar gente da lista ou marcar faltas: confira que a variável está no `.env` da VM. Trocar a senha desloga todas as admins.

Operação: o app foi pensado para **um único processo uvicorn**. A trava que serializa as escritas da lista (`WRITE_LOCK` em `app/lista.py`) e os avisos em tempo real vivem na memória do processo; com vários workers, a ordem das inscrições e o "refresh" dos aparelhos deixariam de ser confiáveis. Não use `--workers`.

## Limitações deliberadas

- **A noite de jogo não tem autenticação.** Qualquer um com o link da tela principal controla a sessão. Rode na rede local ou, se for exposta, proteja pela frente (túnel com controle de acesso).
- **O app fica no ar o dia todo** para a lista de presença. A lista é aberta de propósito (qualquer um pode escolher qualquer nome, o grupo combina de não usar o de outra pessoa) e só as ações de admin têm senha (`ADMIN_SENHA`).
- Não integra com WhatsApp: a lista de confirmados é cadastrada à mão.
- Registra só quem venceu cada partida, não o placar.
- Uma sessão ativa por vez, banco SQLite local.

## Licença

MIT — veja [LICENSE](LICENSE).
