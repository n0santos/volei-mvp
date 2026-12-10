// Página do jogador da lista de presença (/lista e /lista/AAAA-MM-DD).
const ME_KEY = "volei.me";
const API_URL = location.pathname.replace(/^\/lista/, "/api/lista").replace(/\/$/, "");
const FETCH_GAP_MS = 500;      // no máximo uma busca a cada 0,5s
const RELOAD_MS = 60000;       // vira etiquetas no fechamento/fim da desistência sem aviso do servidor
const FAST_TICK_WINDOW_MS = 120000;
const REQUEST_TIMEOUT_MS = 20000;  // um pedido parado não pode travar as atualizações (no pico das 10h a resposta pode levar alguns segundos)
const OFFSET_SAMPLES = 5;
const PLAYERS_RETRY_MS = 3000;
const PLAYERS_REFRESH_MS = 10000;  // busca sem resultado: relê os jogadores no máximo a cada 10s

let data = null;               // último JSON de /api/lista
let dataRev = -1, dataBoot = null;  // revisão do JSON aceito (para descartar respostas atrasadas)
let offset = 0;                // hora do servidor − Date.now()
let offsetSamples = [];        // últimas medidas (cada uma é um limite inferior: a resposta demorou)
let players = null;            // /api/lista/jogadores
let me = Number(localStorage.getItem(ME_KEY)) || null;
let inFlight = false;          // inscrição/desistência em andamento
let shownPhase = null;         // fase desenhada em #action
let loginActive = null;        // /api/admin: há senha de admin configurada? (null = ainda não sei)
let loginOpen = false;         // formulário de senha aberto no rodapé
let faltas = [];               // "Faltaram?" do dia (só admin)
let faltasSeq = 0;
let diasOpen = false;          // lista "dias anteriores" aberta
let dias = [];

const $ = id => document.getElementById(id);

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
  }[c]));
}

function normalize(s) {
  return String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}

async function api(url, options={}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), REQUEST_TIMEOUT_MS);
  let r;
  try {
    r = await fetch(url, {headers: {"Content-Type":"application/json"}, signal: ctrl.signal, ...options});
  } catch (e) {
    throw new Error("Sem conexão. Tente de novo.");
  } finally {
    clearTimeout(timer);
  }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(body.detail || "Erro, tente de novo");
    err.status = r.status;
    throw err;
  }
  return body;
}

// As datas do servidor vêm sem fuso, na hora de São Paulo. Todas são lidas como se
// fossem UTC e só comparadas entre si e com Date.now() + offset: o fuso do celular
// nunca entra na conta.
function serverMs(iso) {
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,3})\d*)?)?/.exec(iso);
  if (!m) return NaN;
  const ms = m[7] ? Number(m[7].padEnd(3, "0")) : 0;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0), ms);
}

