"""Feed spot de BTC (Binance público, solo lectura) con buffer acotado en memoria."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections import deque

import numpy as np

from models.har_model import rv_features

BINANCE = "https://api.binance.com/api/v3/klines?symbol={sym}&interval=1s&limit={n}"


def _get_json(url: str, timeout: float = 5.0):
    req = urllib.request.Request(url, headers={"User-Agent": "ql-polybrain/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class PriceBuffer:
    """Ring buffer thread-safe de (ts, precio) a 1 s. Memoria constante."""

    def __init__(self, maxlen: int = 3600):
        self._ts: deque[float] = deque(maxlen=maxlen)
        self._px: deque[float] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def push(self, ts: float, px: float):
        with self._lock:
            if self._ts and ts <= self._ts[-1]:
                return
            self._ts.append(ts)
            self._px.append(px)

    def last(self) -> tuple[float, float] | None:
        with self._lock:
            return (self._ts[-1], self._px[-1]) if self._ts else None

    def prices(self) -> np.ndarray:
        with self._lock:
            return np.fromiter(self._px, dtype=np.float64, count=len(self._px))

    def price_at(self, ts: float) -> float | None:
        with self._lock:
            for t, p in zip(reversed(self._ts), reversed(self._px)):
                if t <= ts:
                    return p
        return None

    def rv(self) -> tuple[float, float, float]:
        return rv_features(self.prices()[-901:])

    def __len__(self):
        return len(self._ts)


class BinanceSpotFeed:
    def __init__(self, buffer: PriceBuffer, symbol: str = "BTCUSDT"):
        self.buf, self.symbol = buffer, symbol

    def now(self) -> float:
        return time.time()

    def backfill(self, n: int = 1000):
        for k in _get_json(BINANCE.format(sym=self.symbol, n=n)):
            self.buf.push(k[0] / 1000.0, float(k[4]))

    def poll(self):
        for k in _get_json(BINANCE.format(sym=self.symbol, n=5)):
            self.buf.push(k[0] / 1000.0, float(k[4]))
