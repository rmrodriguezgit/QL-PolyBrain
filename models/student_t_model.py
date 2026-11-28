"""Valoración Up/Down con t de Student y edge neto de costes.

Contrato Up: paga 1 si S_T ≥ K (K = precio de apertura de la ventana).
Sea X = ln(S_T/S_t) = μ_τ + s_τ·ε, ε ~ t_ν estándar.
    Up  ⇔ X ≥ ln(K/S)
    p_Up = 1 − T_ν((ln(K/S) − μ_τ) / s_τ),   p_Down = 1 − p_Up
Si S > K, ln(K/S) < 0 → z < 0 → p_Up > 0.5 (coherente).

Escala: Var(t_ν) = ν/(ν−2), así que para que Var(X) = v_τ:
    s_τ = sqrt(v_τ · (ν − 2) / ν)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

P_CLAMP = 1e-6


# ------------------------------------------------- t CDF (sin SciPy)
def _nz(v: float) -> float:
    return v if abs(v) > 1e-300 else 1e-300


def _betacf(a: float, b: float, x: float, max_iter: int = 300, eps: float = 3e-16) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = _nz(1.0 + aa / c)
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = _nz(1.0 + aa / c)
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc_reg(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_cdf(x: float, nu: float) -> float:
    if math.isinf(x):
        return 1.0 if x > 0 else 0.0
    tail = 0.5 * betainc_reg(nu / 2.0, 0.5, nu / (nu + x * x))
    return 1.0 - tail if x > 0 else tail


def t_scale(v_tau: float, nu: float) -> float:
    return math.sqrt(max(v_tau, 0.0) * (nu - 2.0) / nu)


@dataclass(frozen=True)
class Pricing:
    p_up: float
    p_down: float
    z: float
    s_tau: float


def price_up_down(S: float, K: float, v_tau: float, nu: float, mu_tau: float = 0.0) -> Pricing:
    if S <= 0 or K <= 0:
        raise ValueError("S y K deben ser > 0")
    s = t_scale(v_tau, nu)
    x = math.log(K / S) - mu_tau
    if s <= 0:  # sin varianza restante: resultado determinista (empate => Up)
        p_up = 1.0 if x <= 0 else 0.0
        z = -math.inf if x <= 0 else math.inf
    else:
        z = x / s
        p_up = 1.0 - t_cdf(z, nu)
    p_up = min(max(p_up, P_CLAMP), 1 - P_CLAMP)
    return Pricing(p_up, 1.0 - p_up, z, s)


# ------------------------------------------------- costes de ejecución
Level = tuple[float, float]  # (precio, tamaño en acciones)


def book_vwap(asks: Sequence[Level], shares: float) -> tuple[float, float]:
    """VWAP de compra recorriendo asks ascendentes. Devuelve (vwap, acciones_llenadas)."""
    remaining, notional, filled = shares, 0.0, 0.0
    for price, size in sorted(asks, key=lambda l: l[0]):
        if remaining <= 0:
            break
        take = min(size, remaining)
        notional += take * price
        filled += take
        remaining -= take
    return (notional / filled if filled > 0 else math.nan), filled


def fee_per_share(price: float, fee_rate: float) -> float:
    return fee_rate * price * (1.0 - price)


def effective_cost(asks: Sequence[Level], shares: float, fee_rate: float, slippage: float):
    """Coste total por acción (VWAP + fee + colchón) y ratio de llenado."""
    vwap, filled = book_vwap(asks, shares)
    if filled <= 0:
        return math.nan, 0.0
    return vwap + fee_per_share(vwap, fee_rate) + slippage, filled / shares


@dataclass(frozen=True)
class SideEdge:
    side: str
    prob: float
    cost: float
    edge: float
    fill_ratio: float


def evaluate_edges(pricing: Pricing, asks_up, asks_down, shares: float,
                   fee_rate: float, slippage: float) -> tuple[SideEdge, SideEdge]:
    out = []
    for side, prob, asks in (("UP", pricing.p_up, asks_up), ("DOWN", pricing.p_down, asks_down)):
        cost, fill = effective_cost(asks, shares, fee_rate, slippage)
        edge = prob - cost if not math.isnan(cost) else -math.inf
        out.append(SideEdge(side, prob, cost, edge, fill))
    return out[0], out[1]
