# Agente cripto 24/7 — especificación y plan en seis fases

> **AgenKit**: no lo instalé ni lo verifiqué (es software externo de agenkit.xyz).
> Este documento sigue sus seis fases con una compuerta del operador en cada una,
> para que puedas apuntar AgenKit aquí si decides instalarlo.

## Arquitectura
| Capa | Quién | Qué hace | Archivo |
|---|---|---|---|
| CEREBRO | Claude Opus 5.5 (opcional, `ANTHROPIC_API_KEY`) + LLM local | investigación de régimen, relectura profunda, revisión nocturna | `agent/research.py`, `agent/reflex.py::BrainEscalation`, `agent/nightly_review.py` |
| REFLEJO | **LAYA** | decisión tipada por vela, todos los símbolos en 1 llamada | `agent/reflex.py`, `agent/laya_schema.py` |
| Código | determinista | estado, umbrales, tamaño, riesgo, órdenes | `agent/state_engine.py`, `agent/policy.py`, `agent/risk.py`, `agent/broker.py` |

LAYA tiene 3 backends (`LAYA_BACKEND`): `ollama` (por defecto), `laya-mlx` (servidor OpenAI-compatible en `LAYA_MLX_URL`, si lo ejecutas tú) y `heuristic` (determinista).
Si el backend falla o viola el esquema → fallback heurístico **marcado como degradado**: no abre posiciones nuevas.

## Fases y compuertas
| # | Fase | Entregable | Compuerta del operador |
|---|---|---|---|
| 1 | Especificación | este documento | aprobar alcance: **solo paper** |
| 2 | Arquitectura | separación CEREBRO / LAYA / código; esquema en `agent/laya_schema.py` | aprobar esquema y límites de `RiskLimits` |
| 3 | Plan | `tests/test_agent.py` primero (causalidad, esquema, compuertas, riesgo, Brier) | aprobar la lista de invariantes |
| 4 | Construcción test-first | `agent/*.py`, `main.py::handle_agent` | `pytest` verde |
| 5 | Revisión | `docs/AGENT_SPEC.md` § Riesgos; revisión nocturna | revisar el diario `journal/` tras ≥ 1 semana en paper |
| 6 | Lanzamiento | `./start.sh` → ▶ AGENTE (paper) | broker real: **no implementado**, decisión tuya |

## Esquema LAYA (por símbolo)
`regime ∈ {trending, mean-reverting, high_vol, crisis}` · `direction ∈ {long, short, neutral}` ·
`p_up ∈ [0,1]` · `toxic_flow: bool` · `setup_quality ∈ {0..3}` · `risk_state ∈ {safe, near_limit, reduce}`.
`direction_confidence` **se deriva en código** de `p_up`; si contradice la dirección → `neutral`.

## Política (código)
Dispara solo si `setup_quality ≥ 2`, `confianza > 0.80`, `risk_state = safe`, sin flujo tóxico, régimen ≠ crisis y LAYA no degradado.
Tamaño = ¼ · Kelly(`p_win`, b = 1.5) como fracción de equity **arriesgada**; stop = 2σ₁₅ₘ, objetivo = 1.5 × stop.
Escalado al CEREBRO si confianza < 0.60 o régimen = crisis (solo con `ANTHROPIC_API_KEY`).

## Riesgo (código, el modelo no puede anularlo)
Drawdown máx. 15 % → **kill switch** (cierra todo, rearme manual) · pérdida diaria 5 % · posición 25 % equity ·
exposición bruta 60 % · spread ≤ 15 bps · datos ≤ 90 s. Kill también con archivo `KILL` o `POLYBRAIN_KILL=1`.

## Revisión nocturna
00:05 UTC o botón: Brier vs climatología, calibración por deciles, acierto de disparadas, ganadoras perdidas →
`agent/schema_versions/vN.json` **propuesta**. Se activa solo con `approve(N)` (compuerta), nunca sola.
