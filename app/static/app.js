let sessionId = null;
let socket = null;
let state = null;

const $ = id => document.getElementById(id);

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(window._toast);
  window._toast = setTimeout(() => t.style.display = "none", 2200);
}

// Disables the buttons and shows `label` while the request runs, so a tap
// visibly registers and a second tap can't fire it twice.
async function busy(buttons, label, fn) {
  const saved = buttons.map(b => b.textContent);
  buttons.forEach(b => { b.disabled = true; b.textContent = label; });
  try {
    await fn();
  } catch(e) {
    toast(e.message);
  } finally {
    buttons.forEach((b, i) => { b.disabled = false; b.textContent = saved[i]; });
  }
}

async function api(url, options={}) {
  const r = await fetch(url, {
    headers: {"Content-Type":"application/json"},
    ...options
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || "Erro");
  return data;
}

// Login de admin: só a mudança de sócio/não sócio depende dele nesta tela.
let adminInfo = {admin: false, login_ativo: false};

function renderAdminBar() {
  const showLogin = !adminInfo.admin;
  $("adminLoginLink").classList.toggle("hidden", !showLogin || !$("adminLoginForm").classList.contains("hidden"));
  if (!showLogin) $("adminLoginForm").classList.add("hidden");
  $("adminLogoutLink").classList.toggle("hidden", !(adminInfo.admin && adminInfo.login_ativo));
}

async function loadAdmin() {
  try { adminInfo = await api("/api/admin"); } catch (e) { /* mantém o último estado */ }
  renderAdminBar();
}

async function loadPlayers() {
  const [ps] = await Promise.all([api("/api/players"), loadAdmin()]);
  $("masterPlayers").innerHTML = ps.map(p => {
    const label = p.is_member === true ? "Sócio" : p.is_member === false ? "Não sócio" : "?";
    const tag = adminInfo.admin
      ? `<button type="button" class="badge member-tag" data-socio="${p.id}" data-member="${p.is_member === true ? 0 : 1}" title="Alternar sócio / não sócio">${label}</button>`
      : `<span class="badge member-tag">${label}</span>`;
    // Funcionário só faz sentido para não sócio: a vaga dele segue a fila dos sócios.
    const staffLabel = p.staff ? "Funcionário" : "Não é funcionário";
    const staff = p.is_member !== false ? ""
      : adminInfo.admin
        ? `<button type="button" class="badge member-tag" data-staff="${p.id}" data-on="${p.staff ? 0 : 1}" title="Funcionário: a vaga segue a fila dos sócios">${staffLabel}</button>`
        : p.staff ? `<span class="badge member-tag">Funcionário</span>` : "";
    return `
    <div class="player">
      <div class="info">
        <div class="name">${esc(p.name)}</div>
        <div class="muted">${p.gender}</div>
      </div>
      ${staff}${tag}
    </div>
  `;
  }).join("");
}

$("masterPlayers").addEventListener("click", e => {
  const s = e.target.closest("[data-staff]");
  if (s) {
    busy([s], "…", async () => {
      await api(`/api/players/${s.dataset.staff}/funcionario`, {method: "POST", body: JSON.stringify({staff: s.dataset.on === "1"})});
      await loadPlayers();
    });
    return;
  }
  const b = e.target.closest("[data-socio]");
  if (!b) return;
  busy([b], "…", async () => {
    await api(`/api/players/${b.dataset.socio}/socio`, {method: "POST", body: JSON.stringify({is_member: b.dataset.member === "1"})});
    await loadPlayers();
  });
});

$("adminLoginLink").onclick = () => {
  $("adminLoginForm").classList.remove("hidden");
  $("adminLoginLink").classList.add("hidden");
  $("adminSenha").focus();
};
$("adminLoginForm").onsubmit = async e => {
  e.preventDefault();
  const btn = e.target.querySelector("button");
  await busy([btn], "…", async () => {
    await api("/api/admin/login", {method: "POST", body: JSON.stringify({senha: $("adminSenha").value})});
    $("adminSenha").value = "";
    $("adminLoginForm").classList.add("hidden");
    await loadPlayers();
  });
};
$("adminLogoutLink").onclick = async () => {
  try {
    await api("/api/admin/logout", {method: "POST"});
    await loadPlayers();
  } catch (e) { toast(e.message); }
};

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
  }[c]));
}

