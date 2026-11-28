"""Motor de estado determinista: libro + velas -> instantánea compacta (< 400 tokens).

Reglas de causalidad estrictas:
  * Solo se usan velas CERRADAS con close_time <= as_of.
  * El libro solo se acepta si su marca de recepción <= as_of.
  * Cada instantánea guarda `as_of` y la edad de cada fuente; si alguna fuente
    es del futuro, se lanza CausalityError (nunca se "corrige" en silencio).
Todo número se calcula aquí, en código, nunca en el modelo.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, asdict

import numpy as np

MAX_SNAPSHOT_CHARS = 1400   # ~350 tokens (≈4 chars/token): margen bajo 400


class CausalityError(ValueError):
    pass


@dataclass(frozen=True)
class Candle:
    open_time: float
    close_time: float
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Book:
    received_at: float
    bids: tuple[tuple[float, float], ...]   # desc
    asks: tuple[tuple[float, float], ...]   # asc


@dataclass
class Portfolio:
    equity_start_day: float
    equity_peak: float
    equity: float
    position: float = 0.0        # unidades (+ long, − short)
    avg_price: float = 0.0
    realized_today: float = 0.0


@dataclass
class Snapshot:
    symbol: str
    as_of: float
    mid: float
    spread_bps: float
    imbalance: float             # (bid_vol − ask_vol)/(bid_vol + ask_vol) top-N
    rv_15m: float                # varianza realizada 1m, ventana 15
    rv_60m: float
    ret_15m: float
    ret_60m: float
    trend_z: float               # (close − SMA60)/σ60
    vol_z: float                 # volumen 15m vs media 60m
    funding: float | None
    inventory: float             # posición en unidades de nocional/equity
    drawdown: float              # desde pico
    daily_pnl_pct: float
    ages_s: dict = field(default_factory=dict)

    def to_prompt(self) -> str:
        d = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in asdict(self).items()}
        s = json.dumps(d, separators=(",", ":"))
        if len(s) > MAX_SNAPSHOT_CHARS:
            raise ValueError(f"snapshot demasiado grande: {len(s)} chars")
        return s


def _causal_candles(candles: list[Candle], as_of: float) -> list[Candle]:
    closed = [c for c in candles if c.close_time <= as_of]
    if not closed:
        raise CausalityError("sin velas cerradas antes de as_of")
    return closed


def build_snapshot(symbol: str, candles: list[Candle], book: Book, as_of: float,
                   pf: Portfolio, funding: tuple[float, float] | None = None,
                   depth_levels: int = 10) -> Snapshot:
    if book.received_at > as_of:
        raise CausalityError("libro recibido después de as_of")
    if funding and funding[1] > as_of:
        raise CausalityError("funding con marca futura")
    cs = _causal_candles(candles, as_of)
    closes = np.array([c.close for c in cs], dtype=float)
    vols = np.array([c.volume for c in cs], dtype=float)
    r = np.diff(np.log(closes)) if closes.size > 1 else np.zeros(1)

    bb, ba = book.bids[0][0], book.asks[0][0]
    mid = (bb + ba) / 2
    bv = sum(q for _, q in book.bids[:depth_levels])
    av = sum(q for _, q in book.asks[:depth_levels])
    tail60 = closes[-60:]
    sd60 = float(np.std(np.diff(np.log(tail60)))) * math.sqrt(len(tail60)) if tail60.size > 2 else 0.0
    sma = float(tail60.mean())
    trend_z = (math.log(closes[-1] / sma) / sd60) if sd60 > 0 else 0.0
    v15, v60 = vols[-15:].sum(), vols[-60:].mean() * 15 if vols.size else 0.0

    notional = pf.position * mid
    eq = pf.equity + pf.position * (mid - pf.avg_price) if pf.position else pf.equity
    return Snapshot(
        symbol=symbol, as_of=as_of, mid=mid,
        spread_bps=(ba - bb) / mid * 1e4,
        imbalance=(bv - av) / (bv + av) if bv + av > 0 else 0.0,
        rv_15m=float(np.dot(r[-15:], r[-15:])), rv_60m=float(np.dot(r[-60:], r[-60:])),
        ret_15m=float(math.log(closes[-1] / closes[-16])) if closes.size > 15 else 0.0,
        ret_60m=float(math.log(closes[-1] / closes[-61])) if closes.size > 60 else 0.0,
        trend_z=trend_z, vol_z=float(v15 / v60) if v60 > 0 else 1.0,
        funding=funding[0] if funding else None,
        inventory=notional / eq if eq else 0.0,
        drawdown=max(0.0, 1 - eq / pf.equity_peak) if pf.equity_peak else 0.0,
        daily_pnl_pct=(eq - pf.equity_start_day) / pf.equity_start_day if pf.equity_start_day else 0.0,
        ages_s={"candle": round(as_of - cs[-1].close_time, 1), "book": round(as_of - book.received_at, 1)},
    )
