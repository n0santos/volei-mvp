# Lista de presença: cada um coloca o nome, o app aplica as regras

## Por quê
O grupo joga segunda, quarta e sexta às 18:30, com no máximo 24 pessoas. Hoje a lista é uma enquete no WhatsApp, e a admin do grupo aplica as regras à mão: vagas de sócios e de não sócios, fechamento às 17h, desistências e suspensões. Dá trabalho e é fácil errar. A ideia é que cada jogador entre num link e coloque o próprio nome, e que o app faça a conta, substituindo a enquete.

Há pessoas mais velhas no grupo, então a tela precisa ser muito simples: letra grande, um botão principal, nada para configurar. A ordem de inscrição decide as vagas, então a lista precisa atualizar na hora em todos os celulares.

Em 17/09 uma inscrição automática foi pensada e arquivada, porque às vezes duas pessoas dividem uma vaga (uma chega cedo e sai, a outra assume). Aqui isso não é modelado: a admin resolve na hora de confirmar as faltas (ver Suspensão).

## Regras (do aviso da admin, 2026)
- Máximo de **24** jogadores por dia.
- **Sócios:** as posições 1 a 16 são garantidas, do 17º em diante ficam na espera de sócios.
- **Não sócios:** as posições 1 a 8 são garantidas, da 9 à 12 aguardam sobra das vagas de sócios. Nunca mais de 12 não sócios por dia.
- **Fechamento às 17h:**
  - Vagas de sócios que sobrarem vão para os não sócios da espera, até completar 24 (máximo de 12 não sócios).
  - Se houver menos de 8 não sócios, as vagas livres vão para a espera de sócios.
  - Conta de fechamento (S = sócios inscritos, N = não sócios inscritos, cada lista em ordem de inscrição): `n = min(N, 12, 24 − min(S, 16))` e `s = min(S, 24 − n)`. Entram os primeiros `s` sócios e os primeiros `n` não sócios.
- **Desistência:** com no mínimo 1h de antecedência (até 17:30). Quem desiste dá a vez ao próximo da respectiva lista.
- **Suspensão:** quem deu o nome e não foi fica sem poder se inscrever no **próximo jogo**.

## Objetivos
- Cada jogador se inscreve e desiste sozinho, pelo celular, em poucos toques.
- A lista e a posição de cada um atualizam na hora para todos.
- Às 17h a lista final aparece sozinha, já com as regras aplicadas. A admin não precisa postar nada.
- A lista final vira a pré-lista da sessão da noite, sem print de enquete.
- As faltas viram suspensão depois que a admin confirma.

## Fora do escopo / o que não fazer
- **Login de jogador.** A lista é aberta: qualquer um pode escolher qualquer nome. O Nico pede ao grupo para não marcar o nome de outra pessoa. Foi uma escolha consciente, contra o link pessoal por jogador.
- **Cadastro pelo próprio jogador.** Quem não está cadastrado vê "peça para a admin te cadastrar".
- **Notificações** (WhatsApp, push). Quem foi promovido da espera vê isso ao abrir a página.
- **Divisão de vaga** entre duas pessoas.
- **Critério de frequência mínima** para continuar no grupo. A admin mencionou isso, mas fica para depois.
- **Anti-objetivo:** qualquer passo a mais para o jogador (senha, formulário, escolher o nome toda vez). Se a tela ficar mais difícil que a enquete, falhou.

## Abordagens
- **Dentro do app atual, numa página nova `/lista` (escolhida).** Aproveita o cadastro de jogadores, o check-in da noite (de onde vêm as faltas), a atualização em tempo real por WebSocket e o deploy que já existe.
- **App separado ou Google Forms:** descartado. Seriam dois cadastros, e a ligação com o check-in, necessária para as suspensões, se perderia.
- **Proteção das ações de admin:**
  - **Senha de admin (escolhida):** reaproveita o login de árbitro (`ARBITRO_SENHA`).
  - **Tudo aberto:** descartado, porque com a suspensão valendo qualquer pessoa poderia suspender alguém ou se marcar como sócia.
