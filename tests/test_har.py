import math

import numpy as np
import pytest

from data.simulator import simulate_prices
from models.har_model import HARModel, log_returns, realized_variance, rv_features


def test_rv_windows_exact():
    # rendimiento constante r => RV_k = k·60·r²
    r = 1e-4
    prices = 100 * np.exp(r * np.arange(1001))
    rv1, rv5, rv15 = rv_features(prices)
    assert rv1 == pytest.approx(60 * r * r)
    assert rv5 == pytest.approx(300 * r * r)
    assert rv15 == pytest.approx(900 * r * r)


def test_rv_uses_only_last_window():
    rets = np.zeros(900)
    rets[-1] = 0.01          # solo el último segundo tiene movimiento
    rets[0] = 0.5            # fuera de RV_1 y RV_5, dentro de RV_15
    assert realized_variance(rets, 60) == pytest.approx(1e-4)
    assert realized_variance(rets, 900) == pytest.approx(0.25 + 1e-4)


def test_log_returns_short_series():
    assert log_returns([100]).size == 0


def test_har_floor_handles_zero_variance():
    m = HARModel()
    v = m.project_variance(0.0, 0.0, 0.0, 300)
    assert v > 0 and math.isfinite(v)


def test_har_projection_scales_with_tau():
    m = HARModel()
    a = m.project_variance(1e-6, 5e-6, 1.5e-5, 100)
    b = m.project_variance(1e-6, 5e-6, 1.5e-5, 400)
    assert b == pytest.approx(4 * a)


def test_har_unit_betas_reproduce_rate():
    m = HARModel(beta0=0.0, beta1=0.0, beta5=0.0, beta15=1.0)
    rate = 1e-8
    assert m.predict_rate(rate * 60, rate * 300, rate * 900) == pytest.approx(rate)


def test_har_fit_recovers_scale():
    prices = simulate_prices(6 * 3600, seed=3)
    m = HARModel().fit(prices)
    r = log_returns(prices)
    true_rate = float(np.mean(r * r))
    rv = rv_features(prices[-901:])
    # la proyección debe estar en el mismo orden de magnitud que la tasa empírica
    assert 0.3 < m.predict_rate(*rv) / true_rate < 3.0
    assert m.beta1 + m.beta5 + m.beta15 < 1.2
