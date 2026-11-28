"""Gestión cíclica de todo lo que el sistema escribe a disco.

* logs/polybrain.log      — RotatingFileHandler: LOG_FILE_MAX_MB × LOG_BACKUPS archivos.
* journal/decisions-*.jsonl — un archivo por día; si uno supera JOURNAL_FILE_MAX_MB se
                              rota a .1.jsonl, .2.jsonl…  Retención: LOG_RETENTION_DAYS días.
* journal/regime_*.json   — retención por días.
* agent/schema_versions/v*.json — se conservan las SCHEMA_KEEP propuestas más recientes
                              (current.json nunca se borra).
* Tope global: si journal/ + logs/ superan DISK_BUDGET_MB se borran los archivos más viejos.
"""
from __future__ import annotations

import logging
import os
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS, JOURNAL, SCHEMAS = ROOT / "logs", ROOT / "journal", ROOT / "agent" / "schema_versions"


def _cfg(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def limits() -> dict:
    return {"retention_days": _cfg("LOG_RETENTION_DAYS", 14), "file_max_mb": _cfg("LOG_FILE_MAX_MB", 5),
            "backups": int(_cfg("LOG_BACKUPS", 5)), "journal_file_max_mb": _cfg("JOURNAL_FILE_MAX_MB", 20),
            "disk_budget_mb": _cfg("DISK_BUDGET_MB", 300), "schema_keep": int(_cfg("SCHEMA_KEEP", 30))}


_logger: logging.Logger | None = None


def file_logger() -> logging.Logger:
    global _logger
    if _logger is None:
        L = limits()
        LOGS.mkdir(exist_ok=True)
        h = RotatingFileHandler(LOGS / "polybrain.log", maxBytes=int(L["file_max_mb"] * 2**20),
                                backupCount=L["backups"], encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        _logger = logging.getLogger("polybrain")
        _logger.setLevel(logging.INFO)
        _logger.propagate = False
        _logger.addHandler(h)
    return _logger


def journal_path(day: str) -> Path:
    """Archivo del día; si excede el tamaño máximo, rota a decisions-DAY.N.jsonl."""
    JOURNAL.mkdir(exist_ok=True)
    f = JOURNAL / f"decisions-{day}.jsonl"
    cap = limits()["journal_file_max_mb"] * 2**20
    if f.exists() and f.stat().st_size >= cap:
        n = 1
        while (JOURNAL / f"decisions-{day}.{n}.jsonl").exists():
            n += 1
        f.rename(JOURNAL / f"decisions-{day}.{n}.jsonl")
    return f


def _files() -> list[Path]:
    out = []
    for d in (JOURNAL, LOGS):
        if d.exists():
            out += [p for p in d.iterdir() if p.is_file()]
    return out


def cleanup() -> dict:
    """Aplica retención y tope de disco. Devuelve un resumen."""
    L, now, removed = limits(), time.time(), []
    cutoff = now - L["retention_days"] * 86400
    for p in _files():
        if p.name == "polybrain.log":
            continue
        if p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
            removed.append(p.name)
    if SCHEMAS.exists():
        props = sorted((p for p in SCHEMAS.glob("v*.json")), key=lambda p: p.stat().st_mtime)
        for p in props[:-L["schema_keep"]] if len(props) > L["schema_keep"] else []:
            p.unlink(missing_ok=True)
            removed.append(p.name)
    budget = L["disk_budget_mb"] * 2**20
    files = sorted(_files(), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= budget:
            break
        if p.name == "polybrain.log":
            continue
        total -= p.stat().st_size
        p.unlink(missing_ok=True)
        removed.append(p.name)
    return {"removed": removed, "total_mb": round(total / 2**20, 2), **L}
