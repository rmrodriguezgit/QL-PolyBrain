// Renderer del terminal QL-PolyBrain. DOM y buffers acotados; la animación se
// pausa cuando la ventana está oculta para liberar CPU/GPU.
const $ = (id) => document.getElementById(id);
const send = (m) => window.polybrain.send(m);
const f = (x, d = 2) => (x === null || x === undefined || !isFinite(x) ? '—' : Number(x).toFixed(d));
const usd = (x) => (isFinite(x) ? (x < 0 ? '-$' : '$') + Math.abs(x).toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—');
const cls = (x) => (x > 0 ? 'up' : x < 0 ? 'down' : '');
const MAX_LOG = 300;
const state = { sym: null, tick: null, decisions: {}, fired: 0 };

// ---------------------------------------------------------------- controles
const bind = { 'a-start': 'agent_start', 'a-stop': 'agent_stop', kill: 'kill', rearm: 'rearm',
  research: 'research', review: 'review', 'pm-start': 'start', 'pm-stop': 'stop', ai: 'analyze' };
for (const [id, cmd] of Object.entries(bind)) $(id).onclick = () => send({ cmd });
$('bt').onclick = () => send({ cmd: 'backtest', markets: 400 });
// Reloj y marcas de tiempo en hora del centro de México (America/Mexico_City, sin horario de verano desde 2022).
const TZ = 'America/Mexico_City';
const hhmmss = (d = new Date()) => d.toLocaleTimeString('es-MX', { timeZone: TZ, hour12: false });
const fullTs = (sec) => new Date(sec * 1000).toLocaleString('es-MX', { timeZone: TZ, hour12: false });
const tickClock = () => { $('clock').textContent = hhmmss() + ' CDMX'; };
tickClock(); setInterval(tickClock, 1000);

// ---------------------------------------------------------------- modal: pruebas / ajustes / reporte
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
function openModal(title, body, foot = '') {
  $('m-title').textContent = title; $('m-body').innerHTML = body; $('m-foot').innerHTML = foot;
  $('modal').classList.remove('hidden');
}
const closeModal = () => $('modal').classList.add('hidden');
$('m-close').onclick = closeModal;
$('modal').onclick = (e) => { if (e.target.id === 'modal') closeModal(); };
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });

$('t-llm').onclick = () => { openModal('PRUEBA · LLM LOCAL', '<span class="muted">conectando…</span>'); send({ cmd: 'test_llm' }); };
$('t-laya').onclick = () => { openModal('PRUEBA · LAYA', '<span class="muted">evaluando instantánea sintética…</span>'); send({ cmd: 'test_laya' }); };
$('b-report').onclick = () => { openModal('REPORTE DEL SISTEMA', '<span class="muted">generando…</span>'); send({ cmd: 'report' }); };
$('b-settings').onclick = () => { openModal('AJUSTES', '<span class="muted">cargando…</span>'); send({ cmd: 'get_settings' }); };

function renderTest(r) {
  const head = `<div class="${r.ok ? 'ok' : 'bad'}"><b>${r.ok ? '✔ CONECTADO' : '✘ FALLO'}</b> · ${esc(r.target)} · ${r.latency_ms} ms</div>`;
  const rest = { ...r }; delete rest.ok;
  openModal(`PRUEBA · ${r.target}`, head + `<pre class="res">${esc(JSON.stringify(rest, null, 2))}</pre>`,
    `<button id="m-retry">REINTENTAR</button>`);
  $('m-retry').onclick = () => $(r.target === 'LLM' ? 't-llm' : 't-laya').click();
}

