"""Modelo HAR intradía en log-varianza.

Convenciones (críticas para la coherencia de escalas):
  * Precios muestreados cada 1 s; r_t = ln(S_t / S_{t-1}).
  * RV_k = Σ r² sobre los últimos k minutos (varianza acumulada, no anualizada).
  * Se modela la *tasa* de varianza por segundo, rate_k = RV_k / (60·k),
    porque así las tres ventanas y el horizonte τ comparten unidades:

        ln(rate_τ) = β0 + β1 ln(rate_1) + β5 ln(rate_5) + β15 ln(rate_15)
        v_τ        = rate_τ · τ          (varianza de ln(S_T/S_t))
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

WINDOWS_S = (60, 300, 900)


def log_returns(prices) -> np.ndarray:
    p = np.asarray(prices, dtype=np.float64)
    if p.size < 2:
        return np.empty(0)
    return np.diff(np.log(p))


def realized_variance(returns: np.ndarray, window: int) -> float:
    """Σ r² de los últimos `window` rendimientos (usa los disponibles si faltan)."""
    if returns.size == 0:
        return 0.0
    r = returns[-window:]
    return float(np.dot(r, r))


def rv_features(prices) -> tuple[float, float, float]:
    """(RV_1, RV_5, RV_15) a partir de precios de 1 s."""
    r = log_returns(prices)
    return tuple(realized_variance(r, w) for w in WINDOWS_S)  # type: ignore[return-value]


@dataclass
class HARModel:
    beta0: float = -1.866
    beta1: float = 0.2
    beta5: float = 0.3
    beta15: float = 0.4
    var_floor: float = 1e-14

    @classmethod
    def from_params(cls, p) -> "HARModel":
        return cls(p.beta0, p.beta1, p.beta5, p.beta15, p.var_floor)

    @property
    def betas(self) -> np.ndarray:
        return np.array([self.beta0, self.beta1, self.beta5, self.beta15])

    def _log_rates(self, rv1, rv5, rv15) -> np.ndarray:
        rates = np.array([rv1 / 60.0, rv5 / 300.0, rv15 / 900.0], dtype=np.float64)
        return np.log(np.maximum(rates, self.var_floor))

    def predict_rate(self, rv1: float, rv5: float, rv15: float) -> float:
        x = self._log_rates(rv1, rv5, rv15)
        return float(np.exp(self.beta0 + self.betas[1:] @ x))

    def project_variance(self, rv1: float, rv5: float, rv15: float, tau_s: float) -> float:
        """v_τ: varianza proyectada de ln(S_T/S_t) para τ segundos restantes."""
        if tau_s <= 0:
            return 0.0
        return max(self.predict_rate(rv1, rv5, rv15), self.var_floor) * tau_s

    # ------------------------------------------------------------------ fit
    @staticmethod
    def design(prices, horizons=(60, 300, 600, 900), step: int = 30, floor: float = 1e-14):
        """Construye (X, y) vectorizado con sumas acumuladas de r²."""
        r = log_returns(prices)
        c = np.concatenate([[0.0], np.cumsum(r * r)])
        n = r.size
        Xs, ys = [], []
        for h in horizons:
            idx = np.arange(900, n - h + 1, step)
            if idx.size == 0:
                continue
            feats = [(c[idx] - c[idx - w]) / w for w in WINDOWS_S]
            fut = (c[idx + h] - c[idx]) / h
            X = np.column_stack([np.ones(idx.size)] + [np.log(np.maximum(f, floor)) for f in feats])
            Xs.append(X)
            ys.append(np.log(np.maximum(fut, floor)))
        if not Xs:
            raise ValueError("serie demasiado corta para calibrar HAR (≥ 900 s + horizonte)")
        return np.vstack(Xs), np.concatenate(ys)

    def fit(self, prices, horizons=(60, 300, 600, 900), step: int = 30, ridge: float = 1e-6) -> "HARModel":
        """OLS (ridge mínimo) agrupando horizontes. Corrige el sesgo de Jensen:
        E[rate] = exp(μ_log + σ²/2) bajo log-normalidad de los residuos."""
        X, y = self.design(prices, horizons, step, self.var_floor)
        A = X.T @ X + ridge * np.eye(X.shape[1])
        b = np.linalg.solve(A, X.T @ y)
        resid = y - X @ b
        b[0] += 0.5 * float(np.var(resid))
        self.beta0, self.beta1, self.beta5, self.beta15 = map(float, b)
        return self
