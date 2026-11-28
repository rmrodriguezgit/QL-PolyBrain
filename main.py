"""Orquestador de QL-PolyBrain.

Uso:
  python main.py                 # bucle en consola (PAPER + simulado por defecto)
  python main.py --ipc           # backend para Electron (JSON por stdin/stdout)
  python main.py --backtest 400  # backtest multi-núcleo y salir

Concurrencia:
  * hilo `feed`      : ingesta de precios (simulada o Binance)
  * hilo `decision`  : ciclo HAR → t-Student → edge → orden
  * ThreadPool (io)  : LLM local y lanzamiento de backtests
  * ProcessPool      : backtests en todos los núcleos (se crea y destruye por tarea)
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from config.settings import Settings
from data.simulator import SimulatedSpotFeed, SyntheticBook
from data.spot_feed import PriceBuffer, BinanceSpotFeed
from data import polymarket_clob as pm
from execution.edge_filter import EdgeFilter
from execution.order_manager import make_broker, stake_usd
from execution.settlement_tracker import SettlementTracker, Position
from llm.local_llm import LocalLLM
from models.har_model import HARModel
from models.student_t_model import price_up_down

_out_lock = threading.Lock()


def emit(kind: str, **payload):
    if kind in ("log", "error", "agent_fill", "agent_close", "settlement", "test_result", "settings_saved"):
        try:
            from runtime.logrotate import file_logger
            lvl = {"error": 40, "warn": 30}.get(payload.get("level", "error" if kind == "error" else "info"), 20)
            file_logger().log(lvl, "%s %s", kind, json.dumps(payload, default=float, ensure_ascii=False)[:2000])
        except Exception:
            pass
    with _out_lock:
        sys.stdout.write(json.dumps({"type": kind, "ts": time.time(), **payload}, default=float) + "\n")
        sys.stdout.flush()


class Engine:
    def __init__(self, settings: Settings):
        self.s = settings
        self.har = HARModel.from_params(settings.har)
        self.filter = EdgeFilter(settings)
        self.broker = make_broker(settings)
        self.tracker = SettlementTracker()
        self.buf = PriceBuffer(settings.price_buffer_s)
        self.cycles: deque[dict] = deque(maxlen=500)
        self.io = ThreadPoolExecutor(max_workers=max(4, settings.workers), thread_name_prefix="io")
        self.llm = LocalLLM(settings.llm_base_url, settings.llm_model, settings.llm_keep_alive)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._market: pm.UpDownMarket | None = None
        self._busy = threading.Lock()
        self._setup_feed()

    # ------------------------------------------------------------ feeds
    def _setup_feed(self):
        if self.s.data_source == "simulated":
            self.sim = SimulatedSpotFeed(seed=int(time.time()) % 10_000)
            self.book = SyntheticBook(seed=1)
            start = self.sim.now() - 1800
            for i, p in enumerate(self.sim.history(1800)):
                self.buf.push(start + i + 1, float(p))
            self.clock = self.sim.now
        else:
            self.sim = None
            self.live = BinanceSpotFeed(self.buf)
            self.clock = time.time

    def _feed_loop(self):
        if self.sim is None:
            try:
                self.live.backfill(1000)
            except Exception as e:
                emit("log", level="error", msg=f"backfill Binance falló: {e}")
        while not self._stop.is_set():
            try:
                if self.sim is not None:
                    p = self.sim.step()
                    self.buf.push(self.sim.now(), p)
                    self._stop.wait(1.0 / self.s.sim_speed)
                else:
                    self.live.poll()
                    self._stop.wait(1.0)
            except Exception as e:
                emit("log", level="warn", msg=f"feed: {e}")
                self._stop.wait(2.0)

    # ------------------------------------------------------------ markets
    def _current_market(self, now: float) -> pm.UpDownMarket | None:
        start, end = pm.window_bounds(now, self.s.market_period_s)
        if self._market and self._market.start == start:
            return self._market
        if self.sim is not None:
            m = pm.UpDownMarket(f"SIM-{int(start)}", start, end, self.buf.price_at(start))
        else:
            m = pm.discover_market(now, self.s.market_period_s)
            if m:
                m.strike = self.buf.price_at(start)
        self._market = m
        return m

    def _asks(self, m: pm.UpDownMarket, S: float, tau: float):
        if self.sim is not None:
            return self.book.quote(S, m.strike, tau, self.sim.true_rate(), self.s.nu)
        return pm.fetch_asks(m.token_up), pm.fetch_asks(m.token_down)

    def _settle_due(self, now: float):
        for mid, pos in list(self.tracker.open.items()):
            if now >= pos.expiry:
                px = self.buf.price_at(pos.expiry)
                if px is not None:
                    done = self.tracker.settle(mid, px)
                    emit("settlement", position=done.__dict__)

    # ------------------------------------------------------------ ciclo
    def cycle(self) -> dict | None:
        t0 = time.perf_counter()
        now = self.clock()
        self._settle_due(now)
        last = self.buf.last()
        m = self._current_market(now)
        if not last or not m or m.strike is None or len(self.buf) < 901:
            return None
        S = last[1]
        tau = m.tau(now)
        rv1, rv5, rv15 = self.buf.rv()
        v_tau = self.har.project_variance(rv1, rv5, rv15, tau)
        pr = price_up_down(S, m.strike, v_tau, self.s.nu, self.s.mu_per_s * tau)
        asks_up, asks_dn = self._asks(m, S, tau)
        if not asks_up or not asks_dn:
            return None
        prob, top = max(((pr.p_up, asks_up[0][0]), (pr.p_down, asks_dn[0][0])), key=lambda c: c[0] - c[1])
        usd = stake_usd(prob, top, self.s.bankroll, self.s.kelly_fraction, self.s.max_stake, self.s.min_stake)
        shares = usd / top if usd > 0 else self.s.min_stake / top
        risk_halt = -self.tracker.metrics()["cum_pnl"] >= self.s.max_daily_loss
        d = self.filter.decide(tau, pr, asks_up, asks_dn, shares,
                               already_positioned=self.tracker.has_position(m.market_id) or risk_halt)
        if risk_halt:
            d.reason = "salvaguarda: pérdida máxima alcanzada"
        if d.action != "SKIP" and usd <= 0:
            d.action, d.reason = "SKIP", "Kelly ≤ stake mínimo"
        executed = False
        if d.action != "SKIP":
            fill = self.broker.submit(m.market_id, d.side.side, shares, d.side.cost)
            if fill:
                self.tracker.add(Position(m.market_id, d.side.side, shares, d.side.cost,
                                          m.strike, m.end, now))
                executed = True
        lat = (time.perf_counter() - t0) * 1000
        self.tracker.record_cycle(lat, executed)
        rec = {"t": now, "market": m.market_id, "tau": tau, "S": S, "K": m.strike,
               "RV_1": rv1, "RV_5": rv5, "RV_15": rv15, "v_tau": v_tau, "s_tau": pr.s_tau,
               "p_up": pr.p_up, "p_down": pr.p_down,
               "cost_up": d.up.cost, "cost_down": d.down.cost,
               "edge_up": d.up.edge, "edge_down": d.down.edge,
               "decision": d.action, "reason": d.reason, "executed": executed, "latency_ms": lat}
        self.cycles.append(rec)
        return rec

    def _decision_loop(self):
        n = 0
        scale = self.s.sim_speed if self.sim is not None else 1.0
        while not self._stop.is_set():
            try:
                rec = self.cycle()
                if rec:
                    emit("cycle", cycle=rec)
                    n += 1
                    if n % 10 == 0:
                        emit("metrics", metrics=self.tracker.metrics())
                    if n % 200 == 0:
                        gc.collect()
            except Exception as e:
                emit("log", level="error", msg=f"ciclo: {e}", trace=traceback.format_exc(limit=3))
            self._stop.wait(self.s.eval_interval_s / scale)

    # ------------------------------------------------------------ control
    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._threads = [threading.Thread(target=self._feed_loop, name="feed", daemon=True),
                         threading.Thread(target=self._decision_loop, name="decision", daemon=True)]
        for t in self._threads:
            t.start()
        emit("status", running=True, settings=self.s.to_dict())

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)
        self._threads = []
        gc.collect()
        emit("status", running=False)

    def backtest(self, n_markets: int = 400):
        if not self._busy.acquire(blocking=False):
            emit("log", level="warn", msg="ya hay una tarea pesada en curso")
            return

        def job():
            try:
                from backtest.replay_engine import run_backtest
                emit("log", msg=f"backtest: {n_markets} mercados en {self.s.workers} núcleos")
                res = run_backtest(self.s, n_markets, progress=lambda f: emit("progress", task="backtest", value=f))
                emit("backtest", result=res)
            except Exception as e:
                emit("log", level="error", msg=f"backtest: {e}", trace=traceback.format_exc(limit=5))
            finally:
                self._busy.release()
                gc.collect()
        self.io.submit(job)

    def analyze(self):
        if not self.s.llm_enabled:
            emit("llm", text="LLM deshabilitado (LLM_ENABLED=false)")
            return

        def job():
            if not self.llm.available():
                emit("llm", text=f"LLM local no disponible ({self.s.llm_model} en {self.s.llm_base_url})")
                return
            emit("log", msg="consultando LLM local…")
            try:
                emit("llm", text=self.llm.analyze(self.tracker.metrics(), list(self.cycles)))
            except Exception as e:
                emit("llm", text=f"error LLM: {e}")
        self.io.submit(job)

    def shutdown(self):
        self.stop()
        self.io.shutdown(wait=False, cancel_futures=True)
        self.llm.unload()
        self.cycles.clear()
        gc.collect()


AGENT_CMDS = {"agent_start", "agent_stop", "kill", "rearm", "research", "review", "approve"}


def handle_agent(engine: Engine, cmd: str, msg: dict):
    """Comandos del agente cripto 24/7 (paper). Las tareas lentas van al pool de E/S."""
    from agent.runner import AgentEngine
    if getattr(engine, "agent", None) is None:
        engine.agent = AgentEngine(engine.s, emit)
    ag = engine.agent
    try:
        if cmd == "agent_start":
            ag.start()
        elif cmd == "agent_stop":
            ag.stop()
        elif cmd == "kill":
            ag.risk.kill("manual (UI)")
            emit("log", level="warn", msg="KILL SWITCH disparado: se cerrarán posiciones en el próximo ciclo")
        elif cmd == "rearm":
            ag.risk.rearm()
            emit("log", msg="kill switch rearmado")
        elif cmd == "research":
            def job():
                from agent.research import build_report, save_report
                rep = build_report()
                save_report(rep)
                emit("research", report=rep.to_dict())
            engine.io.submit(job)
        elif cmd == "review":
            llm = engine.llm if engine.s.llm_enabled and engine.llm.available() else None
            engine.io.submit(ag.run_review, llm)
        elif cmd == "approve":
            from agent.nightly_review import approve
            emit("log", msg=f"esquema aprobado: {approve(int(msg['version']))}")
    except Exception as e:
        emit("log", level="error", msg=f"{cmd}: {e}")


CONTROL_CMDS = {"test_llm", "test_laya", "get_settings", "save_settings", "report"}


_CTL_POOL: ThreadPoolExecutor | None = None


def ctl_pool() -> ThreadPoolExecutor:
    """Pool propio para la UI: nunca queda en cola detrás del backtest ni del LLM de análisis."""
    global _CTL_POOL
    if _CTL_POOL is None:
        _CTL_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ctl")
    return _CTL_POOL


def handle_control(engine: Engine, cmd: str, msg: dict):
    from runtime import control as ctl

    def run():
        try:
            if cmd == "test_llm":
                emit("test_result", result=ctl.test_llm(engine, lambda r: emit("test_progress", result=r)))
            elif cmd == "test_laya":
                emit("test_result", result=ctl.test_laya(engine, lambda r: emit("test_progress", result=r)))
            elif cmd == "get_settings":
                emit("settings", data=ctl.get_settings(engine.s))
            elif cmd == "save_settings":
                emit("settings_saved", result=ctl.save_settings(msg.get("values", {})))
            elif cmd == "report":
                emit("report", report=ctl.build_report(engine))
        except Exception as e:
            emit("log", level="error", msg=f"{cmd}: {e}")
            if cmd == "save_settings":
                emit("settings_saved", result={"error": str(e)})
    ctl_pool().submit(run)


def ipc_loop(engine: Engine):
    from runtime.control import VERSION
    from runtime.logrotate import cleanup
    r = cleanup()
    emit("log", msg=f"logs: {r['total_mb']} MB en disco · retención {r['retention_days']:.0f} días · tope {r['disk_budget_mb']:.0f} MB"
         + (f" · {len(r['removed'])} archivos viejos borrados" if r["removed"] else ""))
    emit("ready", settings=engine.s.to_dict(), workers=engine.s.workers, version=VERSION)
    if engine.s.llm_enabled:
        # Precarga del modelo en segundo plano: la 1ª prueba/decisión no paga la carga en frío.
        def warm():
            from runtime.control import WARM
            try:
                if engine.llm.available():
                    engine.llm.ask("ok", keep_alive=WARM, max_tokens=1)
                    emit("log", msg=f"modelo {engine.s.llm_model} precargado en memoria")
            except Exception as e:
                emit("log", level="warn", msg=f"precarga LLM: {e}")
        ctl_pool().submit(warm)
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        cmd = msg.get("cmd")
        if cmd == "start":
            engine.start()
        elif cmd == "stop":
            engine.stop()
        elif cmd == "backtest":
            engine.backtest(int(msg.get("markets", 400)))
        elif cmd == "analyze":
            engine.analyze()
        elif cmd == "metrics":
            emit("metrics", metrics=engine.tracker.metrics())
        elif cmd in CONTROL_CMDS:
            handle_control(engine, cmd, msg)
        elif cmd in AGENT_CMDS:
            handle_agent(engine, cmd, msg)
        elif cmd == "shutdown":
            break
    if getattr(engine, "agent", None):
        engine.agent.shutdown()
    engine.shutdown()
    emit("bye")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ipc", action="store_true")
    ap.add_argument("--backtest", type=int, default=0)
    args = ap.parse_args()
    settings = Settings.from_env()
    if args.backtest:
        from backtest.replay_engine import run_backtest
        res = run_backtest(settings, args.backtest)
        res.pop("equity_curve")
        print(json.dumps(res, indent=2))
        return
    engine = Engine(settings)
    if args.ipc:
        ipc_loop(engine)
        return
    engine.start()
    try:
        while True:
            time.sleep(10)
            emit("metrics", metrics=engine.tracker.metrics())
    except KeyboardInterrupt:
        engine.shutdown()


if __name__ == "__main__":
    main()