const nowMs = () => Date.now() + offset;
const hhmm = iso => iso.slice(11, 16);
// "sex 11/12" de um "2026-12-11T..." (a lista do sábado abre na sexta).
const dayLabel = iso => {
  const d = new Date(`${iso.slice(0, 10)}T12:00:00`);
  return `${["dom", "seg", "ter", "qua", "qui", "sex", "sáb"][d.getDay()]} ${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
};

// Cada JSON traz a revisão da lista (`rev`), que o servidor aumenta a cada mudança: vale o de
// revisão mais alta, e um que chega atrasado com revisão menor é descartado. `boot` muda quando
// o servidor reinicia (a revisão recomeça do zero), e aí o novo sempre vale.
// `fromGet`: só as buscas (GET) medem o offset do relógio. O server_now de um POST ou de um
// aviso é a chegada do pedido de alguém, e chega depois do tempo da gravação. Cada medida
// subestima a hora do servidor pelo atraso da resposta, então vale a maior das últimas: o
// botão nunca habilita antes das 10:00.
function accept(payload, fromGet = false) {
  if (fromGet) {
    offsetSamples = [...offsetSamples, serverMs(payload.server_now) - Date.now()].slice(-OFFSET_SAMPLES);
    offset = Math.max(...offsetSamples);
  }
  if (payload.boot === dataBoot && payload.rev < dataRev) return;  // mais velho que o que está na tela
  dataBoot = payload.boot;
  dataRev = payload.rev;
  if (!("admin" in payload)) payload = {...payload, admin: data ? data.admin : false};  // o aviso é igual para todos
  data = payload;
  if (players) $("loadError").classList.add("hidden");
  render();
}

// ---------- busca do estado (agrupada) ----------
let lastFetch = 0, fetchTimer = null, fetching = false, fetchAgain = false;

function scheduleFetch() {
  if (fetching) { fetchAgain = true; return; }
  if (fetchTimer) return;
  fetchTimer = setTimeout(doFetch, Math.max(0, lastFetch + FETCH_GAP_MS - Date.now()));
}

async function doFetch() {
  fetchTimer = null;
  fetching = true;
  lastFetch = Date.now();
  try {
    accept(await api(API_URL), true);
    ensurePlayers();
    refreshAdminData();
  } catch (e) {
    if (!data) showLoadError(e.status === 422 || e.status === 404 ? "Endereço de lista inválido" : "Sem conexão. Tentando de novo…");
  } finally {
    fetching = false;
    if (fetchAgain) { fetchAgain = false; scheduleFetch(); }
  }
}

function showLoadError(msg) {
  $("loadError").textContent = msg;
  $("loadError").classList.remove("hidden");
}

// ---------- WebSocket ----------
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/lista`);
  ws.onopen = () => scheduleFetch();  // pode ter perdido avisos enquanto estava fora
  ws.onmessage = e => {
    let msg;
    try { msg = JSON.parse(e.data); } catch (_) { return; }
    // A lista já vem no aviso: mostra sem pedir de novo ao servidor (no pico das 10h, 50 celulares
    // buscando a lista a cada inscrição travavam o servidor). Aviso de outro dia, ou sem a lista: busca.
    if (msg.type === "list" && msg.data && data && msg.data.day === data.day) {
      accept(msg.data);
      ensurePlayers();
      if (data.admin) refreshAdminData();
    } else if (msg.type === "list" || msg.type === "refresh") {
      scheduleFetch();
    }
  };
  ws.onclose = () => setTimeout(connectWS, 2000);
}

// ---------- quem sou eu ----------
function myPlayer() {
  return players && me ? players.find(p => p.id === me) : null;
}

function forgetMe() {
  me = null;
  shownPhase = null;
  localStorage.removeItem(ME_KEY);
  $("search").value = "";
  setError("");
  render();
}

function choose(id) {
  me = id;
  shownPhase = null;
  localStorage.setItem(ME_KEY, String(id));
  setError("");
  render();
}

function renderResults() {
  const q = normalize($("search").value);
  const box = $("results");
  if (!q || !players) { box.innerHTML = ""; return; }
  const hits = players.filter(p => {
    const n = normalize(p.name);
    return n.startsWith(q) || n.split(/\s+/).some(w => w.startsWith(q));
  });
  if (!hits.length) refreshPlayers();  // pode ter sido cadastrado(a) depois que a página abriu
  box.innerHTML = hits.length
    ? hits.map(p => `<button class="result" type="button" data-id="${p.id}">${esc(p.name)}</button>`).join("")
    : `<div class="empty">Não achou seu nome? Peça para a admin te cadastrar.</div>`;
}

async function answerMember(isMember) {
  const buttons = [...document.querySelectorAll("#action button")];
  buttons.forEach(b => b.disabled = true);
  try {
    const r = await api(`/api/players/${me}/socio`, {method: "POST", body: JSON.stringify({is_member: isMember})});
    const p = myPlayer();
    if (p) p.is_member = r.is_member;
    setError("");
  } catch (e) {
    setError(e.message);
    await loadPlayers().catch(() => {});
  } finally {
    shownPhase = null;
    render();
  }
}

// ---------- botão principal ----------
function myEntry() {
  if (!data || !me) return null;
  return [...data.members, ...data.others].find(e => e.player_id === me) || null;
}

function phase() {
  const p = myPlayer();
  if (p.is_member === null || p.is_member === undefined) return "member?";
  if (data.cancelled) return "cancelled";
  if (data.suspended_ids.includes(me)) return "suspended";
  const now = nowMs();
  const entry = myEntry();
  if (entry) {
    if (entry.label === "confirmado" && now >= serverMs(data.withdraw_until) && !data.admin) return "locked";
    return "withdraw";
  }
  if (now >= serverMs(data.game_at)) return "over";
  if (now < serverMs(data.opens_at)) return "countdown";
  return "signup";
}

function countdownText() {
  const left = Math.max(0, Math.ceil((serverMs(data.opens_at) - nowMs()) / 1000));
  const h = Math.floor(left / 3600), m = Math.floor(left % 3600 / 60), s = left % 60;
  const ss = String(s).padStart(2, "0");
  return h ? `abre em ${h}:${String(m).padStart(2, "0")}:${ss}` : `abre em ${m}:${ss}`;
}

