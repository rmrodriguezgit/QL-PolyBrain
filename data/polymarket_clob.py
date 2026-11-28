"""Descubrimiento de mercados BTC Up/Down de 15 min y lectura del libro CLOB (solo lectura).

Los mercados recurrentes usan slugs del tipo `btc-updown-15m-<inicio_unix>`.
K = precio de apertura de la ventana (Polymarket resuelve con Chainlink; aquí
se aproxima con el spot de Binance en el inicio, documenta la diferencia).
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from data.spot_feed import _get_json

GAMMA = "https://gamma-api.polymarket.com/markets?slug={slug}"
CLOB_BOOK = "https://clob.polymarket.com/book?token_id={tid}"


@dataclass
class UpDownMarket:
    market_id: str
    start: float
    end: float
    strike: float | None
    token_up: str | None = None
    token_down: str | None = None

    def tau(self, now: float) -> float:
        return max(0.0, self.end - now)


def window_bounds(now: float, period: int = 900) -> tuple[float, float]:
    start = now - (now % period)
    return start, start + period


def discover_market(now: float, period: int = 900, asset: str = "btc") -> UpDownMarket | None:
    start, end = window_bounds(now, period)
    slug = f"{asset}-updown-{period // 60}m-{int(start)}"
    try:
        data = _get_json(GAMMA.format(slug=slug))
    except Exception:
        return None
    if not data:
        return None
    m = data[0]
    outcomes = json.loads(m.get("outcomes", "[]"))
    tokens = json.loads(m.get("clobTokenIds", "[]"))
    tok = {o.lower(): t for o, t in zip(outcomes, tokens)}
    return UpDownMarket(slug, start, end, None, tok.get("up"), tok.get("down"))


def fetch_asks(token_id: str) -> list[tuple[float, float]]:
    book = _get_json(CLOB_BOOK.format(tid=token_id))
    return sorted((float(a["price"]), float(a["size"])) for a in book.get("asks", []))