// Lowercase + strip accents, so "jose" finds "José" — useful with ~60
// names on the pre-list and phone keyboards that don't default to accents.
function normalize(s) {
  return String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

// ---------- próximo jogo (sem sessão ativa) ----------
// A sessão do jogo termina sozinha à meia-noite e a próxima só nasce quando a lista fecha;
// nesse intervalo a tela mostra o próximo jogo e quanto falta para a lista abrir/fechar.
let nextGame = null, nextGameOffset = 0, nextGameTimer = null, nextGameRetried = null;
const serverTime = iso => new Date(iso.slice(0, 19)).getTime();  // hora de São Paulo, sem fuso
const hhmm = iso => iso.slice(11, 16);
const dayLabel = iso => {
  const d = new Date(`${iso.slice(0, 10)}T12:00:00`);
  return `${["dom", "seg", "ter", "qua", "qui", "sex", "sáb"][d.getDay()]} ${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
};

function untilText(ms) {
  const left = Math.max(0, Math.ceil(ms / 1000));
  const d = Math.floor(left / 86400), h = Math.floor(left % 86400 / 3600), m = Math.floor(left % 3600 / 60), s = left % 60;
  const two = n => String(n).padStart(2, "0");
  return d ? `${d}d ${h}h${two(m)}` : h ? `${h}h${two(m)}min` : `${m}min${two(s)}s`;
}

function renderNextGame() {
  if (!nextGame) return;
  const g = nextGame, now = Date.now() + nextGameOffset;
  $("nextGameWhen").textContent = `${g.weekday_label} · ${hhmm(g.game_at)}`;
  const openDay = g.opens_at.slice(0, 10) === g.day ? "" : `${dayLabel(g.opens_at)} `;
  let text;
  if (g.cancelled) text = "Sem jogo neste dia";
  else if (now < serverTime(g.opens_at)) text = `A lista abre ${openDay}às ${hhmm(g.opens_at)} · faltam ${untilText(serverTime(g.opens_at) - now)}`;
  else if (now < serverTime(g.closes_at)) text = `Lista aberta · fecha às ${hhmm(g.closes_at)} (faltam ${untilText(serverTime(g.closes_at) - now)})`;
  else text = "A lista fechou: a sessão começa no próximo acesso";
  $("nextGameStatus").textContent = text;
  // Uma vez só por dia: se a sessão não nascer (ex.: já existe uma do dia), não fica repetindo.
  if (!g.cancelled && now >= serverTime(g.closes_at) && nextGameRetried !== g.day) {
    nextGameRetried = g.day;
    loadActive().catch(() => {});
  }
}

async function showNextGame() {
  nextGame = await api("/api/lista");
  nextGameOffset = serverTime(nextGame.server_now) - Date.now();
  $("nextGame").classList.remove("hidden");
  renderNextGame();
  clearInterval(nextGameTimer);
  nextGameTimer = setInterval(renderNextGame, 1000);
}

function hideNextGame() {
  clearInterval(nextGameTimer);
  nextGame = null;
  $("nextGame").classList.add("hidden");
}

// Celular que ficou com a aba aberta desde o jogo: ao voltar para ela, confere se a sessão mudou.
document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible") return;
  try {
    const s = await api("/api/sessions/active");
    if ((s ? s.id : null) !== sessionId) location.reload();
  } catch (e) { /* sem conexão: fica como está */ }
});

async function loadActive() {
  const s = await api("/api/sessions/active");
  if (!s) { await showNextGame(); return; }
  hideNextGame();
  sessionId = s.id;
  $("sessionName").textContent = s.name;
  $("sessionPanel").classList.remove("hidden");
  $("setup").classList.add("hidden");
  $("attendanceSearch").value = "";
  connectWS();
  await refresh();
}

function connectWS() {
  if (socket) socket.close();
  const proto = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${location.host}/ws/${sessionId}`);
  socket.onmessage = e => refresh();
}