// Redesenha só quando a fase muda: um botão recriado a cada aviso do servidor
// (vários por segundo às 10h) poderia engolir o toque.
function renderAction() {
  const ph = phase();
  if (ph === shownPhase) return;
  shownPhase = ph;
  const box = $("action");
  const notice = text => `<div class="notice">${esc(text)}</div>`;
  switch (ph) {
    case "member?":
      box.innerHTML = `<div class="question">Você é sócio(a) do clube?</div>
        <button class="big go" type="button" data-member="1">Sim, sou sócio(a)</button>
        <button class="big neutral" type="button" data-member="0">Não sou sócio(a)</button>`;
      break;
    case "cancelled": box.innerHTML = notice("Sem jogo neste dia"); break;
    case "suspended": box.innerHTML = notice("Você está suspenso(a) neste jogo"); break;
    case "locked": box.innerHTML = notice("Não dá mais para desistir pelo app. Fale com a admin"); break;
    case "over": box.innerHTML = notice("A lista deste jogo já foi encerrada"); break;
    case "withdraw":
      box.innerHTML = `<button id="mainBtn" class="big no" type="button">DESISTIR</button>`;
      break;
    case "countdown":
      box.innerHTML = `<button id="mainBtn" class="big go" type="button" disabled>✋ VOU HOJE<span id="countdown" class="countdown">${countdownText()}</span></button>`;
      break;
    case "signup":
      box.innerHTML = `<button id="mainBtn" class="big go" type="button">✋ VOU HOJE</button>`;
      break;
  }
  if (inFlight && $("mainBtn")) $("mainBtn").disabled = true;
}

function labelText(e) {
  return data.closed && e.label === "espera" && e.wait_position ? `espera ${e.wait_position}` : e.label;
}

function renderStatus() {
  const entry = myEntry();
  const p = myPlayer();
  let text = "";
  if (entry) {
    const fem = p && p.gender === "F";
    const ord = `${fem ? "a" : "o"} ${entry.position}${fem ? "ª" : "º"}`;
    text = `Você é ${ord} dos ${entry.member ? "sócios" : "não sócios"} · ${labelText(entry)}`;
  } else if (!data.cancelled && ["signup", "countdown"].includes(shownPhase)) {
    text = "Você ainda não está na lista";
  }
  $("status").textContent = text;
}

async function act(kind) {
  const btn = $("mainBtn");
  if (!btn || inFlight) return;
  if (kind === "desistir" && !confirm("Tem certeza? Sua vaga vai para o próximo.")) return;
  inFlight = true;
  btn.disabled = true;
  setError("");
  try {
    accept(await api(`/api/lista/${data.day}/${kind}`, {method: "POST", body: JSON.stringify({player_id: me})}));
  } catch (e) {
    if (kind === "inscrever" && e.status === 404) {  // jogador desativado ou apagado
      inFlight = false;
      forgetMe();
      setError(e.message);
      return;
    }
    setError(e.message);
    scheduleFetch();  // ex.: 409 "já está na lista" — mostra o estado real
  } finally {
    inFlight = false;
    shownPhase = null;
    if (data) render();
  }
}

// Com jogador escolhido o erro aparece abaixo do botão; sem ele (ex.: 404 que limpou
// volei.me), abaixo da busca.
function setError(msg) {
  for (const id of ["error", "pickError"]) $(id).classList.add("hidden");
  if (!msg) return;
  const el = $(me ? "error" : "pickError");
  el.textContent = msg;
  el.classList.remove("hidden");
}

// ---------- cabeçalho e lista ----------
function renderBanner() {
  const b = $("banner");
  const now = nowMs();
  let text = "";
  if (!data.cancelled) {
    if (now < serverMs(data.opens_at)) {
      const sameDay = data.opens_at.slice(0, 10) === data.day;
      text = `A lista de ${data.weekday_label} abre ${sameDay ? "" : `${dayLabel(data.opens_at)} `}às ${hhmm(data.opens_at)}`;
    } else if (now < serverMs(data.closes_at)) {
      const mins = Math.max(0, Math.ceil((serverMs(data.closes_at) - now) / 60000));
      text = `Lista fecha às <b>${hhmm(data.closes_at)}</b> (faltam ${Math.floor(mins / 60)}h${String(mins % 60).padStart(2, "0")})`;
    }
  }
  b.innerHTML = text;
  b.classList.toggle("hidden", !text);
}

