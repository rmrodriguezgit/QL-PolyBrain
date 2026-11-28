# QL-PolyBrain

Quant Volatility Stack para mercados **Up / Down** de BTC a corto plazo en Polymarket:
volatilidad realizada intradía con **HAR** → valoración con **t de Student** → **edge neto
de costes** sobre el libro → entrada solo si `edge > MIN_EDGE` → **hold hasta resolución**.

> Modo por defecto: **PAPER** con datos **simulados**. No hay ejecución real implementada:
> `LiveBroker` se niega a operar a propósito. Esto es software experimental, no asesoría financiera.

## Arranque rápido

```bash
./start.sh                      # instala Electron la 1ª vez, crea .venv y abre la app
```

Sin interfaz:

```bash
python3.12 bootstrap.py         # crea .venv (solo la primera vez / si cambia requirements.txt)
.venv/bin/python main.py        # bucle en consola
.venv/bin/python main.py --backtest 400
.venv/bin/python -m pytest -q
```

Configura copiando `.env.example` a `.env`.

## Flujo de decisión (cada `EVAL_INTERVAL_S`)

1. **Feed** (hilo `feed`): precios de 1 s en un ring buffer acotado (`PriceBuffer`).
2. **RV**: `RV_1, RV_5, RV_15 = Σ r²` de los últimos 60/300/900 s.
3. **HAR** (tasa por segundo): `ln(rate_τ) = β0 + β1 ln(RV_1/60) + β5 ln(RV_5/300) + β15 ln(RV_15/900)`,
   `v_τ = rate_τ · τ`. Piso `var_floor` evita `log(0)`.
4. **t de Student**: `s_τ = sqrt(v_τ (ν−2)/ν)` (así `Var = v_τ`),
   `p_Up = 1 − T_ν((ln(K/S) − μ_τ)/s_τ)`, `p_Down = 1 − p_Up`. Up ⇔ `S_T ≥ K`; con `S > K` → `p_Up > ½`.
5. **Costes**: VWAP recorriendo los asks para el tamaño deseado + fee (`rate·p·(1−p)`) + colchón de slippage.
6. **Filtro**: `τ ∈ [MIN_TAU_S, MAX_TAU_S]`, llenado completo, `edge = p − coste > MIN_EDGE`, una entrada por mercado.
7. **Sizing**: Kelly binario `f* = (p − c)/(1 − c)` × `KELLY_FRACTION`, acotado por `MAX_STAKE`; salvaguarda `max_daily_loss`.
8. **Liquidación** al cierre de la ventana y métricas (win rate, PnL, DD, ciclos/h, latencia).

### Puntos críticos de calibración
- **ν**: controla colas; ν bajo (3–5) reduce la confianza en movimientos lejanos al strike. Calíbralo por log-verosimilitud de `ln(S_T/S_t)/s_τ` histórico.
- **s_τ / τ**: todo está en **segundos**; si cambias la frecuencia del feed, cambia las ventanas.
- **β HAR**: `HARModel.fit()` hace OLS agrupando horizontes 1–15 min con corrección de Jensen. Recalibra con datos reales (los valores por defecto asumen ~50 % vol anual).
- **Costes**: con edges de pocos centavos, el VWAP real del libro y los fees deciden todo. Revisa `TAKER_FEE_RATE` vigente en Polymarket.
- **K**: Polymarket resuelve con el precio Chainlink al inicio/fin de ventana; en modo `live` se aproxima con Binance.

## Arquitectura

```
config/settings.py           umbrales, ν, HAR, sizing, modo DRY_RUN/PAPER/LIVE
data/spot_feed.py            Binance 1 s (solo lectura) + PriceBuffer acotado
data/polymarket_clob.py      descubrimiento btc-updown-15m-* (gamma) + libro CLOB
data/simulator.py            precios con vol estocástica y libro sintético
models/har_model.py          RV y HAR en log-varianza (fit vectorizado)
models/student_t_model.py    CDF t sin SciPy, pricing, VWAP, edge
execution/edge_filter.py     filtros de edge/liquidez/τ
execution/order_manager.py   Kelly, PaperBroker, DryRunBroker, LiveBroker (bloqueado)
execution/settlement_tracker.py  posiciones, PnL, drawdown, latencias
backtest/replay_engine.py    backtest en ProcessPool (todos los núcleos)
llm/local_llm.py             Ollama local, rol solo consultivo
main.py                      orquestador (consola o --ipc para Electron)
bootstrap.py                 autoconfiguración del .venv
electron/                    shell de escritorio
```

## Concurrencia y recursos
- **Hilos**: `feed`, `decision` y un `ThreadPoolExecutor(2)` para LLM/backtests (no bloquean el ciclo).
- **Núcleos**: el backtest reparte bloques de mercados en `cpu_count−1` procesos; cada proceso genera sus datos (sin copiar arrays grandes) y el pool se destruye al terminar.
- **Memoria**: buffers `deque(maxlen)`, DOM del renderer acotado, `gc.collect()` periódico y tras tareas pesadas, `LLM_KEEP_ALIVE=0` descarga el modelo de Ollama tras cada respuesta, y el backend se apaga limpio al cerrar la ventana.

## LLM local
Usa Ollama (`LLM_MODEL=qwen3:8b` por defecto). El botón *Analizar* envía métricas y últimos ciclos
para obtener un diagnóstico de calibración. **El LLM nunca decide operaciones.**

## Git
```bash
git init && git add . && git commit -m "QL-PolyBrain: HAR + t-Student stack"
git remote add origin https://github.com/rmrodriguezgit/QL-PolyBrain.git
git push -u origin main
```

---

# Agente cripto 24/7 (CEREBRO + LAYA) — paper trading

Especificación completa, fases y compuertas: [docs/AGENT_SPEC.md](docs/AGENT_SPEC.md).

En la app: **▶ AGENTE** arranca el bucle con datos reales de Binance (BTC, ETH, SOL), **INVESTIGAR RÉGIMEN**
recoge métricas de fuentes primarias (CoinGecko, DefiLlama, Binance) con URL y hora, **REVISIÓN NOCTURNA**
genera una propuesta de esquema y **⏻ KILL SWITCH** cierra todo.

Variables: `LAYA_BACKEND=ollama|laya-mlx|heuristic`, `LAYA_MLX_URL`, `AGENT_SYMBOLS`, `AGENT_INTERVAL_S`,
`ANTHROPIC_API_KEY` (opcional, para escalar al CEREBRO).

No hay broker real: todas las órdenes se simulan contra el libro real.
