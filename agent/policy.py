"""Política: decide en código si una decisión de LAYA dispara y con qué tamaño."""
from __future__ import annotations

from dataclasses import dataclass

from agent.laya_schema import LayaDecision


@dataclass(frozen=True)
class PolicyParams:
    min_setup_quality: int = 2
    min_confidence: float = 0.80
    escalate_below: float = 0.60
    kelly_cap: float = 0.25          # tope: un cuarto de Kelly
    reward_risk: float = 1.5         # objetivo / stop (b en Kelly)
    stop_sigmas: float = 2.0         # stop = k · σ_15m


@dataclass
class Intent:
    fire: bool
    reason: str
    side: str = ""                   # long | short
    kelly: float = 0.0
    frac_equity: float = 0.0         # fracción de equity a ARRIESGAR
    escalate: bool = False


def kelly_fraction(p: float, b: float) -> float:
    """Kelly para apuesta con pago b:1 — f* = p − (1 − p)/b (0 si negativo)."""
    return max(0.0, p - (1 - p) / b)


def needs_escalation(d: LayaDecision, pp: PolicyParams) -> bool:
    return d.direction_confidence < pp.escalate_below or d.regime == "crisis"


def evaluate(d: LayaDecision, pp: PolicyParams = PolicyParams(), degraded: bool = False) -> Intent:
    esc = needs_escalation(d, pp)
    if d.regime == "crisis":
        return Intent(False, "régimen crisis: sin entradas", escalate=True)
    if d.direction == "neutral":
        return Intent(False, "neutral", escalate=esc)
    if d.toxic_flow:
        return Intent(False, "flujo tóxico", escalate=esc)
    if d.setup_quality < pp.min_setup_quality:
        return Intent(False, f"setup {d.setup_quality} < {pp.min_setup_quality}", escalate=esc)
    if d.direction_confidence <= pp.min_confidence:
        return Intent(False, f"confianza {d.direction_confidence:.2f} ≤ {pp.min_confidence}", escalate=esc)
    if d.risk_state != "safe":
        return Intent(False, f"risk_state={d.risk_state}", escalate=esc)
    if degraded:
        return Intent(False, "LAYA degradado (fallback): sin entradas nuevas")
    p_win = d.p_up if d.direction == "long" else 1 - d.p_up
    if (d.direction == "long") != (d.p_up > 0.5):
        return Intent(False, "dirección incoherente con p_up")
    k = kelly_fraction(p_win, pp.reward_risk)
    frac = k * pp.kelly_cap          # Kelly fraccional: nunca más de ¼ de f*
    if frac <= 0:
        return Intent(False, "Kelly ≤ 0")
    return Intent(True, "dispara", d.direction, k, frac)


def position_units(frac_equity_at_risk: float, equity: float, mid: float, sigma_15m: float,
                   pp: PolicyParams = PolicyParams()) -> tuple[float, float]:
    """Convierte riesgo (fracción de equity) en unidades usando stop = k·σ. Devuelve (unidades, stop_dist)."""
    stop_dist = max(pp.stop_sigmas * sigma_15m * mid, mid * 0.001)
    return frac_equity_at_risk * equity / stop_dist, stop_dist