// Seções de cada lista, na ordem em que aparecem; a rede entra antes de cada seção que não tem vaga.
const NETS = { "aguarda sobra": "Se sobrar vaga dos sócios", "espera": "Lista de espera" };

function section(e) {
  return ["garantido", "confirmado"].includes(e.label) ? "ok" : e.label;
}

function rows(entries) {
  if (!entries.length) return `<div class="empty">Ninguém ainda</div>`;
  let prev = "ok";
  const items = entries.map(e => {
    const sec = section(e);
    const net = sec !== prev && NETS[sec] ? `<li class="net" role="presentation">${NETS[sec]}</li>` : "";
    prev = sec;
    const mine = e.player_id === me;
    // A etiqueta só aparece quando diz algo que a rede não diz (a posição na espera, depois do fechamento).
    const label = labelText(e);
    const tag = sec !== "ok" && label !== e.label ? `<span class="tag">${esc(label)}</span>` : "";
    const rm = data.admin
      ? `<button class="rm" type="button" data-remove="${e.player_id}" aria-label="Tirar ${esc(e.name)} da lista">✕</button>` : "";
    return `${net}<li class="row${mine ? " me" : ""}${sec !== "ok" ? " waiting" : ""}">
      <span class="num">${e.position}</span><span class="who">${esc(e.name)}</span>${e.staff ? `<span class="tag">funcionário</span>` : ""}${mine ? `<span class="you">você</span>` : ""}${tag}${rm}</li>`;
  });
  return `<ol class="roster">${items.join("")}</ol>`;
}

function renderLists() {
  const n = data.members.length, m = data.others.length;
  $("membersHead").textContent = `${n} ${n === 1 ? "nome" : "nomes"} · 16 vagas`;
  $("othersHead").textContent = `${m} ${m === 1 ? "nome" : "nomes"} · 8 a 12 vagas`;
  $("members").innerHTML = rows(data.members);
  $("others").innerHTML = rows(data.others);
}

function render() {
  if (data) {
    $("title").textContent = `Vôlei ${data.weekday_label} · ${hhmm(data.game_at)}`;
    renderBanner();
    renderLists();
    renderAdmin();
  }
  if (!players) return;
  if (me && !myPlayer()) {  // id guardado que não existe mais (ou foi desativado)
    me = null;
    localStorage.removeItem(ME_KEY);
  }
  const p = myPlayer();
  $("pick").classList.toggle("hidden", !!p);
  $("me").classList.toggle("hidden", !p);
  if (!p) { renderResults(); return; }
  $("myName").textContent = p.name;
  if (!data) return;
  renderAction();
  renderStatus();
}

// ---------- relógio ----------
// Só troca o texto da contagem; o botão é redesenhado apenas quando a fase muda
// (às 10:00:00 pela hora do servidor), para não engolir um toque.
let tickTimer = null;
function tick() {
  clearTimeout(tickTimer);
  let delay = 1000;
  if (data) {
    renderBanner();
    renderAdmin();  // o botão de começar a sessão aparece no fechamento sem nova busca
    if (myPlayer()) {
      const before = shownPhase;
      renderAction();
      if (shownPhase !== before) renderStatus();
      else if (shownPhase === "countdown") $("countdown").textContent = countdownText();
    }
    const left = serverMs(data.opens_at) - nowMs();
    if (left > 0) {
      delay = left <= FAST_TICK_WINDOW_MS ? 200 : 1000;
      delay = Math.min(delay, left + 1);  // acorda logo depois de 10:00:00.000
    }
  }
  ensurePlayers();
  if (!data && Date.now() - lastFetch > PLAYERS_RETRY_MS) scheduleFetch();  // a primeira busca falhou
  tickTimer = setTimeout(tick, delay);
}

async function loadPlayers() {
  players = await api("/api/lista/jogadores");
}

// Busca sem resultado: relê a lista de jogadores (no máximo a cada PLAYERS_REFRESH_MS).
let playersRefreshedAt = Date.now();
async function refreshPlayers() {
  if (!players || playersLoading || Date.now() - playersRefreshedAt < PLAYERS_REFRESH_MS) return;
  playersLoading = true;
  playersRefreshedAt = Date.now();
  try {
    players = await api("/api/lista/jogadores");
    render();
  } catch (e) { /* tenta de novo na próxima busca sem resultado */ }
  finally { playersLoading = false; }
}

