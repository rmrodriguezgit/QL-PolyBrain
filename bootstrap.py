"""Autoconfiguración: crea `.venv` la primera vez e instala dependencias.

Se ejecuta con cualquier Python ≥ 3.10 del sistema. Re-instala solo si cambia
requirements.txt (hash guardado en .venv/.polybrain_ready). Emite JSON por línea.
Imprime al final {"type":"venv","python": <ruta al intérprete del venv>}.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
REQ = ROOT / "requirements.txt"
MARK = VENV / ".polybrain_ready"


def say(kind, **kw):
    print(json.dumps({"type": kind, **kw}), flush=True)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main():
    digest = hashlib.sha256(REQ.read_bytes()).hexdigest()
    py = venv_python()
    if py.exists() and MARK.exists() and MARK.read_text().strip() == digest:
        say("venv", python=str(py), fresh=False)
        return
    if not py.exists():
        say("log", msg=f"creando entorno virtual en {VENV} con Python {sys.version.split()[0]}")
        venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
    say("log", msg="instalando dependencias…")
    for args in (["-m", "pip", "install", "--upgrade", "pip", "-q"],
                 ["-m", "pip", "install", "-r", str(REQ), "--progress-bar", "off"]):
        proc = subprocess.Popen([str(py), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            say("log", msg=line.rstrip())
        if proc.wait() != 0:
            say("error", msg="pip falló; revisa la salida anterior")
            sys.exit(1)
    MARK.write_text(digest)
    say("venv", python=str(py), fresh=True)


if __name__ == "__main__":
    main()
