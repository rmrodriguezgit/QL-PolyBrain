"""Cliente mínimo para el LLM local (Ollama). Solo rol consultivo:
el LLM NUNCA decide operaciones; resume telemetría y señala anomalías.

`keep_alive="0"` descarga el modelo de RAM/VRAM tras cada respuesta.
"""
from __future__ import annotations

import json
import re
import urllib.request


class LocalLLM:
    def __init__(self, base_url: str, model: str, keep_alive: str = "0", timeout: float = 120):
        self.base, self.model, self.keep_alive, self.timeout = base_url.rstrip("/"), model, keep_alive, timeout

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(self.base + "/api/tags", timeout=2) as r:
                names = [m["name"] for m in json.loads(r.read()).get("models", [])]
            return self.model in names
        except Exception:
            return False

    def ask(self, prompt: str, system: str = "") -> str:
        out = self._post("/api/generate", {
            "model": self.model, "prompt": prompt, "system": system, "stream": False,
            "keep_alive": self.keep_alive, "options": {"temperature": 0.2, "num_ctx": 4096},
        })
        return re.sub(r"<think>.*?</think>", "", out.get("response", ""), flags=re.S).strip()

    def unload(self):
        try:
            self._post("/api/generate", {"model": self.model, "keep_alive": 0})
        except Exception:
            pass

    def analyze(self, metrics: dict, recent_cycles: list[dict]) -> str:
        system = ("Eres un analista cuantitativo. Responde en español, conciso, en viñetas. "
                  "No des recomendaciones de inversión; evalúa la calibración del modelo "
                  "(HAR, ν, s_τ, costes) y señala anomalías en la telemetría.")
        prompt = ("Métricas:\n" + json.dumps(metrics, indent=1) +
                  "\n\nÚltimos ciclos:\n" + json.dumps(recent_cycles[-15:], indent=1) +
                  "\n\n¿Qué sugiere esto sobre calibración y costes? /no_think")
        return self.ask(prompt, system)