async function refresh() {
  if (!sessionId) return;
  state = await api(`/api/sessions/${sessionId}`);
  renderAttendance();
  renderVersus();
  renderMatch();
}

function renderAttendance() {
  const ps = state.players;
  const arrived = ps.filter(p => p.status === "arrived").length;
  const active = ps.filter(p => ["arrived"].includes(p.status)).length;
  $("counts").textContent = `${arrived} presentes · ${state.match_count} partidas registradas`;

  // Counts above always reflect everyone, not just what the search matches.
  const term = normalize($("attendanceSearch").value.trim());
  const visible = term ? ps.filter(p => normalize(p.name).includes(term)) : ps;

  const others = $("attendanceOthers");
  if (term) {
    $("attendance").innerHTML = visible.length
      ? visible.map(playerRow).join("")
      : '<p class="muted">Ninguém encontrado.</p>';
    others.classList.add("hidden");
    return;
  }
  // Without a search only the people here are listed: they are the ones the
  // organizer marks as gone between games. Everyone else sits folded below and
  // comes back through the search when they arrive. Only the contents are
  // redrawn, so the fold keeps its open/closed state across refreshes.
  const here = ps.filter(p => p.status === "arrived");
  const rest = ps.filter(p => p.status !== "arrived");
  $("attendance").innerHTML = here.length
    ? here.map(playerRow).join("")
    : '<p class="muted">Ninguém presente ainda — use a busca para marcar quem chegou.</p>';
  $("othersSummary").textContent = `Ausentes e quem já foi (${rest.length})`;
  $("othersList").innerHTML = rest.map(playerRow).join("");
  others.classList.toggle("hidden", !rest.length);
}

function playerRow(p) {
  let action = "";
  if (p.status === "expected") {
    action = `<button onclick="setAttendance(${p.id},'arrived')" class="primary">Chegou</button>`;
  } else if (p.status === "arrived") {
    action = `<button onclick="setAttendance(${p.id},'left')">Foi embora</button>`;
  } else if (p.status === "absent") {
    action = `<button onclick="setAttendance(${p.id},'arrived')">Chegou afinal</button>`;
  } else {
    action = `<button onclick="setAttendance(${p.id},'arrived')">Voltou</button>`;
  }
  return `
    <div class="player status-${p.status}">
      <div class="info">
        <div class="name"><span class="nm">${esc(p.name)}</span>
          <span class="badge">${p.gender}</span>
          ${p.outside_streak >= 1 ? `<span class="badge wait">espera ${p.outside_streak}</span>` : ''}
        </div>
        <div class="muted">
          ${p.status === "arrived" ? "" : `${statusText(p.status)} · `}${p.matches} partidas
        </div>
      </div>
      ${action}
    </div>`;
}

function statusText(s) {
  return ({
    expected:"Pré-lista",
    arrived:"Presente",
    absent:"Faltou",
    left:"Foi embora"
  })[s] || s;
}

async function setAttendance(id, status) {
  try {
    await api(`/api/sessions/${sessionId}/attendance/${id}`, {
      method:"PATCH", body:JSON.stringify({status})
    });
    // Arrivals come one after another through the search: clear it for the next.
    const search = $("attendanceSearch");
    if (status === "arrived" && search.value) { search.value = ""; search.focus(); }
    await refresh();
  } catch(e) { toast(e.message); }
}