// Sem a lista de jogadores não há busca nem botão: tenta de novo até conseguir.
let playersLoading = false, playersTriedAt = 0;
async function ensurePlayers() {
  if (players || playersLoading || Date.now() - playersTriedAt < PLAYERS_RETRY_MS) return;
  playersLoading = true;
  playersTriedAt = Date.now();
  try {
    await loadPlayers();
    if (data) $("loadError").classList.add("hidden");
    render();
  } catch (e) {
    showLoadError("Sem conexão. Tentando de novo…");
  } finally {
    playersLoading = false;
  }
}

// ---------- admin ----------
// Os blocos de admin só são redesenhados quando o HTML muda, para um aviso do servidor
// não trocar o botão debaixo do dedo.
function setHTML(el, html) {
  if (el.dataset.h === html) return;
  el.dataset.h = html;
  el.innerHTML = html;
}

function setAdminError(msg) {
  const el = $("adminError");
  el.textContent = msg || "";
  el.classList.toggle("hidden", !msg);
}

function renderFooter() {
  const known = !!data;
  $("loginLink").classList.toggle("hidden", !(known && !data.admin) || loginOpen);
  $("logoutLink").classList.toggle("hidden", !(known && data.admin && loginActive === true));
  $("loginForm").classList.toggle("hidden", !(known && !data.admin) || !loginOpen);
  if (known && data.admin) $("loginError").classList.add("hidden");
}

function renderAdmin() {
  renderFooter();
  const on = !!data.admin;
  $("admin").classList.toggle("hidden", !on);
  if (!on) return;
  const dis = inFlight ? " disabled" : "";
  const today = data.server_now.slice(0, 10);
  let controls = `<button class="adm" type="button" data-adm="cancelar"${dis}>${data.cancelled ? "Desfazer" : "Marcar sem jogo"}</button>`;
  if (!data.cancelled && data.day === today && nowMs() >= serverMs(data.closes_at)) {
    controls += `<button class="big go" type="button" data-adm="sessao"${dis}>Começar a sessão de hoje com esta lista</button>`;
  }
  controls += `<button class="linklike" type="button" data-adm="dias">${diasOpen ? "esconder dias anteriores" : "dias anteriores"}</button>`;
  setHTML($("adminControls"), controls);

  setHTML($("faltasBox"), faltas.length && absencesOpen()
    ? `<div class="adm-head">Faltaram?</div>
       <div class="adm-help">Marque quem deu o nome e não foi. A pessoa fica suspensa no próximo jogo.</div>` +
      faltas.map(f => `<label class="falta"><input type="checkbox" data-falta="${f.player_id}"${f.confirmada ? " checked" : ""}${dis}><span>${esc(f.name)}</span></label>`).join("")
    : "");

  setHTML($("diasBox"), diasOpen
    ? dias.map(d => `<a class="dia" href="/lista/${esc(d.day)}">${esc(d.weekday_label)}${d.cancelled ? " · sem jogo" : ""}</a>`).join("")
      || `<div class="empty">Nenhum dia</div>`
    : "");
}

// "Faltaram?" só depois do jogo: a partir da virada do dia (absences_from), na hora do servidor
// (o servidor também devolve vazio antes disso, e sem sessão).
function absencesOpen() {
  return !!data && nowMs() >= serverMs(data.absences_from);
}

async function loadFaltas() {
  const seq = ++faltasSeq;
  const day = data.day;
  if (!data.admin || !absencesOpen()) {
    faltas = [];
    return;
  }
  try {
    const r = await api(`/api/lista/${day}/faltas`);
    if (seq === faltasSeq && data && data.day === day) faltas = r;
  } catch (e) { /* mantém o que já está na tela */ }
  if (data) renderAdmin();
}

async function refreshAdminData() {
  if (!data) return;
  if (!data.admin) { faltas = []; dias = []; diasOpen = false; return; }
  if (loginActive === null) {
    try { loginActive = (await api("/api/admin")).login_ativo; } catch (e) { /* tenta na próxima busca */ }
  }
  loadFaltas();
}

// Uma ação de admin por vez, com o mesmo trava-toque da inscrição.
async function adminRun(fn) {
  if (inFlight) return;
  inFlight = true;
  setAdminError("");
  renderAdmin();
  let leaving = false;
  try {
    leaving = (await fn()) === "leaving";
  } catch (e) {
    setAdminError(e.message);
    if (e.status === 401) scheduleFetch();  // a sessão de admin expirou: os controles somem
  } finally {
    if (!leaving) { inFlight = false; if (data) render(); }
  }
}

