"""The organizer's brain: a local vision-language model (e.g. Qwen 3.5) served by Ollama on
this PC's GPU. Every sorting decision comes from this model - there is no rule-based or CPU
fallback. Nothing is sent anywhere except the Ollama server on this machine / home network.
"""
from __future__ import annotations

import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_HOST = "http://127.0.0.1:11434"
PREFERRED = ("qwen3.5", "qwen3-vl", "qwen2.5vl", "gemma3", "llama3.2-vision", "minicpm-v", "llava")


class BrainError(Exception):
    pass


def check_host(host: str) -> str:
    """Only this PC or a private home-network address - never the internet."""
    host = (host or DEFAULT_HOST).strip().rstrip("/")
    if not re.match(r"^https?://", host):
        host = "http://" + host
    u = urllib.parse.urlparse(host)
    name = (u.hostname or "").lower()
    ok = name in ("localhost",) or name.endswith(".local")
    if not ok:
        try:
            ip = ipaddress.ip_address(name)
            ok = ip.is_loopback or ip.is_private or ip.is_link_local
        except ValueError:
            ok = False
    if not ok:
        raise BrainError(f"{name or host} is not a local address. Space Finder only talks to an "
                         "Ollama server on this PC or your home network.")
    return f"{u.scheme}://{u.hostname}:{u.port or 11434}"


class OllamaBrain:
    def __init__(self, model: str = "", host: str = DEFAULT_HOST, require_gpu: bool = True):
        self.host = check_host(host)
        self.wanted = (model or "").strip()
        self.model = ""
        self.vision = False
        self.require_gpu = require_gpu
        self.gpu_share = 0.0
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy

    # ------------------------------------------------------------------ HTTP
    def _req(self, path: str, payload: dict | None = None, timeout: float = 600) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.host + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            raise BrainError(f"Ollama error {e.code}: {e.read()[:300].decode(errors='ignore')}")
        except (urllib.error.URLError, OSError):
            raise BrainError(f"Ollama isn't running at {self.host}. Start Ollama, then try again.")

    # ------------------------------------------------------------------ setup
    def models(self) -> list[str]:
        return [m["name"] for m in self._req("/api/tags", timeout=5).get("models", [])]

    def capabilities(self, name: str) -> list[str]:
        try:
            return self._req("/api/show", {"model": name}, timeout=30).get("capabilities", []) or []
        except BrainError:
            return []

    def pick(self) -> str:
        names = self.models()
        if not names:
            raise BrainError("Ollama has no models. Install one once, e.g.:  ollama pull qwen3.5")
        if self.wanted:
            exact = [n for n in names if n == self.wanted or n == self.wanted + ":latest"]
            if not exact:
                raise BrainError(f"Model '{self.wanted}' isn't installed in Ollama. Installed: "
                                 + ", ".join(names))
            self.model = exact[0]
        else:
            def rank(n):
                low = n.lower()
                return next((i for i, p in enumerate(PREFERRED) if low.startswith(p)), len(PREFERRED))
            self.model = sorted(names, key=rank)[0]
        self.vision = "vision" in self.capabilities(self.model)
        return self.model

    def load(self) -> str:
        """Pick the model, load it into GPU memory and confirm it really runs on the GPU."""
        if not self.model:
            self.pick()
        self._req("/api/generate", {"model": self.model, "prompt": "", "keep_alive": "30m"}, timeout=900)
        self.gpu_share = 0.0
        for m in self._req("/api/ps", timeout=10).get("models", []):
            if m.get("name") == self.model or m.get("model") == self.model:
                size = m.get("size") or 0
                self.gpu_share = (m.get("size_vram") or 0) / size if size else 0.0
        if self.require_gpu and self.gpu_share <= 0.0:
            raise BrainError(f"{self.model} is running on the CPU, not the GPU. Check that Ollama "
                             "sees your graphics card (update the GPU driver, restart Ollama) "
                             "or pick a smaller model that fits in video memory.")
        return self.status

    @property
    def status(self) -> str:
        if not self.model:
            return "Local AI not loaded"
        where = "GPU" if self.gpu_share >= 0.99 else f"{self.gpu_share * 100:.0f}% GPU"
        return f"{self.model} on {where} (local, offline)" + ("" if self.vision else " - text only, no vision")

    # ------------------------------------------------------------------ asking
    def ask(self, system: str, prompt: str, schema: dict, images: list[str] | None = None) -> dict:
        msg = {"role": "user", "content": prompt}
        if images and self.vision:
            msg["images"] = images
        out = self._req("/api/chat", {
            "model": self.model, "stream": False, "format": schema, "think": False,
            "keep_alive": "30m", "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, msg],
        })
        text = (out.get("message") or {}).get("content", "")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", text, re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except json.JSONDecodeError:
                    pass
            raise BrainError("The local model gave an unreadable answer.")
