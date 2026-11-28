"""Capa de investigación de régimen (CEREBRO, lenta).

Solo recoge métricas de fuentes primarias públicas, con URL y marca de tiempo
de obtención, y clasifica el régimen con reglas explícitas. No inventa
métricas: si una fuente falla, el campo queda en None y se marca "sin dato".
No produce recomendaciones de inversión ni selecciona activos por ti.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

from agent import market_data as md
from data.spot_feed import _get_json

ROOT = Path(__file__).resolve().parent.parent
SOURCES = {
    "coingecko_global": "https://api.coingecko.com/api/v3/global",
    "defillama_stables": "https://stablecoins.llama.fi/stablecoincharts/all",
    "binance_klines_1d": md.SPOT + "/klines?symbol={sym}&interval=1d&limit=60",
    "binance_premium": md.FUT + "/premiumIndex?symbol={sym}",
    "binance_oi": md.FUT + "/openInterest?symbol={sym}",
}


@dataclass
class Metric:
    value: float | None
    source: str
    fetched_at: str
    note: str = ""


@dataclass
class RegimeReport:
    generated_at: str
    metrics: dict[str, Metric] = field(default_factory=dict)
    regime: str = "unknown"
    reasons: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe(name: str, url: str, fn) -> Metric:
    try:
        return Metric(fn(_get_json(url, timeout=10)), url, _now_iso())
    except Exception as e:
        return Metric(None, url, _now_iso(), f"sin dato: {type(e).__name__}")


def _trend(closes: list[float]) -> float:
    """Pendiente log de 30 días / vol diaria (z de tendencia)."""
    c = closes[-31:]
    rets = [math.log(b / a) for a, b in zip(c, c[1:])]
    sd = (sum(r * r for r in rets) / len(rets)) ** 0.5
    return math.log(c[-1] / c[0]) / (sd * math.sqrt(len(rets))) if sd else 0.0


def build_report() -> RegimeReport:
    """Las 9 consultas a fuentes primarias corren en paralelo (E/S de red → hilos)."""
    from concurrent.futures import ThreadPoolExecutor
    rep = RegimeReport(_now_iso())
    m = rep.metrics

    def stables(d):
        last, prev = d[-1], d[-31]
        a = last["totalCirculatingUSD"]["peggedUSD"]
        b = prev["totalCirculatingUSD"]["peggedUSD"]
        return (a / b - 1) * 100
    jobs = {
        "btc_dominance_pct": (SOURCES["coingecko_global"], lambda d: d["data"]["market_cap_percentage"]["btc"]),
        "total_mcap_change_24h_pct": (SOURCES["coingecko_global"],
                                      lambda d: d["data"]["market_cap_change_percentage_24h_usd"]),
        "stablecoin_supply_30d_pct": (SOURCES["defillama_stables"], stables),
    }
    for sym in ("BTCUSDT", "ETHUSDT"):
        k = sym[:3].lower()
        jobs[f"{k}_trend_z_30d"] = (SOURCES["binance_klines_1d"].format(sym=sym),
                                    lambda d: _trend([float(x[4]) for x in d]))
        jobs[f"{k}_funding"] = (SOURCES["binance_premium"].format(sym=sym), lambda d: float(d["lastFundingRate"]))
        jobs[f"{k}_open_interest"] = (SOURCES["binance_oi"].format(sym=sym), lambda d: float(d["openInterest"]))
    with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="research") as ex:
        futs = {k: ex.submit(_safe, k, url, fn) for k, (url, fn) in jobs.items()}
        for k in jobs:
            m[k] = futs[k].result()
    rep.regime, rep.reasons = classify(m)
    return rep


def classify(m: dict[str, Metric]) -> tuple[str, list[str]]:
    v = lambda k: m[k].value if k in m and m[k].value is not None else None  # noqa: E731
    reasons = []
    btc, eth, fund, mc = v("btc_trend_z_30d"), v("eth_trend_z_30d"), v("btc_funding"), v("total_mcap_change_24h_pct")
    if mc is not None and mc < -8:
        reasons.append(f"capitalización total {mc:.1f}% en 24h")
        return "crisis", reasons
    if fund is not None and abs(fund) > 0.0005:
        reasons.append(f"funding BTC extremo {fund:.4%}")
        return "high_vol", reasons
    if btc is not None and eth is not None:
        if abs(btc) > 1.0 and abs(eth) > 0.8 and btc * eth > 0:
            reasons.append(f"tendencia alineada BTC z={btc:.2f}, ETH z={eth:.2f}")
            return "trending", reasons
        reasons.append(f"sin tendencia clara BTC z={btc:.2f}, ETH z={eth:.2f}")
        return "mean-reverting", reasons
    return "unknown", ["datos insuficientes"]


def save_report(rep: RegimeReport) -> Path:
    out = ROOT / "journal" / f"regime_{rep.generated_at[:10]}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False))
    return out