// While a match is only proposed or running it has not been counted yet, so
// each player's streaks still describe the situation that got them picked.
function pickReason(id) {
  const p = (state.players || []).find(x => x.id === id);
  if (!p) return null;
  if (p.playing_streak >= 2)
    return {text:`${p.playing_streak + 1}ª seguida — liberado por falta de gente`, alert:true};
  if (p.outside_streak > 0)
    return {text:`esperou ${p.outside_streak}`, alert:false};
  if (p.playing_streak > 0)
    return {text:"jogou a anterior", alert:false};
  if (p.matches > 0)
    return {text:`${p.matches} partidas`, alert:false};
  return {text: p.arrival_order ? `chegou em ${p.arrival_order}º` : "ainda não jogou", alert:false};
}

function drawSummary(m) {
  const onCourt = m.teams.A.concat(m.teams.B);
  const present = (state.players || []).filter(p => p.status === "arrived").length;
  if (!present) return "";
  const repeated = onCourt.filter(p => {
    const s = (state.players || []).find(x => x.id === p.id);
    return s && s.playing_streak > 0;
  }).length;
  let line = `${present} presentes · ${onCourt.length} em quadra · ${present - onCourt.length} de fora`
    + ` · ${repeated} repetiram da anterior`;
  // Said up front, because "why is that person playing again?" is the question
  // the draw always gets asked. Only the people on the bench can replace the
  // ones on court, so any shortfall has to be covered by repeating someone.
  const unavoidable = Math.max(0, onCourt.length - (present - onCourt.length));
  if (unavoidable > 0) {
    line += ` — com ${present} presentes, ${unavoidable} ${unavoidable === 1 ? "repetição é inevitável" : "repetições são inevitáveis"} na próxima`;
  }
  return line;
}

// "Against a team" nights: pick the opponent (defaults to the one after the
// last match) and how many people its side is short of.
let versusKey = null;
let versusOpponent = null;

function renderVersus() {
  const s = state.session;
  const box = $("versus");
  const badge = $("modeBadge");
  badge.classList.remove("hidden");
  badge.classList.toggle("versus", Boolean(s.opponents && s.opponents.length));
  badge.textContent = s.opponents && s.opponents.length
    ? `Modo contra equipe · ${s.opponents.join(" e ")}`
    : (s.team_affinity ? "Modo 6×6 · colegas do torneio juntos" : "Modo 6×6");
  box.classList.toggle("hidden", !(s.opponents && s.opponents.length));
  if (box.classList.contains("hidden")) return;

  // Every new match goes back to the default: the next team, nobody missing.
  const key = `${s.opponents.join("|")}#${state.match_count}`;
  if (key !== versusKey) {
    versusKey = key;
    versusOpponent = s.next_opponent;
    $("missing").value = "0";
  }
  box.querySelector(".versus-options").innerHTML = s.opponents.map(o => `
    <label class="versus-option${o === versusOpponent ? " selected" : ""}">
      <input type="radio" name="versus" value="${esc(o)}"${o === versusOpponent ? " checked" : ""}>
      ${mascot(o, "sm")}<span>${esc(o)}</span>
    </label>`).join("");
}

document.querySelector(".versus-options").addEventListener("change", e => {
  versusOpponent = e.target.value;
  renderVersus();
});

