"""Configuración central de QL-PolyBrain.

Se carga desde variables de entorno (y un `.env` opcional en la raíz).
El modo por defecto es PAPER; LIVE exige una confirmación explícita.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE_CONFIRM_PHRASE = "I_UNDERSTAND_THE_RISK"


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Parser mínimo de .env (sin dependencias). No sobreescribe el entorno."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _env(name: str, default, cast=str):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    if cast is bool:
        return raw.lower() in ("1", "true", "yes", "on")
    return cast(raw)


@dataclass
class HARParams:
    # ln(rate_τ) = β0 + β1 ln(rate_1) + β5 ln(rate_5) + β15 ln(rate_15)
    # rate_k = RV_k / (k·60 s)  -> varianza por segundo. v_τ = rate_τ · τ
    beta0: float = -1.866      # ≈ (1-Σβ)·ln(7.9e-9): BTC ~50% vol anual
    beta1: float = 0.2
    beta5: float = 0.3
    beta15: float = 0.4
    var_floor: float = 1e-14   # piso por segundo para evitar log(0)


@dataclass
class Settings:
    mode: str = "PAPER"                 # DRY_RUN | PAPER | LIVE
    data_source: str = "simulated"      # simulated | live
    sim_speed: float = 20.0             # ticks simulados (1 s) por segundo real
    market_period_s: int = 900          # mercados Up/Down de 15 min

    nu: float = 4.0
    mu_per_s: float = 0.0               # deriva esperada por segundo (≈0 en 15 min)
    min_edge: float = 0.03
    min_tau_s: float = 60
    max_tau_s: float = 840
    eval_interval_s: float = 5.0
    min_fill_ratio: float = 1.0         # exigir que el libro llene todo el tamaño

    taker_fee_rate: float = 0.0         # fee/acción = rate · p · (1-p)
    slippage_buffer: float = 0.005      # colchón extra por acción

    bankroll: float = 1000.0
    kelly_fraction: float = 0.25
    max_stake: float = 50.0
    min_stake: float = 1.0
    max_daily_loss: float = 200.0       # salvaguarda: detener entradas

    max_workers: int = 0                # 0 => cpu_count - 1
    price_buffer_s: int = 3600          # memoria acotada del feed

    llm_enabled: bool = True
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:8b"
    llm_keep_alive: str = "0"

    live_confirm: str = ""
    har: HARParams = field(default_factory=HARParams)

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        s = cls(
            mode=_env("POLYBRAIN_MODE", "PAPER").upper(),
            data_source=_env("POLYBRAIN_DATA_SOURCE", "simulated").lower(),
            sim_speed=_env("SIM_SPEED", 20.0, float),
            nu=_env("STUDENT_T_NU", 4.0, float),
            min_edge=_env("MIN_EDGE", 0.03, float),
            min_tau_s=_env("MIN_TAU_S", 60, float),
            max_tau_s=_env("MAX_TAU_S", 840, float),
            eval_interval_s=_env("EVAL_INTERVAL_S", 5.0, float),
            taker_fee_rate=_env("TAKER_FEE_RATE", 0.0, float),
            slippage_buffer=_env("SLIPPAGE_BUFFER", 0.005, float),
            bankroll=_env("BANKROLL", 1000.0, float),
            kelly_fraction=_env("KELLY_FRACTION", 0.25, float),
            max_stake=_env("MAX_STAKE", 50.0, float),
            max_workers=_env("MAX_WORKERS", 0, int),
            llm_enabled=_env("LLM_ENABLED", True, bool),
            llm_base_url=_env("LLM_BASE_URL", "http://localhost:11434"),
            llm_model=_env("LLM_MODEL", "qwen3:8b"),
            llm_keep_alive=_env("LLM_KEEP_ALIVE", "0"),
            live_confirm=_env("LIVE_TRADING_CONFIRM", ""),
        )
        s.validate()
        return s

    @property
    def workers(self) -> int:
        return self.max_workers or max(1, (os.cpu_count() or 2) - 1)

    def validate(self) -> None:
        if self.mode not in ("DRY_RUN", "PAPER", "LIVE"):
            raise ValueError(f"mode inválido: {self.mode}")
        if self.nu <= 2:
            raise ValueError("ν debe ser > 2 para que la varianza exista")
        if not 0 < self.kelly_fraction <= 1:
            raise ValueError("kelly_fraction ∈ (0, 1]")
        if self.min_tau_s >= self.max_tau_s:
            raise ValueError("min_tau_s < max_tau_s")
        if self.mode == "LIVE" and self.live_confirm != LIVE_CONFIRM_PHRASE:
            raise ValueError(
                f"LIVE requiere LIVE_TRADING_CONFIRM={LIVE_CONFIRM_PHRASE}")

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("live_confirm", None)
        return d
