"""Generador sintético de precios (vol estocástica + colas t) y libros Up/Down.

Sirve para demo offline, pruebas y backtests reproducibles. NO representa la
liquidez real de Polymarket: el market-maker sintético es deliberadamente ruidoso.
"""
from __future__ import annotations

import math

import numpy as np

from models.student_t_model import price_up_down

SECONDS_PER_YEAR = 365 * 86400


def simulate_prices(n: int, seed: int = 0, s0: float = 95_000.0, annual_vol: float = 0.5,
                    vol_of_vol: float = 0.02, persistence: float = 0.999, nu: float = 4.0) -> np.ndarray:
    """Precios de 1 s con log-vol AR(1) e innovaciones t_ν normalizadas."""
    rng = np.random.default_rng(seed)
    base = math.log(annual_vol / math.sqrt(SECONDS_PER_YEAR))
    lv = np.empty(n)
    shocks = rng.standard_normal(n) * vol_of_vol
    lv[0] = base
    for i in range(1, n):
        lv[i] = base + persistence * (lv[i - 1] - base) + shocks[i]
    eps = rng.standard_t(nu, n) * math.sqrt((nu - 2) / nu)
    r = np.exp(lv) * eps
    r[0] = 0.0
    return s0 * np.exp(np.cumsum(r))


class SyntheticBook:
    """Market-maker sintético: cotiza alrededor de su propia probabilidad ruidosa."""

    def __init__(self, seed: int = 0, spread: float = 0.02, depth: float = 200.0,
                 levels: int = 5, tick: float = 0.01, noise: float = 0.04):
        self.rng = np.random.default_rng(seed)
        self.spread, self.depth, self.levels, self.tick, self.noise = spread, depth, levels, tick, noise

    def quote(self, S: float, K: float, tau_s: float, true_rate: float, nu: float = 4.0):
        vol_err = math.exp(self.rng.normal(0, 0.35))
        p = price_up_down(S, K, true_rate * tau_s * vol_err, nu).p_up
        p = min(max(p + self.rng.normal(0, self.noise), 0.02), 0.98)
        return self._asks(p), self._asks(1 - p)

    def _asks(self, p: float):
        best = min(0.99, round(p + self.spread / 2, 2))
        return [(round(min(0.99, best + i * self.tick), 2), self.depth * (1 + i)) for i in range(self.levels)]


class SimulatedSpotFeed:
    """Feed en "tiempo simulado": avanza `speed` segundos por segundo real."""

    def __init__(self, seed: int = 0, warmup_s: int = 1800, horizon_s: int = 86400 * 2):
        self.prices = simulate_prices(warmup_s + horizon_s, seed)
        self.idx = warmup_s
        self.t0 = 1_700_000_000 - (1_700_000_000 % 900)  # alineado a ventanas de 15 min

    def now(self) -> float:
        return float(self.t0 + self.idx)

    def step(self) -> float:
        self.idx = min(self.idx + 1, self.prices.size - 1)
        return float(self.prices[self.idx])

    def history(self, n: int) -> np.ndarray:
        return self.prices[max(0, self.idx - n + 1): self.idx + 1]

    def price_at(self, ts: float) -> float:
        i = int(ts - self.t0)
        return float(self.prices[min(max(i, 0), self.idx)])

    def true_rate(self, window: int = 300) -> float:
        r = np.diff(np.log(self.history(window + 1)))
        return float(np.dot(r, r) / max(r.size, 1))
