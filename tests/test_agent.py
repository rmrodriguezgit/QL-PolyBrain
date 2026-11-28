import json

import numpy as np
import pytest

from agent import nightly_review as nr
from agent.broker import PaperAccount, walk_book
from agent.laya_schema import LayaDecision, SchemaError, json_schema, parse_batch, parse_decision
from agent.policy import PolicyParams, evaluate, kelly_fraction, needs_escalation
from agent.reflex import HeuristicBackend, Laya
from agent.risk import RiskManager, RiskLimits
from agent.state_engine import Book, Candle, CausalityError, Portfolio, build_snapshot


def _candles(n=120, t0=1000.0, drift=0.0):
    px = 100 * np.exp(np.cumsum(np.full(n, drift) + 0.001 * np.sin(np.arange(n))))
    return [Candle(t0 + 60 * i, t0 + 60 * (i + 1), p, p * 1.001, p * 0.999, p, 10.0) for i, p in enumerate(px)]


def _book(ts, mid=100.0):
    return Book(ts, tuple((mid - 0.01 * (i + 1), 5.0) for i in range(10)),
                tuple((mid + 0.01 * (i + 1), 5.0) for i in range(10)))


def _pf():
    return Portfolio(1000, 1000, 1000)


# ------------------------------------------------------------ motor de estado
def test_snapshot_is_compact_and_causal():
    cs = _candles()
    as_of = cs[-1].close_time
    s = build_snapshot("BTCUSDT", cs, _book(as_of - 1), as_of, _pf(), (0.0001, as_of - 5))
    assert len(s.to_prompt()) <= 1400            # < 400 tokens
    assert s.mid == pytest.approx(100.0)


def test_snapshot_ignores_future_candles():
    cs = _candles()
    as_of = cs[-10].close_time
    s = build_snapshot("X", cs, _book(as_of), as_of, _pf())
    s2 = build_snapshot("X", cs[:-9], _book(as_of), as_of, _pf())
    assert s.ret_15m == s2.ret_15m and s.rv_60m == s2.rv_60m


def test_snapshot_rejects_future_book_and_funding():
    cs = _candles()
    as_of = cs[-1].close_time
    with pytest.raises(CausalityError):
        build_snapshot("X", cs, _book(as_of + 1), as_of, _pf())
    with pytest.raises(CausalityError):
        build_snapshot("X", cs, _book(as_of), as_of, _pf(), (0.0, as_of + 10))


# ------------------------------------------------------------ esquema LAYA
RAW = {"symbol": "BTCUSDT", "regime": "trending", "direction": "long", "direction_confidence": 0.1,
       "p_up": 0.86, "toxic_flow": False, "setup_quality": 3, "risk_state": "safe"}


def test_schema_derives_confidence_from_p_up():
    d = parse_decision(RAW)
    assert d.direction_confidence == pytest.approx(0.86)   # el modelo no fija la confianza


def test_schema_contradiction_becomes_neutral():
    d = parse_decision({**RAW, "p_up": 0.2})
    assert d.direction == "neutral"


@pytest.mark.parametrize("bad", [{"regime": "bull"}, {"setup_quality": 5}, {"toxic_flow": "no"}, {"p_up": 1.5}])
def test_schema_rejects_out_of_domain(bad):
    with pytest.raises(SchemaError):
        parse_decision({**RAW, **bad})


def test_batch_requires_all_symbols():
    with pytest.raises(SchemaError):
        parse_batch({"decisions": [RAW]}, ["BTCUSDT", "ETHUSDT"])
    assert "decisions" in json_schema(["BTCUSDT"])["properties"]


# ------------------------------------------------------------ política
def _dec(**kw):
    base = dict(symbol="X", regime="trending", direction="long", direction_confidence=0.86, p_up=0.86,
                toxic_flow=False, setup_quality=2, risk_state="safe")
    return LayaDecision(**{**base, **kw})


def test_policy_fires_and_caps_quarter_kelly():
    i = evaluate(_dec())
    assert i.fire and i.side == "long"
    assert i.frac_equity == pytest.approx(0.25 * kelly_fraction(0.86, 1.5))


@pytest.mark.parametrize("kw,reason", [
    ({"setup_quality": 1}, "setup"), ({"direction_confidence": 0.8, "p_up": 0.8}, "confianza"),
    ({"risk_state": "near_limit"}, "risk_state"), ({"toxic_flow": True}, "tóxico"),
    ({"regime": "crisis"}, "crisis"), ({"direction": "neutral"}, "neutral")])
def test_policy_gates(kw, reason):
    i = evaluate(_dec(**kw))
    assert not i.fire and reason in i.reason


def test_escalation_rules():
    assert needs_escalation(_dec(direction_confidence=0.55), PolicyParams())
    assert needs_escalation(_dec(regime="crisis"), PolicyParams())
    assert not needs_escalation(_dec(), PolicyParams())


def test_degraded_laya_never_opens():
    assert not evaluate(_dec(), degraded=True).fire


# ------------------------------------------------------------ riesgo
def _pre(rm, **kw):
    args = dict(equity=1000, peak=1000, day_start=1000, current_notional=0, order_notional=100,
                gross_notional=0, spread_bps=1, data_age_s=1)
    return rm.pre_trade(**{**args, **kw})


def test_risk_drawdown_trips_kill_switch():
    rm = RiskManager(RiskLimits())
    assert not _pre(rm, equity=840, peak=1000).ok
    assert rm.killed
    assert not _pre(rm).ok                       # sigue bloqueado
    assert _pre(rm, reduces_risk=True).ok        # cerrar siempre se permite


def test_risk_limits():
    rm = RiskManager(RiskLimits())
    assert not _pre(rm, order_notional=300).ok               # > 25 % equity
    assert not _pre(rm, equity=940, day_start=1000, peak=1000).ok  # pérdida diaria 6 %
    assert not _pre(rm, spread_bps=50).ok
    assert not _pre(rm, data_age_s=500).ok
    assert _pre(rm).ok


# ------------------------------------------------------------ broker / fallback
def test_paper_round_trip():
    acct = PaperAccount(1000, fee_bps=0)
    b = _book(0)
    acct.fill("X", 1.0, b, 0)
    acct.fill("X", -1.0, b, 1)
    assert acct.realized == pytest.approx(-0.02)   # cruzar el spread dos veces
    assert walk_book(b, 7)[1] == 7


class _Broken:
    name = "broken"

    def evaluate(self, snaps):
        raise SchemaError("json roto")


def test_laya_falls_back_to_heuristic():
    cs = _candles()
    as_of = cs[-1].close_time
    snap = build_snapshot("X", cs, _book(as_of), as_of, _pf())
    laya = Laya(_Broken())
    out = laya.evaluate([snap])
    assert "fallback" in laya.last_backend and out["X"].symbol == "X"
    assert HeuristicBackend().evaluate([snap])["X"].regime in ("trending", "mean-reverting", "high_vol", "crisis")


# ------------------------------------------------------------ revisión nocturna
def test_brier_and_review():
    assert nr.brier(np.array([1.0, 0.0]), np.array([1.0, 0.0])) == 0
    rows = [{"p_up": 0.7, "outcome_up": i % 10 < 7, "direction": "long", "fired": i % 2 == 0}
            for i in range(100)]
    res = nr.review(rows)
    assert res["n"] == 100 and res["brier"] < res["brier_climatology"] + 1e-9
    assert json.dumps(res)
