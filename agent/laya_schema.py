"""Esquema de decisión tipado de LAYA (el REFLEJO).

LAYA solo EVALÚA: devuelve una decisión tipada por símbolo. Umbrales, tamaño y
efectos secundarios viven en código (policy.py / risk.py), nunca en el modelo.
Todos los símbolos se evalúan en paralelo en UNA sola llamada (array).
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

REGIMES = ("trending", "mean-reverting", "high_vol", "crisis")
DIRECTIONS = ("long", "short", "neutral")
RISK_STATES = ("safe", "near_limit", "reduce")
SCHEMA_VERSION = 1


class SchemaError(ValueError):
    pass


@dataclass(frozen=True)
class LayaDecision:
    symbol: str
    regime: str
    direction: str
    direction_confidence: float   # confianza en `direction`, 0..1
    p_up: float                   # probabilidad calibrada de subida en el horizonte
    toxic_flow: bool
    setup_quality: int            # 0..3
    risk_state: str
    rationale: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def json_schema(symbols: list[str]) -> dict:
    """JSON Schema para salida estructurada (Ollama `format`, o cualquier backend)."""
    item = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "enum": symbols},
            "regime": {"type": "string", "enum": list(REGIMES)},
            "direction": {"type": "string", "enum": list(DIRECTIONS)},
            "direction_confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "p_up": {"type": "number", "minimum": 0, "maximum": 1},
            "toxic_flow": {"type": "boolean"},
            "setup_quality": {"type": "integer", "minimum": 0, "maximum": 3},
            "risk_state": {"type": "string", "enum": list(RISK_STATES)},
            "rationale": {"type": "string", "maxLength": 160},
        },
        "required": ["symbol", "regime", "direction", "direction_confidence", "p_up",
                     "toxic_flow", "setup_quality", "risk_state"],
    }
    return {"type": "object", "properties": {"decisions": {"type": "array", "items": item}},
            "required": ["decisions"]}


def parse_decision(d: dict) -> LayaDecision:
    """Validación estricta: cualquier valor fuera de dominio => SchemaError."""
    try:
        dec = LayaDecision(
            symbol=str(d["symbol"]), regime=str(d["regime"]), direction=str(d["direction"]),
            direction_confidence=float(d["direction_confidence"]), p_up=float(d["p_up"]),
            toxic_flow=bool(d["toxic_flow"]), setup_quality=int(d["setup_quality"]),
            risk_state=str(d["risk_state"]), rationale=str(d.get("rationale", ""))[:160])
    except (KeyError, TypeError, ValueError) as e:
        raise SchemaError(f"campo inválido: {e}") from e
    if dec.regime not in REGIMES or dec.direction not in DIRECTIONS or dec.risk_state not in RISK_STATES:
        raise SchemaError(f"enum fuera de dominio: {d}")
    if not (0 <= dec.direction_confidence <= 1 and 0 <= dec.p_up <= 1 and 0 <= dec.setup_quality <= 3):
        raise SchemaError(f"rango fuera de dominio: {d}")
    if not isinstance(d["toxic_flow"], bool):
        raise SchemaError("toxic_flow debe ser booleano")
    # Coherencia impuesta en código: la confianza direccional se DERIVA de p_up
    # (la probabilidad calibrada); el modelo no puede declarar una confianza distinta.
    conf = dec.p_up if dec.direction == "long" else 1 - dec.p_up if dec.direction == "short" \
        else max(dec.p_up, 1 - dec.p_up)
    if dec.direction != "neutral" and conf < 0.5:
        dec = LayaDecision(dec.symbol, dec.regime, "neutral", 1 - conf, dec.p_up, dec.toxic_flow,
                           dec.setup_quality, dec.risk_state, "[dirección contradice p_up] " + dec.rationale)
        return dec
    return LayaDecision(dec.symbol, dec.regime, dec.direction, conf, dec.p_up, dec.toxic_flow,
                        dec.setup_quality, dec.risk_state, dec.rationale)


def parse_batch(payload: dict, symbols: list[str]) -> dict[str, LayaDecision]:
    out = {}
    for raw in payload.get("decisions", []):
        dec = parse_decision(raw)
        if dec.symbol in symbols:
            out[dec.symbol] = dec
    missing = set(symbols) - set(out)
    if missing:
        raise SchemaError(f"faltan decisiones para {sorted(missing)}")
    return out