function renderMatch() {
  const m = state.current_match;
  if (!m) {
    $("matchPanel").classList.add("hidden");
    return;
  }
  $("matchPanel").classList.remove("hidden");
  $("matchTitle").textContent = `Partida ${m.number}`;
  const a = m.teams.A, b = m.teams.B;
  // Scores only reach the admin (the server leaves them out for everyone else): no totals then.
  const showScores = [...a, ...b].every(p => typeof p.score === "number");
  const sa = a.reduce((x,p)=>x+(p.score||0),0);
  const sb = b.reduce((x,p)=>x+(p.score||0),0);
  // Against a team (m.opponent): only our side is drafted, the opponent is a fixed team.
  $("balance").innerHTML = (!showScores ? "" : m.opponent
      ? (m.balance
          ? `Média: time sorteado ${m.balance.ours_avg.toFixed(1)} · ${esc(m.opponent)} ${m.balance.opponent_avg.toFixed(1)}`
            + ` <span class="muted">(notas dos homens +10, como no equilíbrio dos times)</span>`
          : `Time sorteado: ${sa.toFixed(0)} pontos`)
      : `Time A: ${sa.toFixed(0)} · Time B: ${sb.toFixed(0)} · diferença: ${Math.abs(sa-sb).toFixed(0)}`)
    + `${showScores ? "<br>" : ""}<span class="muted">${esc(drawSummary(m))}</span>`;

  const memberRow = (p, canRelease = false) => {
    const why = pickReason(p.id);
    return `
          <div class="member">
            <span>${esc(p.name)} ${p.role === "substitute" ? '<span class="badge">sub</span>' : ''}
              ${why ? `<br><span class="${why.alert ? 'badge wait' : 'muted'}">${esc(why.text)}</span>` : ''}
            </span>
            ${m.status === "running" && !p.exited ?
              `<button onclick="playerExit(${m.id},${p.id})">Saiu</button>` : ''}
            ${m.status === "proposed" ?
              `<button onclick="offerSwap(${m.id},${p.id})">Trocar</button>` : ''}
            ${canRelease && !p.exited ?
              `<button onclick="releaseFillIn(${m.id},${p.id})" title="Chegou alguém da equipe">Liberar</button>` : ''}
          </div>`;
  };

  // Against a team the other side is the opponent's card: mascot and name, plus
  // whoever was drafted to fill in for people the team is missing.
  const opponentCard = m.opponent ? `
      <div class="team opponent">
        <h3>Adversário</h3>
        ${mascot(m.opponent, "xl")}
        <div class="opponent-name">${esc(m.opponent)}</div>
        ${b.length ? `
          <div class="fill-in">
            <div class="muted">Completando a equipe</div>
            ${b.map(p => memberRow(p, true)).join("")}
            <p class="muted">Se chegar alguém da equipe, toque em Liberar: a pessoa volta pra fila sem perder a vez.</p>
          </div>` : ""}
      </div>` : "";

  $("teams").innerHTML = (m.opponent ? ["A"] : ["A","B"]).map(team => {
    const arr = m.teams[team];
    const total = arr.reduce((x,p)=>x+(p.score||0),0);
    return `
      <div class="team">
        <h3>${m.opponent ? "Time sorteado" : `Time ${team}`}</h3>
        ${arr.map(p => memberRow(p)).join("")}
        ${showScores ? `<div class="total">Total: ${total.toFixed(0)}</div>` : ""}
      </div>`;
  }).join("") + opponentCard;

  $("startMatch").classList.toggle("hidden", m.status !== "proposed");
  document.querySelectorAll(".finishMatch").forEach(b => b.classList.toggle("hidden", m.status !== "running"));
  // Against a team, side A is our drafted team and B is the opponent.
  $("finishA").textContent = m.opponent ? "🏆 Time sorteado venceu" : "🏆 Time A venceu";
  $("finishB").textContent = m.opponent ? `🏆 ${m.opponent} venceu` : "🏆 Time B venceu";
  $("substitution").classList.add("hidden");
}

async function releaseFillIn(matchId, playerId) {
  try {
    await api(`/api/matches/${matchId}/release/${playerId}`, {method:"POST"});
    await refresh();
  } catch(e) { toast(e.message); }
}

