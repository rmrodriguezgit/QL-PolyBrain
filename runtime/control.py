"""Panel de control: versión, pruebas de conexión (LLM / LAYA), ajustes (.env) y reporte.

Todo es de solo lectura salvo `save_settings`, que reescribe claves concretas de `.env`.
Nunca se exponen ni se escriben secretos (claves API / privadas).
"""
from __future__ import annotations

import os
import time
import urllib.request
import json
from dataclasses import asdict
from pathlib import Path

from config.settings import ROOT, Settings

VERSION = (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").exists() else "dev"
ENV_PATH = ROOT / ".env"

# clave .env -> (tipo, etiqueta, grupo, opciones)
EDITABLE = {
    "POLYBRAIN_MODE": ("choice", "Modo", "General", ["DRY_RUN", "PAPER"]),
    "POLYBRAIN_DATA_SOURCE": ("choice", "Fuente de datos (Polymarket)", "General", ["simulated", "live"]),
    "SIM_SPEED": ("float", "Velocidad simulación", "General", None),
    "BANKROLL": ("float", "Bankroll USD", "General", None),
    "STUDENT_T_NU": ("float", "ν t-Student", "Modelo HAR+t", None),
    "MIN_EDGE": ("float", "Edge mínimo", "Modelo HAR+t", None),
    "MIN_TAU_S": ("float", "τ mínimo (s)", "Modelo HAR+t", None),
    "MAX_TAU_S": ("float", "τ máximo (s)", "Modelo HAR+t", None),
    "EVAL_INTERVAL_S": ("float", "Intervalo evaluación (s)", "Modelo HAR+t", None),
    "TAKER_FEE_RATE": ("float", "Fee taker", "Costes / sizing", None),
    "SLIPPAGE_BUFFER": ("float", "Colchón slippage", "Costes / sizing", None),
    "KELLY_FRACTION": ("float", "Fracción Kelly", "Costes / sizing", None),
    "MAX_STAKE": ("float", "Stake máximo USD", "Costes / sizing", None),
    "LLM_ENABLED": ("bool", "LLM habilitado", "LLM local", None),
    "LLM_BASE_URL": ("str", "URL Ollama", "LLM local", None),
    "LLM_MODEL": ("str", "Modelo", "LLM local", None),
    "LLM_KEEP_ALIVE": ("str", "keep_alive", "LLM local", None),
    "LAYA_BACKEND": ("choice", "Backend LAYA", "Agente / LAYA", ["ollama", "laya-mlx", "heuristic"]),
    "LAYA_MLX_URL": ("str", "URL laya-mlx", "Agente / LAYA", None),
    "LAYA_KEEP_ALIVE": ("str", "keep_alive LAYA", "Agente / LAYA", None),
    "AGENT_SYMBOLS": ("str", "Símbolos (coma)", "Agente / LAYA", None),
    "AGENT_INTERVAL_S": ("float", "Intervalo agente (s)", "Agente / LAYA", None),
    "LOG_RETENTION_DAYS": ("float", "Retención (días)", "Logs cíclicos", None),
    "LOG_FILE_MAX_MB": ("float", "Tamaño log (MB)", "Logs cíclicos", None),
    "LOG_BACKUPS": ("float", "Copias de log", "Logs cíclicos", None),
    "JOURNAL_FILE_MAX_MB": ("float", "Tamaño journal (MB)", "Logs cíclicos", None),
    "DISK_BUDGET_MB": ("float", "Tope en disco (MB)", "Logs cíclicos", None),
}
DEFAULTS = {"LAYA_BACKEND": "ollama", "LAYA_MLX_URL": "http://localhost:8080", "LAYA_KEEP_ALIVE": "10m",
            "AGENT_SYMBOLS": "BTCUSDT,ETHUSDT,SOLUSDT", "AGENT_INTERVAL_S": "20",
            "LOG_RETENTION_DAYS": "14", "LOG_FILE_MAX_MB": "5", "LOG_BACKUPS": "5",
            "JOURNAL_FILE_MAX_MB": "20", "DISK_BUDGET_MB": "300"}


def _settings_value(s: Settings, key: str):
    m = {"POLYBRAIN_MODE": s.mode, "POLYBRAIN_DATA_SOURCE": s.data_source, "SIM_SPEED": s.sim_speed,
         "BANKROLL": s.bankroll, "STUDENT_T_NU": s.nu, "MIN_EDGE": s.min_edge, "MIN_TAU_S": s.min_tau_s,
         "MAX_TAU_S": s.max_tau_s, "EVAL_INTERVAL_S": s.eval_interval_s, "TAKER_FEE_RATE": s.taker_fee_rate,
         "SLIPPAGE_BUFFER": s.slippage_buffer, "KELLY_FRACTION": s.kelly_fraction, "MAX_STAKE": s.max_stake,
         "LLM_ENABLED": s.llm_enabled, "LLM_BASE_URL": s.llm_base_url, "LLM_MODEL": s.llm_model,
         "LLM_KEEP_ALIVE": s.llm_keep_alive}
    return m.get(key, os.environ.get(key, DEFAULTS.get(key, "")))


def get_settings(s: Settings) -> dict:
    fields = [{"key": k, "type": t, "label": lbl, "group": g, "options": o, "value": _settings_value(s, k)}
              for k, (t, lbl, g, o) in EDITABLE.items()]
    return {"fields": fields, "env_exists": ENV_PATH.exists(),
            "secrets": {"ANTHROPIC_API_KEY": bool(os.environ.get("ANTHROPIC_API_KEY")),
                        "POLY_PRIVATE_KEY": bool(os.environ.get("POLY_PRIVATE_KEY"))}}


def _coerce(key: str, raw) -> str:
    t, _, _, opts = EDITABLE[key]
    if t == "bool":
        return "true" if str(raw).lower() in ("1", "true", "yes", "on") else "false"
    if t == "float":
        return str(float(raw))
    v = str(raw).strip()
    if opts and v not in opts:
        raise ValueError(f"{key}: valor inválido {v!r}")
    if any(c in v for c in "\n\r#"):
        raise ValueError(f"{key}: caracteres no permitidos")
    return v


def save_settings(values: dict) -> dict:
    """Valida, reescribe solo las claves editables en .env (conserva el resto) y
    comprueba que la configuración resultante sea válida antes de escribir."""
    clean = {k: _coerce(k, v) for k, v in values.items() if k in EDITABLE}
    lines = ENV_PATH.read_text().splitlines() if ENV_PATH.exists() else \
        (ROOT / ".env.example").read_text().splitlines()
    seen, out = set(), []
    for line in lines:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in clean:
            out.append(f"{k}={clean[k]}")
            seen.add(k)
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in clean.items() if k not in seen]
    # validar en un entorno temporal
    old = dict(os.environ)
    try:
        os.environ.update(clean)
        Settings.from_env()
    finally:
        os.environ.clear()
        os.environ.update(old)
    ENV_PATH.write_text("\n".join(out) + "\n")
    return {"saved": sorted(clean), "restart_required": True}


