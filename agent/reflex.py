"""LAYA (REFLEJO) y escalado al CEREBRO.

Backends de LAYA, todos con la misma interfaz `evaluate(snapshots) -> {symbol: LayaDecision}`:
  * OllamaBackend    — por defecto, modelo local con salida estructurada (JSON Schema).
  * LayaMLXBackend   — servidor HTTP compatible OpenAI (p. ej. laya-mlx / mlx_lm.server)
                       en LAYA_MLX_URL, si lo ejecutas tú.
  * HeuristicBackend — determinista, sin LLM: fallback y base para pruebas.
Escalado (BrainEscalation): Claude Opus 5.5 vía API de Anthropic, solo si hay
ANTHROPIC_API_KEY y el riesgo lo pide (confianza < 0.60 o régimen = crisis).
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

from agent.laya_schema import LayaDecision, json_schema, parse_batch, SchemaError
from agent.state_engine import Snapshot

SCHEMA_DIR = Path(__file__).resolve().parent / "schema_versions"
DEFAULT_INSTRUCTIONS = (
    "Eres LAYA, un evaluador de microestructura. Recibes instantáneas numéricas causales "
    "(una por símbolo) y devuelves SOLO JSON con una decisión por símbolo. "
    "p_up = probabilidad calibrada de que el mid suba en los próximos 15 minutos. "
    "direction_confidence = max(p_up, 1-p_up) si direction != neutral. "
    "Sé conservador: setup_quality 3 solo con tendencia, imbalance y volumen alineados; "
    "toxic_flow=true si spread ancho + imbalance extremo + volumen anómalo. "
    "risk_state refleja drawdown, inventario y pnl diario de la instantánea. "
    "No inventes datos que no estén en la instantánea."
)


def _post(url: str, payload: dict, headers: dict | None = None, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def load_instructions() -> tuple[int, str]:
    cur = SCHEMA_DIR / "current.json"
    if cur.exists():
        d = json.loads(cur.read_text())
        return int(d["version"]), d["instructions"]
    return 1, DEFAULT_INSTRUCTIONS


def _user_prompt(snaps: list[Snapshot]) -> str:
    return "Instantáneas:\n" + "\n".join(s.to_prompt() for s in snaps)


class HeuristicBackend:
    name = "heuristic"

    def evaluate(self, snaps: list[Snapshot]) -> dict[str, LayaDecision]:
        out = {}
        for s in snaps:
            rv = s.rv_60m
            regime = ("crisis" if s.drawdown > 0.12 or abs(s.ret_60m) > 0.06 else
                      "high_vol" if rv > 2.5e-4 else
                      "trending" if abs(s.trend_z) > 1.0 else "mean-reverting")
            score = 0.6 * s.trend_z + 1.5 * s.imbalance if regime == "trending" else -0.5 * s.trend_z + s.imbalance
            p_up = 1 / (1 + pow(2.718281828, -score))
            p_up = min(max(0.5 + (p_up - 0.5) * 0.8, 0.02), 0.98)       # encoger hacia 0.5
            direction = "long" if p_up > 0.55 else "short" if p_up < 0.45 else "neutral"
            toxic = s.spread_bps > 8 and abs(s.imbalance) > 0.7 and s.vol_z > 3
            quality = int(abs(s.trend_z) > 1) + int(abs(s.imbalance) > 0.25) + int(s.vol_z > 1.2)
            risk = "reduce" if s.drawdown > 0.10 or s.daily_pnl_pct < -0.03 else \
                   "near_limit" if s.drawdown > 0.07 or abs(s.inventory) > 0.8 else "safe"
            out[s.symbol] = LayaDecision(s.symbol, regime, direction, max(p_up, 1 - p_up), p_up,
                                         toxic, 0 if toxic else quality, risk, "heurística determinista")
        return out


class OllamaBackend:
    name = "ollama"

    def __init__(self, base_url: str, model: str, keep_alive: str = "10m", timeout: float = 60):
        self.base, self.model, self.keep_alive, self.timeout = base_url.rstrip("/"), model, keep_alive, timeout

    def evaluate(self, snaps: list[Snapshot]) -> dict[str, LayaDecision]:
        symbols = [s.symbol for s in snaps]
        _, instructions = load_instructions()
        out = _post(self.base + "/api/chat", {
            "model": self.model, "stream": False, "keep_alive": self.keep_alive, "think": False,
            "format": json_schema(symbols), "options": {"temperature": 0.0, "num_ctx": 4096},
            "messages": [{"role": "system", "content": instructions},
                         {"role": "user", "content": _user_prompt(snaps)}],
        }, timeout=self.timeout)
        return parse_batch(json.loads(out["message"]["content"]), symbols)

    def unload(self):
        try:
            _post(self.base + "/api/generate", {"model": self.model, "keep_alive": 0}, timeout=5)
        except Exception:
            pass


class LayaMLXBackend:
    """Servidor OpenAI-compatible (laya-mlx, mlx_lm.server…) que ejecutas tú en local."""
    name = "laya-mlx"

    def __init__(self, url: str, model: str = "default", timeout: float = 30):
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout

    def evaluate(self, snaps: list[Snapshot]) -> dict[str, LayaDecision]:
        symbols = [s.symbol for s in snaps]
        _, instructions = load_instructions()
        out = _post(self.url + "/v1/chat/completions", {
            "model": self.model, "temperature": 0.0,
            "response_format": {"type": "json_schema", "json_schema": {"name": "laya", "schema": json_schema(symbols)}},
            "messages": [{"role": "system", "content": instructions},
                         {"role": "user", "content": _user_prompt(snaps)}],
        }, timeout=self.timeout)
        return parse_batch(json.loads(out["choices"][0]["message"]["content"]), symbols)


class Laya:
    """Fachada con fallback: si el backend falla o viola el esquema, usa la heurística
    y marca la decisión como degradada (la política la trata con más cautela)."""

    def __init__(self, backend, fallback=None):
        self.backend, self.fallback = backend, fallback or HeuristicBackend()
        self.last_latency_ms = 0.0
        self.last_backend = backend.name
        self.errors = 0

    def evaluate(self, snaps: list[Snapshot]) -> dict[str, LayaDecision]:
        t0 = time.perf_counter()
        try:
            res = self.backend.evaluate(snaps)
            self.last_backend = self.backend.name
        except (SchemaError, OSError, KeyError, ValueError) as e:
            self.errors += 1
            res = self.fallback.evaluate(snaps)
            self.last_backend = f"{self.fallback.name} (fallback: {type(e).__name__})"
        self.last_latency_ms = (time.perf_counter() - t0) * 1000
        return res


def make_laya(settings) -> Laya:
    kind = os.environ.get("LAYA_BACKEND", "ollama").lower()
    if kind == "laya-mlx":
        return Laya(LayaMLXBackend(os.environ.get("LAYA_MLX_URL", "http://localhost:8080")))
    if kind == "heuristic":
        return Laya(HeuristicBackend())
    return Laya(OllamaBackend(settings.llm_base_url, settings.llm_model,
                              os.environ.get("LAYA_KEEP_ALIVE", "10m")))


class BrainEscalation:
    """CEREBRO: relectura profunda con Claude Opus 5.5. Solo asesora; su salida
    pasa por el mismo esquema y la misma capa de riesgo. Sin clave => deshabilitado."""

    MODEL = "claude-opus-5-5"

    def __init__(self):
        self.key = os.environ.get("ANTHROPIC_API_KEY", "")

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def reread(self, snap: Snapshot, dec: LayaDecision) -> LayaDecision | None:
        if not self.enabled:
            return None
        prompt = (f"{DEFAULT_INSTRUCTIONS}\nLAYA propuso: {json.dumps(dec.to_dict())}\n"
                  f"Instantánea: {snap.to_prompt()}\nRelee en profundidad y responde SOLO con el "
                  'JSON {"decisions":[...]} con una decisión para ' + snap.symbol)
        out = _post("https://api.anthropic.com/v1/messages",
                    {"model": self.MODEL, "max_tokens": 1024,
                     "messages": [{"role": "user", "content": prompt}]},
                    headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"}, timeout=120)
        text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
        text = text[text.find("{"): text.rfind("}") + 1]
        return parse_batch(json.loads(text), [snap.symbol])[snap.symbol]