async function offerSwap(matchId, outId) {
  try {
    const leaving = (state.players || []).find(p => p.id === outId);
    const candidates = await api(`/api/matches/${matchId}/substitutes?out_player_id=${outId}`);
    const box = $("substitution");
    box.classList.remove("hidden");
    box.innerHTML = `
      <h3>Trocar ${esc(leaving ? leaving.name : "")}</h3>
      <p class="muted">Quem entra no lugar, no mesmo time. Quem sair volta pra fila e entra na frente na próxima.</p>
      ${candidates.length ? candidates.map(p => `
        <button onclick="doSwap(${matchId},${outId},${p.id})" style="display:block;width:100%;text-align:left;margin:6px 0">
          <strong>${esc(p.name)}</strong> · espera ${p.outside_streak} · ${p.matches} ${p.matches === 1 ? 'partida' : 'partidas'}
        </button>
      `).join("") : "<p>Ninguém disponível para entrar — quem já jogou duas seguidas não pode entrar numa troca. Se a pessoa foi embora, marque a saída dela na lista de presença e toque em Trocar de novo.</p>"}
      <button onclick="document.getElementById('substitution').classList.add('hidden')">Cancelar</button>`;
  } catch(e) { toast(e.message); }
}

async function doSwap(matchId, outId, inId) {
  try {
    await api(`/api/matches/${matchId}/swap`, {
      method:"POST", body:JSON.stringify({out_player_id:outId, in_player_id:inId})
    });
    $("substitution").classList.add("hidden");
    await refresh();
  } catch(e) { toast(e.message); }
}

async function playerExit(matchId, playerId) {
  try {
    await api(`/api/matches/${matchId}/exit/${playerId}`, {method:"POST"});
    const candidates = await api(`/api/matches/${matchId}/substitutes`);
    const box = $("substitution");
    box.classList.remove("hidden");
    box.innerHTML = `
      <h3>Substituição necessária</h3>
      <p class="muted">Escolha quem entra. O sistema prioriza quem está esperando há mais tempo.</p>
      ${candidates.length ? candidates.map(p => `
        <button onclick="substitute(${matchId},${p.id})" style="display:block;width:100%;text-align:left;margin:6px 0">
          <strong>${esc(p.name)}</strong> · espera ${p.outside_streak} · ${p.matches} ${p.matches === 1 ? 'partida' : 'partidas'}
        </button>
      `).join("") : "<p>Ninguém disponível para substituir.</p>"}`;
    await refresh();
    $("substitution").classList.remove("hidden");
    // refresh() redraws and hides it; render again after candidate fetch
    $("substitution").classList.remove("hidden");
    $("substitution").innerHTML = `
      <h3>Substituição necessária</h3>
      ${candidates.length ? candidates.map(p => `
        <button onclick="substitute(${matchId},${p.id})" style="display:block;width:100%;text-align:left;margin:6px 0">
          <strong>${esc(p.name)}</strong> · espera ${p.outside_streak} partida(s)
        </button>
      `).join("") : "<p>Ninguém disponível.</p>"}`;
  } catch(e) { toast(e.message); }
}

async function substitute(matchId, playerId) {
  try {
    await api(`/api/matches/${matchId}/substitute`, {
      method:"POST", body:JSON.stringify({player_id:playerId})
    });
    $("substitution").classList.add("hidden");
    await refresh();
  } catch(e) { toast(e.message); }
}

$("togglePlayers").onclick = () => {
  $("setup").classList.toggle("hidden");
};

$("attendanceSearch").oninput = () => renderAttendance();

// New session: pick the name and the mode. Creating one ends the current one,
// so the dialog says which one before it does.
$("newSession").onclick = async () => {
  try {
    $("newSessionName").value = "Vôlei " + new Date().toLocaleDateString("pt-BR");
    document.querySelector("input[name=sessionMode][value=normal]").checked = true;
    $("versusTeams").classList.add("hidden");
    $("teamAffinity").checked = false;
    $("affinityOption").classList.remove("hidden");
    const warning = $("newSessionWarning");
    warning.classList.toggle("hidden", !sessionId);
    if (sessionId) warning.textContent = `Isto encerra a sessão atual (${$("sessionName").textContent}). Ela fica guardada, mas sai da tela.`;

    const t = await api("/api/tournaments/active");
    const teams = t ? (await api(`/api/tournaments/${t.id}`)).teams : [];
    $("versusTeamList").innerHTML = teams.length ? teams.map(team => `
      <label class="choice"><input type="checkbox" name="versusTeam" value="${esc(team.code)}">
        ${mascot(team.code, "sm")}<span>${esc(team.code)}</span></label>`).join("")
      : '<p class="muted">Nenhum torneio ativo com equipes.</p>';
    // Both "contra equipe" and teammate affinity need an active tournament's
    // teams; without one the dialog only asks for the name.
    $("sessionModes").classList.toggle("hidden", !teams.length);
    $("affinityOption").classList.toggle("hidden", !teams.length);
    $("newSessionDialog").showModal();
  } catch(e) { toast(e.message); }
};

