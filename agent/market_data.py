"""Datos públicos de Binance (solo lectura): velas 1m, libro y funding de perpetuos."""
from __future__ import annotations

import time

from agent.state_engine import Candle, Book
from data.spot_feed import _get_json

SPOT = "https://api.binance.com/api/v3"
FUT = "https://fapi.binance.com/fapi/v1"


def klines(symbol: str, limit: int = 120) -> list[Candle]:
    raw = _get_json(f"{SPOT}/klines?symbol={symbol}&interval=1m&limit={limit}")
    return [Candle(k[0] / 1000, (k[6] + 1) / 1000, float(k[1]), float(k[2]), float(k[3]),
                   float(k[4]), float(k[5])) for k in raw]


def book(symbol: str, limit: int = 20) -> Book:
    raw = _get_json(f"{SPOT}/depth?symbol={symbol}&limit={limit}")
    t = time.time()
    return Book(t, tuple((float(p), float(q)) for p, q in raw["bids"]),
                tuple((float(p), float(q)) for p, q in raw["asks"]))


def funding(symbol: str) -> tuple[float, float] | None:
    try:
        raw = _get_json(f"{FUT}/premiumIndex?symbol={symbol}")
        return float(raw["lastFundingRate"]), raw["time"] / 1000
    except Exception:
        return None


def open_interest(symbol: str) -> tuple[float, float] | None:
    try:
        raw = _get_json(f"{FUT}/openInterest?symbol={symbol}")
        return float(raw["openInterest"]), raw["time"] / 1000
    except Exception:
        return None