- **Tela do jogador**, comparada em mockups:
  - **B, o celular lembra quem é você (escolhida pelo Nico).**
  - A (buscar o nome toda vez) e C (lista primeiro, botão embaixo) foram descartadas.

## Desenho

### Tela do jogador (`/lista`)
```
Vôlei qua 09/12 · 18:30
[ Lista fecha às 17:00 (faltam 3h12) ]
Olá, Maria Helena 👋   não sou eu
┌──────────────────────────┐
│       ✋ VOU HOJE         │   (ou DESISTIR, se já está na lista)
└──────────────────────────┘
Você é a 12ª dos sócios · garantido
SÓCIOS (11/16)
 1. Carlos            garantido
 ...
NÃO SÓCIOS (9)
 8. Bruno             garantido
 9. Paula             aguarda sobra
```
- **Primeira vez no celular:**
  - A pessoa busca o próprio nome digitando as primeiras letras (só jogadores ativos) e toca nele.
  - Se o jogador ainda não tem sócio/não sócio definido, a tela pergunta "Você é sócio(a) do clube?" com dois botões grandes. Responde só uma vez, e depois só a admin muda.
  - O celular guarda o jogador escolhido (`localStorage`). "não sou eu" limpa e volta à busca.
- **Botão principal:**
  - **VOU HOJE** quando a pessoa não está na lista.
  - **DESISTIR** quando está, com confirmação ("Tem certeza? Sua vaga vai para o próximo").
- **Quando não há botão:**
  - Depois das 17:30, quem está na lista vê "Não dá mais para desistir pelo app. Fale com a admin".
  - Quem está suspenso vê "Você está suspenso(a) neste jogo" no lugar do botão.
- **Etiquetas:** cada linha mostra posição, nome e uma etiqueta.
  - Antes das 17h: sócios 1–16 **garantido**, 17+ **espera**; não sócios 1–8 **garantido**, 9–12 **aguarda sobra**, 13+ **espera**.
  - Depois das 17h: **confirmado** ou **espera N** (a posição na fila).
  - O nome do próprio jogador fica destacado na lista.
- **Visual:** letra grande, contraste alto, cabe em 360px. Os botões ocupam a largura toda e têm pelo menos 56px de altura.
- **Tempo real:** a página escuta um canal WebSocket próprio da lista e busca o estado de novo a cada "refresh", como a tela da sessão faz hoje.

### Dias e horários
- **Dias:** segunda, quarta e sexta, às 18:30. O fechamento é às 17:00 e o prazo de desistência às 17:30. Tudo no fuso `America/Sao_Paulo`, em constantes fáceis de mudar.
- **Abertura:** a lista de cada dia de jogo abre às **10:00 do próprio dia** (decisão do Nico). Antes disso não dá para se inscrever.
- **Lista "atual" (`/lista`):** é a do dia de jogo de hoje até as 21:00, e depois a do próximo dia de jogo não cancelado. Assim a admin pode começar a sessão na quadra. Antes das 10:00, a página mostra "A lista de qua 09/12 abre às 10:00", sem botão.
- **Dias anteriores:** cada dia tem seu endereço (`/lista/AAAA-MM-DD`). A admin acessa os dias passados por um link "dias anteriores" (últimos 14 dias), que é onde confirma as faltas. *(Escolha de Claude.)*
- **Dia cancelado:** a admin pode marcar um dia como "sem jogo", por exemplo num feriado. A página mostra "Sem jogo neste dia" e a lista atual pula para o dia seguinte. *(Escolha de Claude: sem isso, a suspensão de "próximo jogo" cairia num feriado.)*
  - As inscrições do dia cancelado ficam guardadas, mas não contam. Se a admin desfizer o cancelamento, elas voltam como estavam.
  - Suspensões que caíam nesse dia passam para o próximo dia de jogo não cancelado.

