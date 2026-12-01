# Tela da sessão: plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Partida no topo da tela da sessão; a lista de presença mostra só os presentes, a busca serve para marcar chegadas e os demais ficam numa seção recolhida.

**Architecture:** Só frontend: `app/templates/index.html`, `app/static/app.js` e `app/static/style.css`. O backend e a API não mudam. `renderAttendance()` passa a dividir os jogadores em dois grupos (presentes e os demais) e a desenhar cada um num container próprio.

**Tech Stack:** HTML, JS e CSS puros (sem framework). FastAPI só serve os arquivos. Conferência com Playwright (venv no scratchpad da sessão).

**Spec:** `docs/superpowers/specs/2026-12-01-tela-sessao-design.md`

## Global Constraints
- Nada muda no backend nem na API. `pytest` continua com 244 testes passando.
- Textos em português, iguais aos de hoje: "Chegou", "Chegou afinal", "Voltou", "Foi embora", "Gerar próxima partida", "+ Pessoa fora da lista".
- Título da seção recolhida: "Ausentes e quem já foi (N)".
- No celular, as linhas cabem em 360px de largura, sem rolagem horizontal.
- Sem commit de AI attribution. Commit e deploy só com autorização explícita do Nico.

## Review Focus
1. **Busca que não acha ninguém:** mostra "Ninguém encontrado." em vez de deixar a lista vazia.
2. **Sessão nova sem nenhum presente:** a lista de presentes mostra "Ninguém presente ainda — use a busca para marcar quem chegou." e a seção recolhida mostra todo mundo.
3. **Marcar "Foi embora" com a busca vazia:** a pessoa sai da lista de presentes e vai para a seção recolhida, sem limpar nada.
4. **Atualização vinda de outro aparelho (WebSocket) no meio de uma busca:** a busca digitada e o estado aberto ou fechado da seção recolhida são mantidos.
5. **Modo contra equipe:** o bloco `#versus` continua logo abaixo do cabeçalho da Presença e funcionando.

Não há testes de frontend no projeto. Cada item acima é conferido no passo de verificação da Task 2, com Playwright num servidor local.

---

### Task 1: Partida no topo e presença dividida

**Files:**
- Modify: `app/templates/index.html` (seções `#sessionPanel` e `#matchPanel`, por volta das linhas 92–136)
- Modify: `app/static/app.js` (`renderAttendance`, linhas 91–126; `setAttendance`, linhas 137–144)

**Interfaces:**
- Produces:
  - `#attendance`: presentes, ou resultados da busca.
  - `<details id="attendanceOthers"><summary id="othersSummary">…</summary><div id="othersList" class="player-grid"></div></details>`
  - `playerRow(p): string`: HTML de uma linha, a mesma marcação `.player` de hoje.

- [ ] **Step 1:** Em `index.html`, mover `<section id="matchPanel">` para antes de `<section id="sessionPanel">`. Logo depois de `#attendance`, adicionar o `<details id="attendanceOthers">` acima. Ele começa fechado.
- [ ] **Step 2:** Em `app.js`, extrair de `renderAttendance` a função `playerRow(p)`, com os mesmos botões por status. Reescrever `renderAttendance`:
  - **Sem busca:**
    - `#attendance` recebe os `arrived`, na ordem atual da lista.
    - `#othersList` recebe os demais.
    - `#othersSummary` = `Ausentes e quem já foi (N)`.
    - `#attendanceOthers` fica visível só com N > 0.
  - **Com busca:**
    - `#attendance` recebe todos que casam com o termo, de qualquer status.
    - `#attendanceOthers` fica escondido.
    - Sem resultado, mostra `<p class="muted">Ninguém encontrado.</p>`.
  - **Nenhum presente e sem busca:** `#attendance` mostra `<p class="muted">Ninguém presente ainda — use a busca para marcar quem chegou.</p>`.
  - Não recriar o `<details>`, só o conteúdo dele. Assim, o atributo `open` sobrevive a `refresh()`.
- [ ] **Step 3:** Em `setAttendance(id, status)`, quando `status === "arrived"` e a busca não estiver vazia, limpar `#attendanceSearch` antes do `refresh()` e devolver o foco a ela.
- [ ] **Step 4:** Rodar `timeout 300 .venv/bin/python -m pytest -q -p no:cacheprovider`. Esperado: 244 passed.
- [ ] **Step 5:** Commit (só com autorização): `git add app/templates/index.html app/static/app.js && git commit -m "Sessão: partida no topo, presença só com os presentes e o resto recolhido"`

### Task 2: Linhas compactas no celular e verificação

**Files:**
- Modify: `app/static/style.css` (`.player` nas linhas 99–111; media query da linha 174)

**Interfaces:**
- Consumes: as marcações `.player`, `#attendanceOthers` e `#othersSummary` da Task 1.

- [ ] **Step 1:** CSS:
  - **No celular (`max-width:700px`):**
    - `#attendance .player` e `#othersList .player` sem quebra de linha (`flex-wrap:nowrap`) e com `padding:6px 10px`.
    - O nome em uma linha, com `text-overflow:ellipsis`.
    - O texto `.muted` de status e partidas na mesma linha do nome, em fonte menor.
    - O botão com `flex:0 0 auto`.
  - **`#attendanceOthers summary`:** com cara de botão (cursor pointer, `padding:10px 0`, `font-weight:600`) e `margin-top:10px`.
  - **No computador:** o grid atual não muda.
- [ ] **Step 2: Verificar com Playwright.** Num servidor local (`DB_PATH=<cópia do volei.db> .venv/bin/uvicorn app.main:app --port 8765`), tirar capturas em 360×740 e 1280×900 de:
  - (a) sessão com partida em andamento;
  - (b) sessão sem partida;
  - (c) busca "ma";
  - (d) busca "zzz";
  - (e) seção recolhida aberta.

  Conferir os cinco itens do Review Focus:
  - Marcar "Chegou" pela busca limpa a busca.
  - "Foi embora" move a pessoa para a seção recolhida.
  - Um `refresh()` com a seção aberta a mantém aberta.

  Esperado: em (a), o painel da partida aparece primeiro na tela, e nenhuma captura de 360px tem rolagem horizontal.
- [ ] **Step 3:** Commit (só com autorização): `git add app/static/style.css && git commit -m "Presença: linhas compactas no celular"`
- [ ] **Step 4:** Deploy (só com autorização): backup do banco na VM, `zsh -ic 'deploy-volei'` e conferir `/` em produção com uma captura de 360px.
