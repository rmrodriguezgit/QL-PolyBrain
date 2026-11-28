"""Capa de riesgo determinista. El modelo NUNCA puede anularla.

Se revisa ANTES de cada orden. Cualquier fallo => la orden se rechaza.
El kill switch se arma con el archivo `KILL` en la raíz, la variable
POLYBRAIN_KILL=1 o desde la UI; una vez disparado, solo se rearma a mano.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KILL_FILE = ROOT / "KILL"


@dataclass(frozen=True)
class RiskLimits:
    max_drawdown: float = 0.15          # 15 % desde pico
    max_daily_loss: float = 0.05        # 5 % del equity de inicio de día
    max_position_frac: float = 0.25     # |nocional| por símbolo / equity
    max_gross_frac: float = 0.60        # suma |nocional| / equity
    max_spread_bps: float = 15.0
    max_data_age_s: float = 90.0


@dataclass
class RiskCheck:
    ok: bool
    reason: str


class RiskManager:
    def __init__(self, limits: RiskLimits = RiskLimits()):
        self.limits = limits
        self._killed = False
        self._why = ""
        self._lock = threading.Lock()

    # ----------------------------------------------------- kill switch
    def kill(self, why: str = "manual"):
        with self._lock:
            self._killed, self._why = True, why

    def rearm(self):
        with self._lock:
            if KILL_FILE.exists():
                raise RuntimeError("borra el archivo KILL antes de rearmar")
            self._killed, self._why = False, ""

    @property
    def killed(self) -> bool:
        if KILL_FILE.exists() or os.environ.get("POLYBRAIN_KILL") == "1":
            self.kill("archivo KILL / POLYBRAIN_KILL")
        return self._killed

    @property
    def kill_reason(self) -> str:
        return self._why

    # ----------------------------------------------------- checks
    def check_portfolio(self, equity: float, peak: float, day_start: float) -> RiskCheck:
        L = self.limits
        dd = 1 - equity / peak if peak > 0 else 0.0
        if dd >= L.max_drawdown:
            self.kill(f"drawdown {dd:.1%} ≥ {L.max_drawdown:.0%}")
            return RiskCheck(False, self._why)
        daily = (equity - day_start) / day_start if day_start > 0 else 0.0
        if daily <= -L.max_daily_loss:
            return RiskCheck(False, f"pérdida diaria {daily:.1%} ≤ −{L.max_daily_loss:.0%}")
        return RiskCheck(True, "ok")

    def pre_trade(self, *, equity: float, peak: float, day_start: float,
                  current_notional: float, order_notional: float, gross_notional: float,
                  spread_bps: float, data_age_s: float, reduces_risk: bool = False) -> RiskCheck:
        """`order_notional` con signo (+ compra, − venta). Reducir/cerrar posición se permite
        siempre, incluso con el kill switch disparado (cerrar es lo más seguro)."""
        L = self.limits
        if self.killed and not reduces_risk:
            return RiskCheck(False, f"KILL SWITCH: {self._why}")
        if reduces_risk:
            return RiskCheck(True, "reducción de riesgo")
        pc = self.check_portfolio(equity, peak, day_start)
        if not pc.ok:
            return pc
        if data_age_s > L.max_data_age_s:
            return RiskCheck(False, f"datos viejos ({data_age_s:.0f}s)")
        if spread_bps > L.max_spread_bps:
            return RiskCheck(False, f"spread {spread_bps:.1f}bps > {L.max_spread_bps}")
        new_pos = abs(current_notional + order_notional)
        if new_pos > L.max_position_frac * equity:
            return RiskCheck(False, f"posición {new_pos:.0f} > {L.max_position_frac:.0%} equity")
        if gross_notional + abs(order_notional) > L.max_gross_frac * equity:
            return RiskCheck(False, "exposición bruta máxima")
        return RiskCheck(True, "ok")
