"""Broker de papel: llena contra el libro real (VWAP) con comisiones. Sin órdenes reales."""
from __future__ import annotations

import threading
from dataclasses import dataclass

from agent.state_engine import Book


@dataclass
class PaperFill:
    symbol: str
    qty: float          # + compra, − venta
    price: float
    fee: float
    ts: float


def walk_book(book: Book, qty: float) -> tuple[float, float]:
    """VWAP para `qty` (signo = lado). Devuelve (vwap, cantidad llenada con signo)."""
    levels = book.asks if qty > 0 else book.bids
    rem, notional, filled = abs(qty), 0.0, 0.0
    for p, q in levels:
        take = min(q, rem)
        notional += take * p
        filled += take
        rem -= take
        if rem <= 0:
            break
    sign = 1 if qty > 0 else -1
    return (notional / filled if filled else 0.0), sign * filled


class PaperAccount:
    def __init__(self, equity: float, fee_bps: float = 10.0):
        self.cash = equity
        self.fee_bps = fee_bps
        self.pos: dict[str, float] = {}
        self.avg: dict[str, float] = {}
        self.stops: dict[str, tuple[float, float]] = {}   # symbol -> (stop, target)
        self.realized = 0.0
        self._lock = threading.Lock()

    def fill(self, symbol: str, qty: float, book: Book, ts: float) -> PaperFill | None:
        vwap, filled = walk_book(book, qty)
        if filled == 0:
            return None
        fee = abs(filled) * vwap * self.fee_bps / 1e4
        with self._lock:
            old = self.pos.get(symbol, 0.0)
            new = old + filled
            if old == 0 or (old > 0) == (filled > 0):           # abre/aumenta
                self.avg[symbol] = (self.avg.get(symbol, 0) * abs(old) + vwap * abs(filled)) / abs(new)
            else:                                              # reduce/cierra
                closed = min(abs(old), abs(filled))
                pnl = closed * (vwap - self.avg[symbol]) * (1 if old > 0 else -1)
                self.realized += pnl
                if abs(filled) > abs(old):
                    self.avg[symbol] = vwap
            self.cash -= filled * vwap + fee
            self.realized -= fee
            if abs(new) < 1e-12:
                self.pos.pop(symbol, None); self.avg.pop(symbol, None); self.stops.pop(symbol, None)
            else:
                self.pos[symbol] = new
        return PaperFill(symbol, filled, vwap, fee, ts)

    def equity(self, mids: dict[str, float]) -> float:
        with self._lock:
            return self.cash + sum(q * mids.get(s, self.avg.get(s, 0)) for s, q in self.pos.items())

    def notional(self, symbol: str, mid: float) -> float:
        return self.pos.get(symbol, 0.0) * mid

    def gross(self, mids: dict[str, float]) -> float:
        return sum(abs(q) * mids.get(s, 0) for s, q in self.pos.items())
