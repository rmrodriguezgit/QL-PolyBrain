"""Bucle en vivo del agente (paper trading con datos reales de Binance).

Por cada vela/bloque:
  datos (paralelo por símbolo) -> instantáneas causales -> stops/objetivos (código)
  -> LAYA (una llamada para todos) -> escalado opcional al CEREBRO -> política
  -> riesgo pre-orden -> broker de papel -> diario -> telemetría.
"""
from __future__ import annotations

import gc
import json
import math
import os
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from agent import market_data as md
from agent import nightly_review as nr
from agent.broker import PaperAccount
from agent.policy import PolicyParams, evaluate as policy_eval, position_units
from agent.reflex import make_laya, BrainEscalation
from agent.risk import RiskManager, RiskLimits
from agent.state_engine import Portfolio, build_snapshot, CausalityError

ROOT = Path(__file__).resolve().parent.parent
HORIZON_S = 900


class AgentEngine:
    def __init__(self, settings, emit, symbols=None, interval_s: float | None = None):
        self.s, self.emit = settings, emit
        self.symbols = symbols or os.environ.get("AGENT_SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT").split(",")
        self.interval = interval_s or float(os.environ.get("AGENT_INTERVAL_S", "20"))
        self.acct = PaperAccount(settings.bankroll)
        self.risk = RiskManager(RiskLimits())
        self.pp = PolicyParams()
        self.laya = make_laya(settings)
        self.brain = BrainEscalation()
        self.pool = ThreadPoolExecutor(max_workers=len(self.symbols), thread_name_prefix="mkt")
        self.peak = self.day_start = settings.bankroll
        self.day = time.strftime("%Y-%m-%d", time.gmtime())
        self.pending: deque[dict] = deque(maxlen=5000)     # decisiones esperando resultado
        self.equity_hist: deque[tuple[float, float]] = deque(maxlen=2000)
        self.escalations = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_review_day = None
        self.last_rows: list[dict] = []

    # ------------------------------------------------------------ control
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="agent", daemon=True)
        self._thread.start()
        self.emit("agent_status", running=True, symbols=self.symbols, backend=self.laya.backend.name,
                  brain=self.brain.enabled, interval=self.interval)

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.emit("agent_status", running=False)

    def shutdown(self):
        self.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if hasattr(self.laya.backend, "unload"):
            self.laya.backend.unload()
        self.pending.clear()
        gc.collect()

    # ------------------------------------------------------------ bucle
    def _loop(self):
        n = 0
        while not self._stop.is_set():
            t0 = time.perf_counter()
            try:
                self.tick()
                n += 1
                if n % 50 == 0:
                    gc.collect()
                self._maybe_nightly()
            except Exception as e:
                self.emit("log", level="error", msg=f"agente: {e}", trace=traceback.format_exc(limit=4))
            self._stop.wait(max(1.0, self.interval - (time.perf_counter() - t0)))

    def _fetch(self, sym):
        return sym, md.klines(sym, 120), md.book(sym, 20), md.funding(sym)

    def tick(self):
        t0 = time.perf_counter()
        data = list(self.pool.map(self._fetch, self.symbols))
        as_of = time.time()
        mids = {s: (b.bids[0][0] + b.asks[0][0]) / 2 for s, _, b, _ in data}
        books = {s: b for s, _, b, _ in data}
        self._roll_day(mids)
        self._manage_exits(mids, books, as_of)
        self._resolve_outcomes(mids, as_of)

        eq = self.acct.equity(mids)
        self.peak = max(self.peak, eq)
        pf = Portfolio(self.day_start, self.peak, eq)
        snaps = []
        for s, cs, b, f in data:
            pf.position, pf.avg_price = self.acct.pos.get(s, 0.0), self.acct.avg.get(s, 0.0)
            try:
                snaps.append(build_snapshot(s, cs, b, as_of, Portfolio(**asdict(pf)), f))
            except CausalityError as e:
                self.emit("log", level="warn", msg=f"{s}: {e}")
        if not snaps:
            return
        port = self.risk.check_portfolio(eq, self.peak, self.day_start)
        decisions = self.laya.evaluate(snaps)
        degraded = "fallback" in self.laya.last_backend
        rows = []
        for snap in snaps:
            d = decisions[snap.symbol]
            intent = policy_eval(d, self.pp, degraded)
            if intent.escalate and self.brain.enabled:
                self.escalations += 1
                try:
                    d2 = self.brain.reread(snap, d)
                    if d2:
                        d, intent = d2, policy_eval(d2, self.pp, degraded)
                        intent.reason = "[CEREBRO] " + intent.reason
                except Exception as e:
                    self.emit("log", level="warn", msg=f"escalado falló: {e}")
            fill, risk_reason = None, ""
            if intent.fire and port.ok:
                sigma = math.sqrt(max(snap.rv_15m, 1e-10))
                units, stop_dist = position_units(intent.frac_equity, eq, snap.mid, sigma, self.pp)
                qty = units if intent.side == "long" else -units
                chk = self.risk.pre_trade(
                    equity=eq, peak=self.peak, day_start=self.day_start,
                    current_notional=self.acct.notional(snap.symbol, snap.mid),
                    order_notional=qty * snap.mid, gross_notional=self.acct.gross(mids),
                    spread_bps=snap.spread_bps, data_age_s=max(snap.ages_s.values()))
                risk_reason = chk.reason
                if chk.ok and self.s.mode == "PAPER":
                    fill = self.acct.fill(snap.symbol, qty, books[snap.symbol], as_of)
                    if fill:
                        sgn = 1 if qty > 0 else -1
                        self.acct.stops[snap.symbol] = (fill.price - sgn * stop_dist,
                                                        fill.price + sgn * stop_dist * self.pp.reward_risk)
                        self.emit("agent_fill", fill=asdict(fill))
            elif intent.fire:
                risk_reason = port.reason
            row = {"symbol": snap.symbol, "as_of": as_of, "mid": snap.mid, **d.to_dict(),
                   "fired": bool(fill), "intent": intent.reason, "risk": risk_reason,
                   "kelly": intent.kelly, "frac": intent.frac_equity}
            rows.append(row)
            self.pending.append(row)
        self.last_rows = rows
        self.equity_hist.append((as_of, eq))
        self.emit("agent_tick", t=as_of, snapshots=[asdict(s) for s in snaps], decisions=rows,
                  portfolio=self._portfolio(mids, eq),
                  risk={"killed": self.risk.killed, "kill_reason": self.risk.kill_reason,
                        "portfolio_ok": port.ok, "portfolio_reason": port.reason,
                        "drawdown": 1 - eq / self.peak, "daily": eq / self.day_start - 1,
                        "limits": asdict(self.risk.limits)},
                  laya={"backend": self.laya.last_backend, "latency_ms": self.laya.last_latency_ms,
                        "errors": self.laya.errors, "escalations": self.escalations,
                        "brain_enabled": self.brain.enabled},
                  books={s: {"bids": b.bids[:12], "asks": b.asks[:12]} for s, b in books.items()},
                  candles={s: [[c.open_time, c.open, c.high, c.low, c.close] for c in cs[-90:]] for s, cs, _, _ in data},
                  cycle_ms=(time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------------ helpers
    def _portfolio(self, mids, eq):
        return {"equity": eq, "cash": self.acct.cash, "realized": self.acct.realized, "peak": self.peak,
                "positions": [{"symbol": s, "qty": q, "avg": self.acct.avg.get(s), "mid": mids.get(s),
                               "upnl": q * (mids.get(s, 0) - self.acct.avg.get(s, 0)),
                               "stop": self.acct.stops.get(s, (None, None))[0],
                               "target": self.acct.stops.get(s, (None, None))[1]}
                              for s, q in self.acct.pos.items()],
                "equity_curve": [e for _, e in list(self.equity_hist)[-300:]]}

    def _manage_exits(self, mids, books, ts):
        """Stops/objetivos en código. Con kill switch: cerrar todo."""
        for sym, qty in list(self.acct.pos.items()):
            stop, target = self.acct.stops.get(sym, (None, None))
            mid = mids[sym]
            hit = self.risk.killed or (stop is not None and ((qty > 0 and (mid <= stop or mid >= target)) or
                                                             (qty < 0 and (mid >= stop or mid <= target))))
            if hit:
                f = self.acct.fill(sym, -qty, books[sym], ts)
                if f:
                    self.emit("agent_close", fill=asdict(f), reason="kill" if self.risk.killed else "stop/target")

    def _resolve_outcomes(self, mids, now):
        done = []
        while self.pending and now - self.pending[0]["as_of"] >= HORIZON_S:
            r = self.pending.popleft()
            r["outcome_up"] = mids.get(r["symbol"], r["mid"]) >= r["mid"]
            done.append(r)
        if done:
            from runtime.logrotate import journal_path
            f = journal_path(time.strftime('%Y-%m-%d', time.gmtime(now)))
            with f.open("a") as fh:
                for r in done:
                    fh.write(json.dumps(r, default=float) + "\n")

    def _roll_day(self, mids):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if today != self.day:
            self.day, self.day_start = today, self.acct.equity(mids)
            from runtime.logrotate import cleanup
            r = cleanup()
            if r["removed"]:
                self.emit("log", msg=f"rotación de logs: {len(r['removed'])} archivos borrados · {r['total_mb']} MB")

    def _maybe_nightly(self):
        t = time.gmtime()
        if t.tm_hour == 0 and t.tm_min >= 5 and self._last_review_day != self.day:
            self._last_review_day = self.day
            self.run_review()

    def run_review(self, llm=None):
        res = nr.review(nr.load_journal())
        path = nr.write_proposal(res, llm)
        self.emit("agent_review", review=res, proposal=str(path.name))
        return res
