"""Filtro de entrada: edge mínimo, liquidez y ventana temporal τ."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from models.student_t_model import Pricing, evaluate_edges, SideEdge


@dataclass
class Decision:
    action: str                 # BUY_UP | BUY_DOWN | SKIP
    reason: str
    side: SideEdge | None = None
    up: SideEdge | None = None
    down: SideEdge | None = None
    extras: dict = field(default_factory=dict)


class EdgeFilter:
    def __init__(self, settings):
        self.s = settings

    def decide(self, tau_s: float, pricing: Pricing, asks_up, asks_down,
               shares: float, already_positioned: bool = False) -> Decision:
        s = self.s
        up, down = evaluate_edges(pricing, asks_up, asks_down, shares,
                                  s.taker_fee_rate, s.slippage_buffer)
        d = Decision("SKIP", "", None, up, down)
        if already_positioned:
            d.reason = "posición abierta (hold hasta resolución)"
        elif not (s.min_tau_s <= tau_s <= s.max_tau_s):
            d.reason = f"τ={tau_s:.0f}s fuera de [{s.min_tau_s:.0f},{s.max_tau_s:.0f}]"
        else:
            best = max((up, down), key=lambda e: e.edge)
            if math.isnan(best.cost) or best.fill_ratio < s.min_fill_ratio:
                d.reason = f"liquidez insuficiente ({best.fill_ratio:.0%})"
            elif best.edge <= s.min_edge:
                d.reason = f"edge {best.edge:+.4f} ≤ {s.min_edge}"
            else:
                d.action, d.side, d.reason = f"BUY_{best.side}", best, "edge OK"
        return d
