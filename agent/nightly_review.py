"""Revisión nocturna (CEREBRO): lee el diario, mide calibración y versiona el esquema.

1. Lee journal/decisions-*.jsonl (cada decisión de LAYA con su resultado a 15 min).
2. Brier score de p_up, tabla de calibración por deciles, tasa de acierto de las
   operaciones disparadas y de las "perdidas" (setups que se filtraron y habrían ganado).
3. Propone ajustes de umbral con reglas explícitas y, si hay LLM local, una
   reescritura de las instrucciones de LAYA.
4. Escribe agent/schema_versions/v{N}.json como PROPUESTA. Solo pasa a current.json
   cuando el operador la aprueba (compuerta) — nunca se autopublica.
"""
from __future__ import annotations

import glob
import json
import time
from pathlib import Path

import numpy as np

from agent.reflex import SCHEMA_DIR, load_instructions

ROOT = Path(__file__).resolve().parent.parent
JOURNAL = ROOT / "journal"


def load_journal(days: int = 1) -> list[dict]:
    files = sorted(glob.glob(str(JOURNAL / "decisions-*.jsonl")))[-days:]
    rows = []
    for f in files:
        for line in Path(f).read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("outcome_up") is not None:
                rows.append(r)
    return rows


def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((p - y) ** 2)) if p.size else float("nan")


def calibration_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi if hi < 1 else p <= hi)
        if m.any():
            out.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": int(m.sum()),
                        "pred": round(float(p[m].mean()), 3), "real": round(float(y[m].mean()), 3)})
    return out


def review(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "note": "sin decisiones con resultado; nada que revisar"}
    p = np.array([r["p_up"] for r in rows], float)
    y = np.array([1.0 if r["outcome_up"] else 0.0 for r in rows])
    base = brier(np.full_like(p, y.mean()), y)
    fired = [r for r in rows if r.get("fired")]
    missed = [r for r in rows if not r.get("fired") and r.get("direction") != "neutral"
              and ((r["direction"] == "long") == bool(r["outcome_up"]))]
    hit = lambda rs: float(np.mean([(r["direction"] == "long") == bool(r["outcome_up"]) for r in rs])) if rs else None  # noqa: E731
    res = {
        "n": len(rows), "brier": round(brier(p, y), 5), "brier_climatology": round(base, 5),
        "skill": round(1 - brier(p, y) / base, 4) if base > 0 else None,
        "calibration": calibration_table(p, y),
        "fired": len(fired), "fired_hit_rate": hit(fired),
        "missed_winners": len(missed),
        "toxic_rate": float(np.mean([r.get("toxic_flow", False) for r in rows])),
    }
    res["proposals"] = propose(res)
    return res


def propose(res: dict) -> list[str]:
    props = []
    if res.get("skill") is not None and res["skill"] < 0:
        props.append("Brier peor que la climatología: encoger p_up hacia 0.5 y subir min_confidence a 0.85")
    over = [c for c in res["calibration"] if c["n"] >= 20 and abs(c["pred"] - c["real"]) > 0.1]
    if over:
        props.append(f"descalibración en bins {[c['bin'] for c in over]}: recalibrar (isotónica/Platt)")
    if res["fired"] >= 20 and (res["fired_hit_rate"] or 0) < 0.5:
        props.append("operaciones disparadas con acierto < 50%: endurecer setup_quality ≥ 3")
    if not props:
        props.append("sin cambios: calibración dentro de tolerancia")
    return props


def write_proposal(res: dict, llm=None) -> Path:
    SCHEMA_DIR.mkdir(exist_ok=True)
    version, instructions = load_instructions()
    new_instr = instructions
    if llm is not None and res.get("n"):
        try:
            new_instr = llm.ask(
                "Reescribe estas instrucciones del evaluador LAYA para corregir la calibración. "
                "Mantén el mismo esquema de salida, sé conciso, no añadas umbrales de tamaño "
                f"(esos viven en código).\nInstrucciones:\n{instructions}\n\nRevisión:\n"
                f"{json.dumps(res, ensure_ascii=False)} /no_think") or instructions
        except Exception:
            pass
    out = SCHEMA_DIR / f"v{version + 1}.json"
    out.write_text(json.dumps({"version": version + 1, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                               "status": "proposed", "review": res, "instructions": new_instr},
                              indent=2, ensure_ascii=False))
    return out


def approve(version: int) -> Path:
    """Compuerta del operador: promueve vN a current.json."""
    src = SCHEMA_DIR / f"v{version}.json"
    d = json.loads(src.read_text())
    d["status"] = "approved"
    cur = SCHEMA_DIR / "current.json"
    cur.write_text(json.dumps(d, indent=2, ensure_ascii=False))
    return cur


if __name__ == "__main__":
    r = review(load_journal())
    print(json.dumps(r, indent=2, ensure_ascii=False))
    print("propuesta:", write_proposal(r))