### A corrida das 10h
Os não sócios têm disputado as vagas: às vezes, nos primeiros 10 segundos depois da abertura, as vagas já foram preenchidas. Então a abertura precisa ser justa até o segundo:
- **Quem decide a ordem é o servidor.** Vale a hora em que o pedido chega, gravada com microssegundos (empate pelo id da inscrição). O relógio do celular não conta.
  - Um pedido que chega antes das 10:00:00 é recusado, mesmo que a página tenha sido adulterada.
- **Um toque às 10h.** Escolher o nome e responder se é sócio pode (e deve) ser feito antes das 10h.
  - Antes da abertura, o botão VOU HOJE já aparece, desabilitado, com contagem regressiva ("abre em 0:42").
  - Ele se habilita sozinho às 10:00:00 pela hora do servidor: a página calcula a diferença entre o relógio do celular e o do servidor. Não é preciso recarregar a página.
- **Sem inscrição duplicada.** Dois toques rápidos ou dois celulares com o mesmo nome no mesmo instante geram uma inscrição só, garantida pelo banco e não só pelo código.
- **Aguentar o pico.** São umas 40 pessoas abrindo a página e se inscrevendo no mesmo minuto, numa VM de 1 GB.
  - A página junta os avisos de atualização que chegam em sequência: no máximo uma busca a cada 0,5s.
  - A resposta da inscrição já traz a lista atualizada.
- **Limite aceito:** a diferença de rede entre celulares (4G versus Wi-Fi) continua existindo. O app não tenta compensar isso.

### Inscrições e cálculo
- **Registro:** cada inscrição guarda jogador, dia, horário de entrada e horário de desistência (vazio se não desistiu). Uma pessoa tem no máximo uma inscrição ativa por dia. Se ela se inscrever de novo depois de desistir, vai para o fim da fila.
- **Sócio ou não:** fica no jogador (`Player.is_member`, que pode ser vazio = ainda não respondeu). A lista em que a inscrição cai é a do momento da inscrição.
- **Cálculo:** as posições e etiquetas são **sempre recalculadas** a partir das inscrições, por uma função pura (sem banco), com testes. Nada de guardar "lista final" à parte.
- **Fechamento:** às 17h a conta de fechamento define os confirmados. Depois disso:
  - **Inscrição depois das 17h:** se houver vaga (menos de 24 confirmados e, para não sócio, menos de 12 não sócios), entra confirmada na hora. Se não houver, vai para o fim da espera da sua lista. Nunca tira a vaga de um confirmado. *(Escolha de Claude: ninguém perde nada quando há vaga sobrando.)*
  - **Desistência entre 17:00 e 17:30:** o próximo da espera da mesma lista entra. Se ela estiver vazia, entra o próximo da outra lista, respeitando o máximo de 12 não sócios e de 24 no total.
  - A função repassa os eventos em ordem de horário (inscrições e desistências até 17h, depois o fechamento, depois os eventos seguintes).
- **Desistência pelo jogador:** só até 17:30 para quem está confirmado. Quem está só na espera pode sair a qualquer hora. Depois das 17:30, só a admin tira um confirmado, e aí vale a mesma regra de promoção.
- **Sócio na inscrição:** a inscrição guarda se a pessoa era sócia no momento em que se inscreveu. Se a admin mudar isso depois, as inscrições já feitas não mudam de lista.

