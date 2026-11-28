from config.settings import Settings
from backtest.replay_engine import run_backtest


def test_backtest_runs_multiprocess():
    res = run_backtest(Settings(), n_markets=8, workers=2, step_s=60)
    assert res["markets"] == 8 and res["workers"] == 2
    assert res["evaluations"] > 0
    assert 0.0 <= res["win_rate"] <= 1.0