function findEntry(id) {
  return [...data.members, ...data.others].find(e => e.player_id === id);
}

$("lists").addEventListener("click", e => {
  const b = e.target.closest("[data-remove]");
  if (!b || !data.admin) return;
  const id = Number(b.dataset.remove);
  const entry = findEntry(id);
  if (!entry || !confirm(`Tirar ${entry.name} da lista?`)) return;
  adminRun(async () => accept(await api(`/api/lista/${data.day}/remover`, {method: "POST", body: JSON.stringify({player_id: id})})));
});

$("adminControls").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  if (b.dataset.adm === "cancelar") {
    if (!data.cancelled && !confirm("Marcar este dia como sem jogo? A lista some para todo mundo.")) return;
    adminRun(async () => {
      const cancel = !data.cancelled, day = data.day;
      await api(`/api/lista/${day}/cancelar`, {method: "POST", body: JSON.stringify({cancelled: cancel})});
      // /lista pula um dia cancelado: vai para o endereço do dia, onde dá para desfazer.
      if (cancel && /^\/lista\/?$/.test(location.pathname)) {
        location.href = `/lista/${day}`;
        return "leaving";
      }
      scheduleFetch();
    });
  } else if (b.dataset.adm === "sessao") {
    adminRun(async () => {
      await api(`/api/lista/${data.day}/sessao`, {method: "POST"});
      location.href = "/";
      return "leaving";
    });
  } else if (b.dataset.adm === "dias") {
    diasOpen = !diasOpen;
    renderAdmin();
    if (diasOpen) {
      api("/api/lista/dias").then(r => { dias = r; renderAdmin(); })
        .catch(err => { diasOpen = false; setAdminError(err.message); renderAdmin(); });
    }
  }
});

$("faltasBox").addEventListener("change", e => {
  const box = e.target.closest("[data-falta]");
  if (!box) return;
  const id = Number(box.dataset.falta);
  const faltou = box.checked;
  if (inFlight) { box.checked = !faltou; return; }
  if (faltou) {
    const f = faltas.find(x => x.player_id === id);
    if (!confirm(`Confirmar que ${f ? f.name : "esta pessoa"} faltou? A pessoa fica suspensa no próximo jogo.`)) {
      box.checked = false;
      return;
    }
  }
  faltas = faltas.map(f => f.player_id === id ? {...f, confirmada: faltou} : f);
  adminRun(async () => {
    try {
      faltas = await api(`/api/lista/${data.day}/faltas`, {method: "POST", body: JSON.stringify({player_id: id, faltou})});
    } catch (err) {
      $("faltasBox").dataset.h = "";  // desfaz a marca que o toque deixou na caixa
      await loadFaltas();
      throw err;
    }
  });
});

$("loginLink").addEventListener("click", () => {
  loginOpen = true;
  renderFooter();
  $("senha").focus();
});

$("loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  if (inFlight) return;
  inFlight = true;
  $("loginError").classList.add("hidden");
  try {
    await api("/api/admin/login", {method: "POST", body: JSON.stringify({senha: $("senha").value})});
    $("senha").value = "";
    loginOpen = false;
    loginActive = true;
    scheduleFetch();  // o servidor passa a responder admin: true
  } catch (err) {
    $("loginError").textContent = err.message;
    $("loginError").classList.remove("hidden");
  } finally {
    inFlight = false;
    renderFooter();
  }
});

$("logoutLink").addEventListener("click", async () => {
  if (inFlight) return;
  inFlight = true;
  try {
    await api("/api/admin/logout", {method: "POST"});
    scheduleFetch();
  } catch (err) {
    setAdminError(err.message);
  } finally {
    inFlight = false;
  }
});

// ---------- eventos ----------
$("search").addEventListener("input", renderResults);
$("results").addEventListener("click", e => {
  const b = e.target.closest("[data-id]");
  if (b) choose(Number(b.dataset.id));
});
$("notMe").addEventListener("click", () => { forgetMe(); $("search").focus(); });
$("action").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  if (b.dataset.member !== undefined) answerMember(b.dataset.member === "1");
  else if (b.id === "mainBtn") act(shownPhase === "withdraw" ? "desistir" : "inscrever");
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { scheduleFetch(); tick(); }
});

connectWS();
scheduleFetch();
setInterval(scheduleFetch, RELOAD_MS);
render();
tick();  // tick() chama ensurePlayers(), que carrega os jogadores e tenta de novo se falhar