document.querySelectorAll("input[name=sessionMode]").forEach(r => r.addEventListener("change", () => {
  const isVersus = document.querySelector("input[name=sessionMode]:checked").value === "versus";
  $("versusTeams").classList.toggle("hidden", !isVersus);
  $("affinityOption").classList.toggle("hidden", isVersus);
}));
$("newSessionCancel").onclick = () => $("newSessionDialog").close();

$("newSessionForm").onsubmit = async e => {
  e.preventDefault();
  try {
    const name = $("newSessionName").value.trim();
    if (!name) return;
    const versus = document.querySelector("input[name=sessionMode]:checked").value === "versus";
    const opponents = [...document.querySelectorAll("input[name=versusTeam]:checked")].map(i => i.value);
    if (versus && !opponents.length) { toast("Marque ao menos uma equipe adversária"); return; }
    const s = await api("/api/sessions", {
      method:"POST", body:JSON.stringify(versus ? {name, opponents} : {name, team_affinity: $("teamAffinity").checked})
    });
    $("newSessionDialog").close();
    hideNextGame();
    sessionId = s.id;
    $("sessionName").textContent = name;
    $("sessionPanel").classList.remove("hidden");
    $("setup").classList.add("hidden");
    $("attendanceSearch").value = "";
    connectWS();
    await refresh();
  } catch(e) { toast(e.message); }
};

$("playerForm").onsubmit = async e => {
  e.preventDefault();
  try {
    await api("/api/players", {
      method:"POST",
      body:JSON.stringify({
        name:$("playerName").value,
        score:Number($("playerScore").value),
        gender:$("playerGender").value
      })
    });
    $("playerName").value = "";
    await loadPlayers();
  } catch(e) { toast(e.message); }
};

// "+ Pessoa fora da lista": search the registered players instead of typing
// the exact name into a prompt - a typo there used to create a duplicate
// player with a made-up score.
let outsidePlayers = [];

function outsideMatches(term) {
  const tokens = normalize(term).split(/\s+/).filter(Boolean);
  const inSession = new Map(state.players.map(p => [p.id, p]));
  const has = (p, t) => normalize(p.name).includes(t);
  let found = outsidePlayers.filter(p => tokens.every(t => has(p, t)));
  // An old full name ("Thiago Borges") matches nobody as a whole; fall back to
  // any word so the short registered name still shows up.
  if (!found.length && tokens.length > 1) found = outsidePlayers.filter(p => tokens.some(t => t.length >= 3 && has(p, t)));
  // Names starting with the term first ("ana" before "Damiana"), and players
  // not yet in the session before those already listed.
  const starts = p => tokens.length && normalize(p.name).startsWith(tokens[0]) ? 0 : 1;
  return found
    .map(p => ({...p, inSession: inSession.get(p.id)}))
    .sort((a, b) => (!!a.inSession - !!b.inSession) || (starts(a) - starts(b)) || a.name.localeCompare(b.name))
    .slice(0, 30);
}