function renderSettings(d) {
  const groups = {};
  for (const fl of d.fields) (groups[fl.group] ||= []).push(fl);
  const input = (fl) => {
    if (fl.type === 'bool') return `<input type="checkbox" data-k="${fl.key}" ${fl.value === true || fl.value === 'true' ? 'checked' : ''}>`;
    if (fl.type === 'choice') return `<select data-k="${fl.key}">${fl.options.map((o) => `<option ${o === fl.value ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
    return `<input data-k="${fl.key}" type="${fl.type === 'float' ? 'number' : 'text'}" step="any" value="${esc(fl.value)}">`;
  };
  const body = `<div class="form">` + Object.entries(groups).map(([g, fs]) =>
    `<fieldset><legend>${g}</legend>${fs.map((fl) => `<label title="${fl.key}">${esc(fl.label)} ${input(fl)}</label>`).join('')}</fieldset>`).join('') +
    `<div class="small muted">Secretos (se editan solo a mano en .env): ANTHROPIC_API_KEY ${d.secrets.ANTHROPIC_API_KEY ? '<span class="ok">presente</span>' : '<span class="bad">ausente</span>'} · POLY_PRIVATE_KEY ${d.secrets.POLY_PRIVATE_KEY ? 'presente' : 'ausente'}. LIVE no se puede activar desde aquí.</div>
    <div id="s-msg" class="small"></div></div>`;
  openModal('AJUSTES', body, `<button id="s-cancel">CANCELAR</button><button id="s-save" class="go">GUARDAR Y REINICIAR</button>`);
  $('s-cancel').onclick = closeModal;
  $('s-save').onclick = () => {
    const values = {};
    document.querySelectorAll('#m-body [data-k]').forEach((el) => { values[el.dataset.k] = el.type === 'checkbox' ? el.checked : el.value; });
    $('s-msg').innerHTML = '<span class="muted">guardando…</span>';
    send({ cmd: 'save_settings', values });
  };
}

function renderReport(r) {
  const li = (xs) => `<ul>${xs.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`;
  const kv = (o) => `<div class="kv">${Object.entries(o).map(([k, v]) => `<div><span>${esc(k)}</span>${esc(typeof v === 'object' && v !== null ? JSON.stringify(v) : (typeof v === 'number' ? f(v, Math.abs(v) < 1 && v !== 0 ? 4 : 2) : v))}</div>`).join('')}</div>`;
  const a = r.agent, p = r.polymarket;
  const doing = [
    `Agente cripto 24/7: ${a.running ? `CORRIENDO · ${a.symbols.join(', ')} cada ${a.interval_s}s` : 'DETENIDO'}`,
    `Polymarket Up/Down: ${p.running ? 'CORRIENDO' : 'DETENIDO'} · fuente ${r.data_source}`,
    `Modo ${r.mode} · v${r.version}`,
  ];
  const body = `<div class="rep">
    <div class="muted">generado ${fullTs(r.generated_at)} (CDMX)</div>
    <h3>QUÉ ESTÁ HACIENDO</h3>${li(doing)}
    <h3>POSICIONES ABIERTAS: ${r.positions_summary.open} · POR QUÉ</h3>${li(r.positions_summary.why.length ? r.positions_summary.why : ['Sin datos aún: espera al primer ciclo.'])}
    <h3>QUÉ FALTA</h3>${li(r.missing)}
    <h3>MODELO (POLYMARKET)</h3><div class="small muted">${esc(p.model)}</div>${kv(p.params)}
    <h3>MÉTRICAS POLYMARKET</h3>${kv(p.metrics)}
    <h3>AGENTES</h3><ul>${r.agents.map((g) => `<li><b>${esc(g.name)}</b> — ${esc(g.role)}${g.backend ? ' · backend ' + esc(g.backend) : ''}${g.model ? ' · ' + esc(g.model) : ''}${g.enabled !== undefined ? (g.enabled ? ' · <span class="ok">ON</span>' : ' · <span class="bad">OFF</span>') : ''}</li>`).join('')}</ul>
    ${a.initialized ? `<h3>ESTADO LAYA</h3>${kv({ último_backend: a.laya_last, latencia_ms: a.laya_latency_ms, errores: a.laya_errors, escalados: a.escalations, kill: a.killed, realizado: a.realized, pendientes: a.pending_outcomes })}` : ''}
    <h3>LOGS EN DISCO</h3><div class="small">${r.logs.total_mb} MB de ${r.logs.disk_budget_mb} MB · retención ${r.logs.retention_days} días · log ${r.logs.file_max_mb} MB × ${r.logs.backups}</div>
    <h3>REGLAS</h3>${li(r.rules.text)}
    <h3>LÍMITES</h3>${kv(r.rules.risk)}${kv(r.rules.policy)}
  </div>`;
  openModal('REPORTE DEL SISTEMA', body, `<button id="m-refresh">ACTUALIZAR</button>`);
  $('m-refresh').onclick = () => $('b-report').click();
}

// ---------------------------------------------------------------- canvas
function ctx(id) {
  const c = $(id), r = c.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  if (c.width !== Math.round(r.width * dpr) || c.height !== Math.round(r.height * dpr)) {
    c.width = Math.round(r.width * dpr); c.height = Math.round(r.height * dpr);
  }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [g, r.width, r.height];
}

function line(id, data, color) {
  const [g, w, h] = ctx(id); g.clearRect(0, 0, w, h);
  if (!data || data.length < 2) return;
  const lo = Math.min(...data), hi = Math.max(...data), sp = hi - lo || 1;
  const y = (v) => h - 4 - ((v - lo) / sp) * (h - 8);
  const grad = g.createLinearGradient(0, 0, 0, h);
  const col = color || (data[data.length - 1] >= data[0] ? '#19d48b' : '#ff4d5e');
  grad.addColorStop(0, col + '55'); grad.addColorStop(1, col + '00');
  g.beginPath();
  data.forEach((v, i) => { const x = (i / (data.length - 1)) * w; i ? g.lineTo(x, y(v)) : g.moveTo(x, y(v)); });
  g.strokeStyle = col; g.lineWidth = 1.5; g.stroke();
  g.lineTo(w, h); g.lineTo(0, h); g.fillStyle = grad; g.fill();
}

function candles(id, cs, stops) {
  const [g, w, h] = ctx(id); g.clearRect(0, 0, w, h);
  if (!cs || !cs.length) return;
  const lo = Math.min(...cs.map((c) => c[3])), hi = Math.max(...cs.map((c) => c[2])), sp = hi - lo || 1;
  const padR = 62, cw = (w - padR) / cs.length;
  const y = (v) => 6 + (1 - (v - lo) / sp) * (h - 12);
  g.strokeStyle = '#121a24'; g.fillStyle = '#6b7a8f'; g.font = '9.5px ui-monospace';
  for (let i = 0; i <= 4; i++) {
    const v = lo + (sp * i) / 4, yy = y(v);
    g.beginPath(); g.moveTo(0, yy); g.lineTo(w - padR, yy); g.stroke(); g.fillText(f(v, v > 100 ? 1 : 3), w - padR + 4, yy + 3);
  }
  cs.forEach((c, i) => {
    const [, o, hh, l, cl] = c, x = i * cw + cw / 2, up = cl >= o;
    g.strokeStyle = g.fillStyle = up ? '#19d48b' : '#ff4d5e';
    g.beginPath(); g.moveTo(x, y(hh)); g.lineTo(x, y(l)); g.stroke();
    g.fillRect(x - cw * 0.35, y(Math.max(o, cl)), cw * 0.7, Math.max(1, Math.abs(y(o) - y(cl))));
  });
  const last = cs[cs.length - 1][4];
  g.setLineDash([3, 3]); g.strokeStyle = '#34e0e8';
  g.beginPath(); g.moveTo(0, y(last)); g.lineTo(w - padR, y(last)); g.stroke();
  if (stops) for (const [v, col] of stops) if (v) { g.strokeStyle = col; g.beginPath(); g.moveTo(0, y(v)); g.lineTo(w - padR, y(v)); g.stroke(); }
  g.setLineDash([]);
}

// ---------------------------------------------------------------- visual CEREBRO/REFLEJO
const P = Array.from({ length: 900 }, () => {
  const u = Math.random() * 2 - 1, t = Math.random() * Math.PI * 2, r = Math.sqrt(1 - u * u);
  return [r * Math.cos(t), u, r * Math.sin(t), Math.random()];
});
let rot = 0, pulse = 0, running = true;
document.addEventListener('visibilitychange', () => { running = !document.hidden; if (running) requestAnimationFrame(brain); });
function brain() {
  if (!running) return;
  const [g, w, h] = ctx('brain'); g.clearRect(0, 0, w, h);
  const cx = w / 2, cy = h / 2, R = Math.min(w * 0.22, h * 0.42);
  rot += 0.004; pulse *= 0.96;
  const syms = Object.keys(state.decisions);
  // nodos de símbolos alrededor + enlaces al núcleo
  syms.forEach((s, i) => {
    const d = state.decisions[s], side = i % 2 ? 1 : -1, k = Math.floor(i / 2);
    const nx = cx + side * (R + 90 + 30 * k), ny = cy - R * 0.6 + (i * h * 0.5) / Math.max(1, syms.length);
    const col = d.direction === 'long' ? '#19d48b' : d.direction === 'short' ? '#ff4d5e' : '#6b7a8f';
    g.strokeStyle = col + '66'; g.lineWidth = 1;
    for (let j = 0; j < 14; j++) {
      const p = P[(j * 61 + i * 17) % P.length], a = rot + p[3] * 6;
      const px = cx + R * (p[0] * Math.cos(a) - p[2] * Math.sin(a)), py = cy + R * p[1];
      g.beginPath(); g.moveTo(nx, ny); g.quadraticCurveTo((nx + px) / 2, ny, px, py); g.stroke();
    }
    g.fillStyle = '#0a0e14'; g.strokeStyle = col; g.fillRect(nx - 44, ny - 12, 88, 24); g.strokeRect(nx - 44, ny - 12, 88, 24);
    g.fillStyle = col; g.font = '9.5px ui-monospace';
    g.fillText(`${s.replace('USDT', '')} ${d.direction.toUpperCase()}`, nx - 40, ny - 1);
    g.fillStyle = '#6b7a8f'; g.fillText(`p↑ ${f(d.p_up)} q${d.setup_quality}`, nx - 40, ny + 9);
  });
  // esfera de partículas
  for (const p of P) {
    const a = rot + p[3] * 0.4;
    const x = p[0] * Math.cos(a) - p[2] * Math.sin(a), z = p[0] * Math.sin(a) + p[2] * Math.cos(a);
    const depth = (z + 1.6) / 2.6, pinch = 1 - 0.55 * Math.exp(-(p[1] * p[1]) * 8) * (1 - Math.abs(x));
    const px = cx + R * x * pinch, py = cy + R * p[1];
    g.fillStyle = `rgba(${150 + 105 * pulse | 0},${200 + 55 * depth | 0},255,${0.15 + 0.6 * depth})`;
    g.fillRect(px, py, 1.3, 1.3);
  }
  requestAnimationFrame(brain);
}
requestAnimationFrame(brain);

// ---------------------------------------------------------------- paneles
function log(msg, kind = '') {
  const box = $('log'), d = document.createElement('div');
  d.innerHTML = `<span class="muted">${hhmmss()}</span> <span class="${kind}">${msg}</span>`;
  box.prepend(d);
  while (box.childElementCount > MAX_LOG) box.lastChild.remove();
}

function symTabs(syms) {
  const box = $('sym-tabs');
  if (box.childElementCount === syms.length) return;
  box.innerHTML = '';
  syms.forEach((s) => {
    const b = document.createElement('button'); b.textContent = s.replace('USDT', '');
    b.onclick = () => { state.sym = s; render(); }; box.appendChild(b);
  });
  state.sym = state.sym || syms[0];
}

function gauge(label, value, limit, fmtv) {
  const pct = Math.min(100, (Math.abs(value) / limit) * 100);
  const col = pct > 80 ? 'var(--down)' : pct > 50 ? 'var(--warn)' : 'var(--up)';
  return `<div class="g"><small><span>${label}</span><span>${fmtv(value)} / ${fmtv(limit)}</span></small>
    <div class="bar"><i style="width:${pct}%;background:${col}"></i></div></div>`;
}

function render() {
  const t = state.tick; if (!t) return;
  const syms = t.snapshots.map((s) => s.symbol); symTabs(syms);
  [...$('sym-tabs').children].forEach((b) => b.classList.toggle('on', b.textContent + 'USDT' === state.sym));
  const snap = t.snapshots.find((s) => s.symbol === state.sym) || t.snapshots[0];
  const pos = t.portfolio.positions.find((p) => p.symbol === snap.symbol);
  candles('chart', t.candles[snap.symbol], pos ? [[pos.stop, '#ff4d5e'], [pos.target, '#19d48b'], [pos.avg, '#ffb020']] : null);
  $('px').innerHTML = `${snap.symbol} <b>${f(snap.mid, snap.mid > 100 ? 2 : 4)}</b> · spread ${f(snap.spread_bps, 2)}bps · imb <span class="${cls(snap.imbalance)}">${f(snap.imbalance, 2)}</span> · σ15 ${f(Math.sqrt(snap.rv_15m) * 100, 3)}% · funding ${snap.funding === null ? '—' : f(snap.funding * 100, 4) + '%'}`;

  // libro
  const bk = t.books[snap.symbol], maxq = Math.max(...bk.bids.map((l) => l[1]), ...bk.asks.map((l) => l[1]));
  const rows = (side, ls) => ls.map(([p, q]) => `<div class="lvl ${side}"><i style="width:${(q / maxq) * 100}%"></i><span>${f(p, p > 100 ? 2 : 4)}</span><span>${f(q, 3)}</span></div>`).join('');
  $('book').innerHTML = `<div>${rows('bid', bk.bids)}</div><div>${rows('ask', bk.asks)}</div>`;
  $('book-meta').textContent = `${snap.symbol} · edad ${f(snap.ages_s.book, 1)}s`;

  // LAYA
  $('laya-cards').innerHTML = t.decisions.map((d) => `
    <div class="card ${d.direction}">
      <div class="row"><span class="sym">${d.symbol}</span>
        <span><span class="tag ${d.regime === 'crisis' ? 'crisis' : ''}">${d.regime}</span>
        <span class="tag">${d.risk_state}</span>${d.toxic_flow ? '<span class="tag toxic">TÓXICO</span>' : ''}
        <span class="tag ${d.fired ? 'fire' : ''}">${d.fired ? 'EJECUTADO' : 'SKIP'}</span></span></div>
      <div class="row small"><span class="${d.direction === 'long' ? 'up' : d.direction === 'short' ? 'down' : 'muted'}">${d.direction.toUpperCase()}</span>
        <span>p↑ ${f(d.p_up, 3)}</span><span>conf ${f(d.direction_confidence, 2)}</span><span>setup ${d.setup_quality}/3</span><span>¼K ${f(d.frac * 100, 2)}%</span></div>
      <div class="bar"><i style="width:${d.direction_confidence * 100}%"></i><b style="left:80%"></b></div>
      <div class="small muted">${d.intent}${d.risk ? ' · riesgo: ' + d.risk : ''}</div>
    </div>`).join('');
  $('laya-meta').textContent = `${t.laya.backend} · ${f(t.laya.latency_ms, 0)}ms`;
  $('brain-meta').textContent = `escalados ${t.laya.escalations} · CEREBRO ${t.laya.brain_enabled ? 'ON' : 'sin clave'} · ciclo ${f(t.cycle_ms, 0)}ms`;

  // riesgo
  const r = t.risk, L = r.limits, eq = t.portfolio.equity;
  const gross = t.portfolio.positions.reduce((a, p) => a + Math.abs(p.qty * p.mid), 0) / eq;
  const maxPos = Math.max(0, ...t.portfolio.positions.map((p) => Math.abs(p.qty * p.mid) / eq));
  const pct = (v) => f(v * 100, 1) + '%';
  $('gauges').innerHTML = gauge('DRAWDOWN', r.drawdown, L.max_drawdown, pct) +
    gauge('PÉRDIDA DIARIA', Math.min(0, r.daily), L.max_daily_loss, pct) +
    gauge('POSICIÓN MÁX.', maxPos, L.max_position_frac, pct) +
    gauge('EXPOSICIÓN BRUTA', gross, L.max_gross_frac, pct) +
    gauge('SPREAD (bps)', snap.spread_bps, L.max_spread_bps, (v) => f(v, 1));
  $('kill-state').textContent = r.killed ? 'DISPARADO' : 'ARMADO';
  $('kill-state').classList.toggle('on', r.killed);
  $('risk-reason').textContent = r.killed ? `kill: ${r.kill_reason}` : r.portfolio_ok ? 'límites OK · la capa de riesgo se revisa antes de cada orden' : r.portfolio_reason;

  // posiciones / equity
  $('pos').innerHTML = t.portfolio.positions.map((p) => `<tr><td>${p.symbol}</td><td class="${cls(p.qty)}">${f(p.qty, 5)}</td><td>${f(p.avg)}</td><td>${f(p.mid)}</td><td class="${cls(p.upnl)}">${f(p.upnl)}</td><td>${f(p.stop)}</td><td>${f(p.target)}</td></tr>`).join('') || '<tr><td colspan="7" class="muted">sin posiciones</td></tr>';
  line('equity', t.portfolio.equity_curve);

  // ticker superior
  $('tk-eq').querySelector('b').textContent = usd(eq);
  const pb = $('tk-pnl').querySelector('b'); pb.textContent = usd(t.portfolio.realized); pb.className = cls(t.portfolio.realized);
  $('tk-dd').querySelector('b').textContent = pct(r.drawdown);
  $('tk-lat').querySelector('b').textContent = f(t.laya.latency_ms, 0);
  $('tk-be').querySelector('b').textContent = t.laya.backend.split(' ')[0];
}

function renderRegime(rep) {
  $('tk-reg').querySelector('b').textContent = rep.regime;
  $('regime').innerHTML = `<div><b class="${rep.regime === 'crisis' ? 'down' : ''}">${rep.regime.toUpperCase()}</b> · ${rep.reasons.join('; ')}</div>
    <div class="muted">generado ${rep.generated_at}</div><table>` +
    Object.entries(rep.metrics).map(([k, m]) => `<tr><td>${k}</td><td>${m.value === null ? '<span class="warn">' + m.note + '</span>' : f(m.value, Math.abs(m.value) < 1 ? 6 : 2)}</td></tr><tr><td colspan="2" class="src">${m.source} · ${m.fetched_at}</td></tr>`).join('') + '</table>';
}

function showAI(text) { $('grid').classList.add('show-ai'); $('ai-out').textContent = text; }

// ---------------------------------------------------------------- mensajes
window.polybrain.onMessage((m) => {
  switch (m.type) {
    case 'app_version': case 'ready': if (m.version) { $('ver').textContent = 'v' + m.version; document.title = `PolyBrain // Trading System · v${m.version}`; } if (m.type === 'app_version') break; $('mode').textContent = m.settings.mode; $('status').textContent = `listo · ${m.workers} núcleos`; log('backend listo'); break;
    case 'agent_status': $('status').textContent = m.running ? `agente ON · ${m.symbols.join(',')} · cada ${m.interval}s · LAYA=${m.backend}` : 'agente detenido'; break;
    case 'agent_tick':
      state.tick = m;
      for (const d of m.decisions) {
        const prev = state.decisions[d.symbol]; state.decisions[d.symbol] = d;
        if (d.fired) { pulse = 1; log(`ORDEN ${d.symbol} ${d.direction.toUpperCase()} p↑=${f(d.p_up, 3)} ¼K=${f(d.frac * 100, 2)}%`, d.direction === 'long' ? 'up' : 'down'); }
        else if (!prev || prev.direction !== d.direction || prev.regime !== d.regime) log(`${d.symbol} ${d.regime} ${d.direction} conf=${f(d.direction_confidence)} · ${d.intent}`, 'muted');
      }
      render(); break;
    case 'agent_fill': log(`FILL ${m.fill.symbol} ${f(m.fill.qty, 5)} @ ${f(m.fill.price)} fee ${f(m.fill.fee, 4)}`, 'up'); break;
    case 'agent_close': log(`CIERRE ${m.fill.symbol} ${f(m.fill.qty, 5)} @ ${f(m.fill.price)} (${m.reason})`, 'warn'); break;
    case 'agent_review': showAI(`Revisión nocturna → ${m.proposal}\n` + JSON.stringify(m.review, null, 1)); log(`revisión: n=${m.review.n} brier=${m.review.brier ?? '—'} → ${m.proposal} (propuesta, pendiente de aprobación)`, 'warn'); break;
    case 'research': renderRegime(m.report); log(`régimen: ${m.report.regime}`); break;
    case 'cycle': {
      const c = m.cycle;
      $('pm-meta').textContent = `${c.market} · τ ${f(c.tau, 0)}s`;
      $('pm-kpis').innerHTML = [['p_Up', f(c.p_up, 3)], ['edge↑', f(c.edge_up, 3)], ['edge↓', f(c.edge_down, 3)], ['decisión', c.decision]]
        .map(([k, v]) => `<div class="kpi"><b>${v}</b><span>${k}</span></div>`).join('');
      if (c.executed) log(`POLY ${c.decision} ${c.market} p↑=${f(c.p_up, 3)}`, 'up');
      break;
    }
    case 'settlement': log(`POLY liquidado ${m.position.market_id} → ${m.position.outcome} PnL ${f(m.position.pnl)}`, cls(m.position.pnl)); break;
    case 'backtest': {
      const r = m.result; line('bt-eq', r.equity_curve);
      $('bt-sum').textContent = `${r.trades} trades · win ${f(r.win_rate * 100, 1)}% · PnL ${f(r.cum_pnl)} · DD ${f(r.max_drawdown)} · ${r.workers} procesos · ${r.elapsed_s}s · LIBRO SINTÉTICO`;
      break;
    }
    case 'progress': $('bt-sum').textContent = `backtest ${Math.round(m.value * 100)}%`; break;
    case 'llm': showAI(m.text); break;
    case 'test_progress':
      openModal(`PRUEBA · ${m.result.target}`, `<div class="warn">⏳ ${esc(m.result.stage)}</div><pre class="res">${esc(JSON.stringify(m.result, null, 2))}</pre>`); break;
    case 'test_result': renderTest(m.result); log(`prueba ${m.result.target}: ${m.result.ok ? 'OK' : 'FALLO'} (${m.result.latency_ms} ms)`, m.result.ok ? 'up' : 'down'); break;
    case 'settings': renderSettings(m.data); break;
    case 'settings_saved':
      if (m.result.error) { if ($('s-msg')) $('s-msg').innerHTML = `<span class="bad">${esc(m.result.error)}</span>`; }
      else { log(`ajustes guardados: ${m.result.saved.join(', ')}`, 'warn'); closeModal(); send({ cmd: 'restart' }); }
      break;
    case 'report': renderReport(m.report); break;
    case 'venv': log(`venv ${m.fresh ? 'creado' : 'reutilizado'}`); break;
    case 'status': if (m.exited !== undefined) $('status').textContent = `backend terminó (${m.exited})`; break;
    case 'log': case 'error': log(m.msg, m.level === 'error' || m.type === 'error' ? 'down' : m.level === 'warn' ? 'warn' : 'muted'); break;
  }
});
window.addEventListener('resize', render);
