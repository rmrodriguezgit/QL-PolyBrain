import math

import pytest

from config.settings import Settings
from execution.edge_filter import EdgeFilter
from execution.order_manager import kelly_fraction_binary, stake_usd
from execution.settlement_tracker import SettlementTracker, Position
from models.student_t_model import (book_vwap, effective_cost, price_up_down, t_cdf, t_scale)

# valores de referencia de la CDF t (tablas estándar)
@pytest.mark.parametrize("x,nu,expected", [
    (0.0, 4, 0.5), (1.0, 1, 0.75), (2.132, 4, 0.95), (-2.776, 4, 0.025),
    (1.96, 1e6, 0.975), (3.747, 4, 0.99),
])
def test_t_cdf_reference(x, nu, expected):
    assert t_cdf(x, nu) == pytest.approx(expected, abs=5e-4)


def test_t_cdf_symmetry():
    for x in (0.3, 1.7, 4.2):
        assert t_cdf(x, 5) + t_cdf(-x, 5) == pytest.approx(1.0, abs=1e-12)


def test_scale_matches_variance():
    v, nu = 4e-6, 4.0
    s = t_scale(v, nu)
    assert s * s * nu / (nu - 2) == pytest.approx(v)


def test_at_the_money_is_half():
    p = price_up_down(100.0, 100.0, 1e-5, 4)
    assert p.p_up == pytest.approx(0.5)
    assert p.p_up + p.p_down == pytest.approx(1.0)


def test_sign_convention_spot_above_strike_favours_up():
    assert price_up_down(101.0, 100.0, 1e-5, 4).p_up > 0.5
    assert price_up_down(99.0, 100.0, 1e-5, 4).p_up < 0.5


def test_more_variance_pulls_towards_half():
    lo = price_up_down(100.5, 100.0, 1e-6, 4).p_up
    hi = price_up_down(100.5, 100.0, 1e-4, 4).p_up
    assert lo > hi > 0.5


def test_zero_variance_is_deterministic():
    assert price_up_down(101, 100, 0.0, 4).p_up == pytest.approx(1.0, abs=1e-5)
    assert price_up_down(99, 100, 0.0, 4).p_up == pytest.approx(0.0, abs=1e-5)


def test_vwap_walks_book():
    asks = [(0.52, 10), (0.50, 10), (0.55, 100)]
    vwap, filled = book_vwap(asks, 25)
    assert filled == 25
    assert vwap == pytest.approx((10 * 0.50 + 10 * 0.52 + 5 * 0.55) / 25)


def test_effective_cost_includes_fee_and_slippage():
    cost, fill = effective_cost([(0.5, 100)], 10, fee_rate=0.1, slippage=0.01)
    assert cost == pytest.approx(0.5 + 0.1 * 0.25 + 0.01)
    assert fill == 1.0


def _settings(**kw):
    s = Settings(**kw)
    s.validate()
    return s


def test_edge_filter_buys_when_edge_exceeds_threshold():
    s = _settings(min_edge=0.03, slippage_buffer=0.0)
    pr = price_up_down(101.0, 100.0, 1e-5, 4)        # p_up alto
    d = EdgeFilter(s).decide(300, pr, [(0.60, 1000)], [(0.45, 1000)], 10)
    assert d.action == "BUY_UP" and d.side.edge > 0.03


def test_edge_filter_skips_outside_tau_and_illiquid():
    s = _settings()
    pr = price_up_down(101.0, 100.0, 1e-5, 4)
    assert EdgeFilter(s).decide(10, pr, [(0.6, 1000)], [(0.4, 1000)], 10).action == "SKIP"
    assert "liquidez" in EdgeFilter(s).decide(300, pr, [(0.6, 1)], [(0.4, 1)], 10).reason


def test_kelly_binary():
    assert kelly_fraction_binary(0.6, 0.5) == pytest.approx(0.2)
    assert kelly_fraction_binary(0.4, 0.5) == 0.0
    assert stake_usd(0.6, 0.5, 1000, 0.25, 30, 1) == 30   # acotado


def test_settlement_pnl_and_drawdown():
    t = SettlementTracker()
    t.add(Position("m1", "UP", 10, 0.6, 100.0, 0, 0))
    t.add(Position("m2", "DOWN", 10, 0.5, 100.0, 0, 0))
    assert t.settle("m1", 99.0).pnl == pytest.approx(-6.0)
    assert t.settle("m2", 99.0).pnl == pytest.approx(5.0)
    m = t.metrics()
    assert m["trades"] == 2 and m["max_drawdown"] == pytest.approx(6.0)


def test_live_mode_requires_confirmation():
    with pytest.raises(ValueError):
        _settings(mode="LIVE")