function renderOutside() {
  const term = $("outsideSearch").value.trim();
  const rows = outsideMatches(term);
  $("outsideResults").innerHTML = rows.map(p => {
    const st = p.inSession ? p.inSession.status : null;
    const here = st === "arrived";
    const note = here ? "já chegou" : st ? "na lista" : "fora da lista";
    return `<button type="button" class="outside-row" data-id="${p.id}" ${here ? "disabled" : ""}>
      <span>${esc(p.name)} <span class="badge">${p.gender}</span></span>
      <span class="muted">${note}</span>
    </button>`;
  }).join("") || (term ? '<p class="muted">Ninguém cadastrado com esse nome.</p>' : "");

  // Offer to register only when no registered player has exactly this name.
  const exact = outsidePlayers.some(p => normalize(p.name) === normalize(term));
  $("outsideNew").classList.toggle("hidden", !term || exact);
  $("outsideNewLegend").textContent = `Cadastrar “${term}” como novo`;
}

$("addOutside").onclick = async () => {
  try {
    outsidePlayers = await api("/api/players");
  } catch(e) { toast(e.message); return; }
  $("outsideSearch").value = "";
  renderOutside();
  $("addOutsideDialog").showModal();
  $("outsideSearch").focus();
};

$("outsideSearch").oninput = renderOutside;
$("outsideCancel").onclick = () => $("addOutsideDialog").close();
$("addOutsideForm").onsubmit = e => e.preventDefault();

$("outsideResults").onclick = async e => {
  const row = e.target.closest(".outside-row");
  if (!row || row.disabled) return;
  $("addOutsideDialog").close();
  // The attendance route creates the row when the player isn't on the list.
  await setAttendance(Number(row.dataset.id), "arrived");
};

$("outsideCreate").onclick = () => busy([$("outsideCreate")], "Cadastrando…", async () => {
  const name = $("outsideSearch").value.trim();
  if (!name) return;
  const p = await api(`/api/sessions/${sessionId}/add-player`, {
    method:"POST",
    body:JSON.stringify({name, score:Number($("outsideScore").value || 70), gender:$("outsideGender").value})
  });
  $("addOutsideDialog").close();
  await setAttendance(p.id, "arrived");
});

$("generate").onclick = () => busy([$("generate")], "Sorteando…", async () => {
  const versus = state.session.opponents && state.session.opponents.length
    ? {opponent: versusOpponent, missing: Number($("missing").value)} : null;
  await api(`/api/sessions/${sessionId}/generate`, versus ? {method:"POST", body:JSON.stringify(versus)} : {method:"POST"});
  await refresh();
  toast(`Partida ${state.current_match.number} sorteada`);
  // The teams render below the attendance list, off screen on a phone.
  $("matchPanel").scrollIntoView({behavior:"smooth", block:"start"});
});

$("startMatch").onclick = () => {
  const m = state.current_match;
  if (!m) return;
  busy([$("startMatch")], "Iniciando…", async () => {
    // A refused start means this screen is out of date: refresh it either way.
    try { await api(`/api/matches/${m.id}/start`, {method:"POST"}); } finally { await refresh(); }
    toast(`Partida ${m.number} começou`);
  });
};

document.querySelectorAll(".finishMatch").forEach(btn => btn.onclick = async () => {
  const m = state.current_match;
  if (!m) return;
  const winner = btn.dataset.winner || null;
  const label = !winner ? "sem vencedor" : `com vitória de: ${btn.textContent.replace("🏆 ", "").replace(" venceu", "")}`;
  if (!confirm(`Encerrar a partida ${label}?`)) return;
  busy([btn], "Encerrando…", async () => {
    try { await api(`/api/matches/${m.id}/finish`, {method:"POST", body:JSON.stringify({winner})}); } finally { await refresh(); }
    toast(`Partida ${m.number} encerrada`);
  });
});

$("resetMatch").onclick = async () => {
  if (!confirm("Apagar a partida proposta/em andamento e gerar novamente?")) return;
  try {
    await api(`/api/sessions/${sessionId}/reset-current`, {method:"POST"});
    await refresh();
  } catch(e) { toast(e.message); }
};

async function loadInitial() {
  try {
    await loadPlayers();
    await loadActive();
  } catch (e) {
    toast("Sem conexão com o servidor, tentando de novo...");
    setTimeout(loadInitial, 3000);
  }
}

loadInitial();
