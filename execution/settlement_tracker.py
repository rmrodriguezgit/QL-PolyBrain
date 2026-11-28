"""Seguimiento hasta resolución, PnL y métricas operativas."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, asdict

import numpy as np


@dataclass
class Position:
    market_id: str
    side: str
    shares: float
    cost: float
    strike: float
    expiry: float
    opened_at: float
    pnl: float | None = None
    outcome: str | None = None


class SettlementTracker:
    def __init__(self, max_history: int = 5000):
        self._lock = threading.Lock()
        self.open: dict[str, Position] = {}
        self.closed: deque[Position] = deque(maxlen=max_history)
        self.cycles = 0
        self.executed = 0
        self.latencies_ms: deque[float] = deque(maxlen=2000)
        self.started = time.time()
        self._cum = 0.0
        self._peak = 0.0
        self.max_dd = 0.0

    def record_cycle(self, latency_ms: float, executed: bool):
        with self._lock:
            self.cycles += 1
            self.executed += int(executed)
            self.latencies_ms.append(latency_ms)

    def add(self, pos: Position):
        with self._lock:
            self.open[pos.market_id] = pos

    def has_position(self, market_id: str) -> bool:
        return market_id in self.open

    def settle(self, market_id: str, final_price: float) -> Position | None:
        with self._lock:
            pos = self.open.pop(market_id, None)
            if pos is None:
                return None
            outcome = "UP" if final_price >= pos.strike else "DOWN"
            payout = pos.shares if outcome == pos.side else 0.0
            pos.outcome, pos.pnl = outcome, payout - pos.shares * pos.cost
            self.closed.append(pos)
            self._cum += pos.pnl
            self._peak = max(self._peak, self._cum)
            self.max_dd = max(self.max_dd, self._peak - self._cum)
            return pos

    def metrics(self) -> dict:
        with self._lock:
            pnls = np.array([p.pnl for p in self.closed], dtype=float)
            hours = max((time.time() - self.started) / 3600, 1e-9)
            lat = np.array(self.latencies_ms) if self.latencies_ms else np.zeros(1)
            return {
                "trades": int(pnls.size),
                "open": len(self.open),
                "win_rate": float((pnls > 0).mean()) if pnls.size else 0.0,
                "avg_pnl": float(pnls.mean()) if pnls.size else 0.0,
                "cum_pnl": float(self._cum),
                "max_drawdown": float(self.max_dd),
                "cycles": self.cycles,
                "cycles_per_hour": self.cycles / hours,
                "executed_per_hour": self.executed / hours,
                "latency_ms_p50": float(np.percentile(lat, 50)),
                "latency_ms_p99": float(np.percentile(lat, 99)),
            }

    def recent(self, n: int = 50) -> list[dict]:
        with self._lock:
            return [asdict(p) for p in list(self.closed)[-n:]]
