"""
core/providers/ollama_provider.py — Ollama local-inference wrapper (no API key).
"""

import json
import os
from typing import Iterator

from core.logging_setup import get_logger
from core.providers.backoff import _retry_with_backoff
from core.providers.errors import ProviderError

_log = get_logger(__name__)


class OllamaGenerator:
    """
    Ollama HTTP-API wrapper for local model inference.

    No SDK / API key required — talks straight to ``http://localhost:11434``
    (override with ``OLLAMA_HOST``). The model must already be pulled
    (``ollama pull <model>``); the default is ``llama3`` but any installed
    model works via ``OLLAMA_MODEL`` or the constructor.
    """

    DEFAULT_HOST    = "http://localhost:11434"
    DEFAULT_MODEL   = "llama3"
    supports_system = True

    def __init__(self, model_name: str | None = None, host: str | None = None,
                 timeout: float = 120.0):
        self.model_name = (model_name
                           or os.getenv("OLLAMA_MODEL")
                           or self.DEFAULT_MODEL)
        self.host = (host or os.getenv("OLLAMA_HOST")
                     or self.DEFAULT_HOST).rstrip("/")
        self.timeout = timeout
        # Lazy import so the module load doesn't depend on `requests` here
        import requests as _requests
        self._requests = _requests

    def installed_models(self) -> list[str]:
        """Names of the models the daemon has pulled, or [] when it does not answer."""
        try:
            r = self._requests.get(f"{self.host}/api/tags", timeout=3)
            if r.status_code != 200:
                return []
            return [m["name"] for m in r.json().get("models", []) if m.get("name")]
        except Exception:
            return []

    def use_installed_model(self) -> bool:
        """
        Points the generator at a model the daemon has pulled: the configured
        one when present (``llama3`` matches ``llama3:latest``), otherwise the
        first pulled model. Returns False when no model is pulled.
        """
        installed = self.installed_models()
        if not installed:
            return False
        configured = self.model_name
        if not any(name == configured or name == f"{configured}:latest" for name in installed):
            self.model_name = installed[0]
        return True

    def _ping(self) -> bool:
        """Quick health check; returns True if the daemon answers ``/api/tags``."""
        try:
            r = self._requests.get(f"{self.host}/api/tags", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def generate(self, prompt: str, system: str | None = None) -> str:
        """Streams the response, rendering tokens live; returns full text."""
        return "".join(self.stream(prompt, render=True, system=system))

    def stream(self, prompt: str, render: bool = False,
               system: str | None = None) -> Iterator[str]:
        """
        Streams from Ollama's ``/api/generate`` endpoint. Each line is a JSON
        object with a ``response`` token; the final object has ``done: true``.
        """
        if not self._ping():
            raise ProviderError(f"Ollama: daemon not reachable at {self.host}. "
                                f"Start it with `ollama serve` or set OLLAMA_HOST.")

        _log.debug("Generating with Ollama (%s @ %s)", self.model_name, self.host)
        if render:
            print(f"  ⟳ Generating with Ollama ({self.model_name} @ {self.host})…", flush=True)

        payload: dict = {"model": self.model_name, "prompt": prompt, "stream": True}
        if system:
            payload["system"] = system

        try:
            response = _retry_with_backoff(
                self._requests.post,
                f"{self.host}/api/generate",
                json=payload,
                timeout=self.timeout,
                stream=True,
                label=f"Ollama {self.model_name}",
            )
            response.raise_for_status()
        except Exception as e:
            raise ProviderError(f"Ollama: {e}") from e

        if render:
            print()
        try:
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                try:
                    payload = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if "error" in payload:
                    raise ProviderError(f"Ollama: {payload['error']}")
                text = payload.get("response", "")
                if text:
                    if render:
                        print(text, end="", flush=True)
                    yield text
                if payload.get("done"):
                    break
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f"Ollama stream: {e}") from e
        finally:
            if render:
                print()
