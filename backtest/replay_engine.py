"""Replay / backtest multi-núcleo de ciclos Up/Down.

Cada worker (proceso) simula su propio bloque de mercados de forma
independiente, de modo que no se copian arrays grandes entre procesos.
"""
from __future__ import annotations

import gc
import math
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np

from config.settings import Settings, HARParams
from data.simulator import simulate_prices, SyntheticBook
from execution.edge_filter import EdgeFilter
from execution.order_manager import stake_usd
from models.har_model import HARModel, rv_features
from models.student_t_model import price_up_down

PERIOD = 900


def calibrate(seed: int = 12345, hours: int = 24) -> HARModel:
    prices = simulate_prices(hours * 3600, seed)
    model = HARModel().fit(prices)
    del prices
    return model


def _run_chunk(args) -> dict:
    sdict, har, chunk_id, n_markets, seed, step_s = args
    har_params = sdict.pop("har")
    s = Settings(**sdict, har=HARParams(**har_params))
    model = HARModel(**har)
    ef = EdgeFilter(s)
    book = SyntheticBook(seed=seed + 7 * chunk_id + 1)
    prices = simulate_prices(PERIOD * (n_markets + 2), seed + 1000 * chunk_id)
    pnls, edges, evals = [], [], 0
    for m in range(n_markets):
        start = PERIOD * (m + 1)          # deja ≥ 900 s de historia para RV_15
        end = start + PERIOD
        K = prices[start]
        for t in range(start + PERIOD - int(s.max_tau_s), end - int(s.min_tau_s) + 1, step_s):
            tau = end - t
            hist = prices[t - 900: t + 1]
            rv1, rv5, rv15 = rv_features(hist)
            v_tau = model.project_variance(rv1, rv5, rv15, tau)
            pr = price_up_down(prices[t], K, v_tau, s.nu, s.mu_per_s * tau)
            r = np.diff(np.log(hist[-301:]))
            asks_up, asks_dn = book.quote(prices[t], K, tau, float(r @ r) / r.size, s.nu)
            # tamaño provisional con el mejor ask, luego se revalúa a ese tamaño
            prob, top = max(((pr.p_up, asks_up[0][0]), (pr.p_down, asks_dn[0][0])),
                            key=lambda c: c[0] - c[1])
            usd = stake_usd(prob, top, s.bankroll, s.kelly_fraction, s.max_stake, s.min_stake)
            evals += 1
            if usd <= 0:
                continue
            shares = usd / top
            d = ef.decide(tau, pr, asks_up, asks_dn, shares)
            if d.action == "SKIP":
                continue
            won = (prices[end] >= K) == (d.side.side == "UP")
            pnls.append((shares if won else 0.0) - shares * d.side.cost)
            edges.append(d.side.edge)
            break   # una entrada por mercado, hold hasta resolución
    del prices
    return {"pnls": pnls, "edges": edges, "evals": evals, "markets": n_markets}


def summarize(pnls: list[float], edges: list[float], evals: int, markets: int, secs: float) -> dict:
    p = np.asarray(pnls, dtype=float)
    cum = np.cumsum(p) if p.size else np.zeros(1)
    dd = float(np.max(np.maximum.accumulate(cum) - cum)) if p.size else 0.0
    return {
        "markets": markets, "evaluations": evals, "trades": int(p.size),
        "win_rate": float((p > 0).mean()) if p.size else 0.0,
        "avg_pnl": float(p.mean()) if p.size else 0.0,
        "cum_pnl": float(cum[-1]) if p.size else 0.0,
        "max_drawdown": dd,
        "avg_edge": float(np.mean(edges)) if edges else 0.0,
        "sharpe_per_trade": float(p.mean() / p.std()) if p.size > 1 and p.std() > 0 else 0.0,
        "equity_curve": cum[:: max(1, cum.size // 300)].round(4).tolist(),
        "elapsed_s": round(secs, 2),
    }


def run_backtest(settings: Settings, n_markets: int = 400, seed: int = 42,
                 workers: int | None = None, step_s: int = 15, progress=None) -> dict:
    t0 = time.perf_counter()
    workers = workers or settings.workers
    model = calibrate(seed + 99)
    har = {k: getattr(model, k) for k in ("beta0", "beta1", "beta5", "beta15", "var_floor")}
    sdict = replace(settings).to_dict()
    per = math.ceil(n_markets / workers)
    jobs = [(dict(sdict, har=dict(sdict["har"])), har, i, min(per, n_markets - i * per), seed, step_s)
            for i in range(workers) if n_markets - i * per > 0]
    pnls, edges, evals = [], [], 0
    with ProcessPoolExecutor(max_workers=len(jobs)) as pool:   # se libera al salir
        for i, res in enumerate(pool.map(_run_chunk, jobs)):
            pnls += res["pnls"]; edges += res["edges"]; evals += res["evals"]
            if progress:
                progress((i + 1) / len(jobs))
    out = summarize(pnls, edges, evals, n_markets, time.perf_counter() - t0)
    out["har_betas"] = {k: round(v, 4) for k, v in har.items() if k != "var_floor"}
    out["workers"] = len(jobs)
    gc.collect()
    return out