# ------------------------------------------------------------------ pruebas
def _get(url: str, timeout: float = 4) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


WARM = os.environ.get("LAYA_KEEP_ALIVE", "10m")   # no descargar el modelo que también usa LAYA


def _loaded_models(base: str) -> list[str]:
    try:
        return [m["name"] for m in _get(base.rstrip("/") + "/api/ps", timeout=2).get("models", [])]
    except Exception:
        return []


def test_llm(engine, progress=None) -> dict:
    s, t0 = engine.s, time.perf_counter()
    res = {"target": "LLM", "url": s.llm_base_url, "model": s.llm_model, "enabled": s.llm_enabled}
    try:
        models = [m["name"] for m in _get(s.llm_base_url.rstrip("/") + "/api/tags").get("models", [])]
        res["server"] = True
        res["models"] = models[:20]
        res["model_installed"] = s.llm_model in models
        res["model_loaded"] = s.llm_model in _loaded_models(s.llm_base_url)
        res["server_ms"] = round((time.perf_counter() - t0) * 1000)
        if progress:
            progress({**res, "stage": "servidor OK · " + ("modelo en memoria, infiriendo…" if res["model_loaded"]
                                                         else "cargando modelo en memoria (1ª vez ~10 s)…")})
        if res["model_installed"]:
            ans = engine.llm.ask("Responde solo: OK", keep_alive=WARM, max_tokens=8)
            res["reply"] = ans[:120]
            res["ok"] = bool(ans)
        else:
            res["ok"] = False
            res["error"] = f"modelo no instalado: ollama pull {s.llm_model}"
    except Exception as e:
        res.update(ok=False, server=False, error=f"{type(e).__name__}: {e}")
    res["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    return res


def _probe_snapshots():
    """Instantánea sintética (no se opera) para probar el backend LAYA de extremo a extremo."""
    from agent.state_engine import Snapshot
    return [Snapshot(symbol="BTCUSDT", as_of=time.time(), mid=60000.0, spread_bps=1.2, imbalance=0.1,
                     rv_15m=1e-6, rv_60m=1e-6, ret_15m=0.001, ret_60m=0.002, trend_z=0.5, vol_z=1.0,
                     funding=0.0001, inventory=0.0, drawdown=0.0, daily_pnl_pct=0.0,
                     ages_s={"book": 1.0, "klines": 1.0})]


def test_laya(engine, progress=None) -> dict:
    from agent.reflex import make_laya
    laya = getattr(getattr(engine, "agent", None), "laya", None) or make_laya(engine.s)
    b = laya.backend
    res = {"target": "LAYA", "backend": b.name,
           "endpoint": getattr(b, "base", None) or getattr(b, "url", None), "model": getattr(b, "model", None)}
    t0 = time.perf_counter()
    if progress:
        loaded = res["endpoint"] and res["backend"] == "ollama" and res["model"] in _loaded_models(res["endpoint"])
        progress({**res, "stage": "modelo en memoria, evaluando…" if loaded or res["backend"] != "ollama"
                  else "cargando modelo en memoria (1ª vez ~10 s)…"})
    try:
        snaps = _probe_snapshots()
        dec = b.evaluate(snaps)
        d = next(iter(dec.values()))
        res.update(ok=True, decision=d.to_dict())
    except Exception as e:
        res.update(ok=False, error=f"{type(e).__name__}: {e}",
                   note="El agente usará la heurística (fallback) y no abrirá posiciones nuevas.")
    res["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    return res


# ------------------------------------------------------------------ reporte
def build_report(engine) -> dict:
    from agent.policy import PolicyParams
    from agent.risk import RiskLimits
    s = engine.s
    ag = getattr(engine, "agent", None)
    rep = {"version": VERSION, "generated_at": time.time(), "mode": s.mode, "data_source": s.data_source}

    # ---- motores
    pm_last = engine.cycles[-1] if engine.cycles else None
    rep["polymarket"] = {
        "running": engine.running, "model": "HAR (RV 1/5/15 min) → t-Student → edge neto de costes",
        "params": {"nu": s.nu, "min_edge": s.min_edge, "tau": [s.min_tau_s, s.max_tau_s],
                   "kelly_fraction": s.kelly_fraction, "max_stake": s.max_stake, "har": asdict(s.har)},
        "metrics": engine.tracker.metrics(),
        "open_positions": [p.__dict__ for p in engine.tracker.open.values()],
        "last_cycle": pm_last,
    }
    agent_info = {"running": bool(ag and ag.running), "initialized": ag is not None}
    if ag:
        agent_info.update(
            symbols=ag.symbols, interval_s=ag.interval, laya_backend=ag.laya.backend.name,
            laya_last=ag.laya.last_backend, laya_latency_ms=ag.laya.last_latency_ms, laya_errors=ag.laya.errors,
            brain_enabled=ag.brain.enabled, escalations=ag.escalations, killed=ag.risk.killed,
            kill_reason=ag.risk.kill_reason, equity_peak=ag.peak, realized=ag.acct.realized,
            positions={k: v for k, v in ag.acct.pos.items()},
            last_decisions=[{k: r.get(k) for k in ("symbol", "regime", "direction", "direction_confidence",
                                                    "p_up", "setup_quality", "risk_state", "toxic_flow",
                                                    "fired", "intent", "risk")}
                            for r in getattr(ag, "last_rows", [])],
            pending_outcomes=len(ag.pending))
    else:
        agent_info.update(laya_backend=os.environ.get("LAYA_BACKEND", "ollama"),
                          symbols=os.environ.get("AGENT_SYMBOLS", DEFAULTS["AGENT_SYMBOLS"]).split(","))
    rep["agent"] = agent_info
    rep["agents"] = [
        {"name": "LAYA (REFLEJO)", "role": "Evalúa microestructura y devuelve decisión tipada por símbolo",
         "backend": agent_info.get("laya_backend")},
        {"name": "CEREBRO", "role": f"Relectura profunda con Claude (escala si conf<0.60 o crisis)",
         "enabled": bool(os.environ.get("ANTHROPIC_API_KEY"))},
        {"name": "Política (código)", "role": "Convierte decisión en intención: umbrales + ¼ Kelly"},
        {"name": "Capa de riesgo (código)", "role": "Chequeo pre-orden y de cartera; kill switch"},
        {"name": "LLM local", "role": "Solo consultivo: analiza métricas, nunca decide",
         "model": s.llm_model, "enabled": s.llm_enabled},
        {"name": "Revisión nocturna", "role": "00:05 UTC: calibración (Brier) y propuesta de esquema (requiere aprobación)"},
    ]
    pp, rl = PolicyParams(), RiskLimits()
    rep["rules"] = {
        "policy": asdict(pp), "risk": asdict(rl),
        "text": [
            "Sin entradas en régimen «crisis», dirección neutral o flujo tóxico.",
            f"setup_quality ≥ {pp.min_setup_quality} y confianza > {pp.min_confidence}.",
            "risk_state debe ser «safe»; si LAYA está en fallback no se abren posiciones.",
            f"Tamaño: Kelly × {pp.kelly_cap}; stop = {pp.stop_sigmas}σ15m, objetivo = {pp.reward_risk}× stop.",
            f"Riesgo: DD ≤ {rl.max_drawdown:.0%}, pérdida diaria ≤ {rl.max_daily_loss:.0%}, "
            f"posición ≤ {rl.max_position_frac:.0%}, bruto ≤ {rl.max_gross_frac:.0%}, spread ≤ {rl.max_spread_bps} bps.",
            f"Polymarket: τ∈[{s.min_tau_s:.0f},{s.max_tau_s:.0f}] s, edge > {s.min_edge}, una entrada por mercado, hold a resolución.",
            "LIVE no implementado: LiveBroker se niega a operar.",
        ]}

    # ---- por qué hay / no hay posiciones
    why = []
    n_open = len(rep["polymarket"]["open_positions"]) + len(agent_info.get("positions", {}) or {})
    if not engine.running and not agent_info["running"]:
        why.append("Ningún motor está corriendo: pulsa «▶ AGENTE» o «POLYMARKET ▶».")
    if agent_info["running"]:
        if agent_info.get("killed"):
            why.append(f"Kill switch disparado ({agent_info.get('kill_reason')}): no hay entradas hasta REARMAR.")
        if "fallback" in str(agent_info.get("laya_last", "")):
            why.append(f"LAYA degradado ({agent_info['laya_last']}): la política bloquea entradas nuevas.")
        for d in agent_info.get("last_decisions", []):
            if d["fired"]:
                why.append(f"{d['symbol']}: ORDEN ejecutada ({d['direction']}).")
            else:
                why.append(f"{d['symbol']}: sin entrada → {d['intent']}" + (f" · riesgo: {d['risk']}" if d['risk'] else ""))
    if engine.running:
        if pm_last:
            why.append(f"Polymarket {pm_last['market']}: {pm_last['decision']} → {pm_last['reason']}")
        else:
            why.append("Polymarket: calentando buffer (necesita ≥ 901 s de precios) o sin libro.")
    rep["positions_summary"] = {"open": n_open, "why": why}

    # ---- qué falta
    todo = []
    if not s.llm_enabled:
        todo.append("LLM deshabilitado (LLM_ENABLED=false).")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        todo.append("CEREBRO sin ANTHROPIC_API_KEY: no hay escalado en baja confianza.")
    if s.data_source == "simulated":
        todo.append("Polymarket usa datos y libro SIMULADOS; cambia a «live» en Ajustes para datos reales (solo lectura).")
    if not (ROOT / "agent" / "schema_versions" / "current.json").exists():
        todo.append("No hay esquema LAYA aprobado (current.json): se usan instrucciones por defecto.")
    if s.har.beta0 == -1.866:
        todo.append("β HAR por defecto: recalibrar con datos reales (HARModel.fit).")
    todo.append("Ejecución LIVE no implementada (por diseño).")
    rep["missing"] = todo
    from runtime.logrotate import cleanup
    rep["logs"] = cleanup()
    return rep
