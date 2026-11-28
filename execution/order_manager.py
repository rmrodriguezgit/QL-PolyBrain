"""Dimensionamiento (Kelly fraccional acotado) y brokers paper/live."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from config.settings import LIVE_CONFIRM_PHRASE


def kelly_fraction_binary(p: float, cost: float) -> float:
    """Kelly para un binario que cuesta `cost` y paga 1: f* = (p − c)/(1 − c)."""
    if cost <= 0 or cost >= 1 or p <= cost:
        return 0.0
    return (p - cost) / (1.0 - cost)


def stake_usd(p: float, cost: float, bankroll: float, frac: float,
              max_stake: float, min_stake: float) -> float:
    st = min(kelly_fraction_binary(p, cost) * frac * bankroll, max_stake)
    return st if st >= min_stake else 0.0


@dataclass
class Fill:
    order_id: str
    market_id: str
    side: str
    shares: float
    price: float     # coste total por acción (incl. fee/slippage)
    ts: float


class PaperBroker:
    """Simula llenado inmediato al coste efectivo calculado sobre el libro."""

    def submit(self, market_id: str, side: str, shares: float, cost: float) -> Fill:
        return Fill(uuid.uuid4().hex[:12], market_id, side, shares, cost, time.time())


class DryRunBroker(PaperBroker):
    """Registra la intención pero no crea posiciones."""

    def submit(self, *a, **k):
        return None


class LiveBroker:
    """Puente a py-clob-client. Deshabilitado salvo confirmación explícita."""

    def __init__(self, settings):
        if settings.mode != "LIVE" or settings.live_confirm != LIVE_CONFIRM_PHRASE:
            raise PermissionError("LiveBroker requiere mode=LIVE y confirmación explícita")
        try:
            import py_clob_client  # noqa: F401
        except ImportError as e:
            raise RuntimeError("instala py-clob-client para operar en vivo") from e
        raise NotImplementedError(
            "La ejecución real se deja intencionadamente sin implementar: "
            "revísala y pruébala tú en PAPER antes de conectarla.")


def make_broker(settings):
    return {"DRY_RUN": DryRunBroker, "PAPER": PaperBroker}.get(settings.mode, None)() \
        if settings.mode != "LIVE" else LiveBroker(settings)