### Ligação com a noite de jogo
- **Data na sessão:** `Session` ganha `game_date` (opcional).
- **Sessão automática (pedido do Nico, 07/12):** num dia de jogo não cancelado, entre 17:00 e 21:00, o primeiro acesso a `/api/sessions/active` (tela da sessão) ou a `/api/lista` cria sozinho a sessão do dia com a lista fechada, se ainda não existir sessão com aquele `game_date`. Não há tarefa agendada: é criada no primeiro acesso. Uma sessão especial criada à mão antes das 17:00 não é tocada.
- **Botão de admin (reserva):** a partir das 17h, a `/lista` mostra para a admin o botão **"Começar a sessão de hoje com esta lista"**. Ele cria a sessão do dia (`game_date` = o dia) com os confirmados como pré-lista, usando a mesma lógica do `POST /api/sessions` com `player_ids`. *(Escolha de Claude.)*
- **Sessão criada pelo diálogo normal:** se for criada num dia de jogo, também recebe `game_date` = hoje.
- **Mudanças depois de a sessão existir:**
  - Quem é promovido da espera entra na pré-lista da sessão do dia (`expected`).
  - Quem sai da lista e ainda não chegou sai da pré-lista.
  *(Escolha de Claude.)*
- **Faltas:**
  - **Quem entra no aviso:** depois do jogo, a `/lista` do dia mostra para a admin "Faltaram?" com quem estava confirmado e nunca teve "Chegou" marcado na sessão daquele dia. Quem chegou e depois foi embora (`left`) conta como presente.
  - **Que sessão vale:** a última criada com aquele `game_date`. Se não houver nenhuma, o aviso não aparece e ninguém é marcado.
  - **Confirmação:** a admin confirma (ou desmarca) uma por uma.
  - **Efeito:** cada falta confirmada suspende a pessoa no próximo dia de jogo não cancelado cuja lista ainda não fechou no momento da confirmação. Se a admin confirmar tarde, a suspensão vai para o próximo jogo ainda aberto e não se perde. Se a pessoa já estava inscrita nele, a inscrição é cancelada como uma desistência (o próximo da espera sobe). *(Escolha de Claude.)*
  - **Desfazer:** a admin pode desconfirmar uma falta, o que tira a suspensão.
  - **Quem fica de fora do aviso:** quem desistiu a tempo e quem nunca foi confirmado (ficou na espera).

### Admin
- **Login:**
  - Mesmo mecanismo do login de árbitro em `app/arbitro.py`, mas com **senha e cookie próprios** (`ADMIN_SENHA`, cookie `admin`, 180 dias), para que os árbitros do torneio não virem admins da lista. Sem `ADMIN_SENHA` definida (desenvolvimento, testes), nada é bloqueado, como acontece com o árbitro. *(Escolha de Claude: refina a opção "reaproveitar o login de árbitro" aprovada pelo Nico.)*
  - Na `/lista`, um link discreto "Entrar como admin" no rodapé. A tela principal ganha o mesmo link perto de ⚙ Jogadores.
- **Ações protegidas:**
  - Mudar sócio/não sócio depois da primeira resposta.
  - Tirar alguém da lista depois das 17:30.
  - Marcar dia sem jogo.
  - Começar a sessão com a lista.
  - Confirmar faltas.
  - Tirar uma suspensão.
- **O que continua aberto:** inscrição e desistência (até 17:30) e as rotas da noite de jogo, que seguem como hoje.
- **Tela ⚙ Jogadores:** ganha a coluna sócio/não sócio. Editar essa coluna exige login de admin.

## Restrições
- **Stack:** FastAPI, SQLAlchemy e SQLite, como o resto do app. Colunas novas em bancos existentes entram por `add_missing_columns()` em `database.py`. Tabelas novas entram por `create_all()`.
- **Fuso:** o Docker usa `python:3.12-slim`. Para `zoneinfo` funcionar, adicionar a dependência `tzdata`.
- **Concorrência:** a ordem de inscrição vem do horário do servidor no momento do registro, nunca do celular.
- **Hospedagem:** a VM tem 1 GB e o app agora fica no ar o dia todo. Nada de tarefas pesadas em segundo plano. O "fechamento às 17h" é só a hora usada no cálculo, não um job agendado.

## Fica para quem implementar
- Nomes de tabelas, rotas e o formato da API.
- O layout exato dentro do desenho acima.
- Como o canal WebSocket da lista convive com o de sessões.
- Mensagens de erro e textos menores.
