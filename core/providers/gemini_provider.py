"""
core/providers/gemini_provider.py — Google Gemini wrapper (``google-genai`` SDK).
"""

import os
from typing import Iterator

from core.logging_setup import get_logger
from core.providers.backoff import _retry_with_backoff
from core.providers.errors import ProviderError

_log = get_logger(__name__)


class GeminiGenerator:
    """
    Google Gemini API wrapper via the `google-genai` SDK.
    Supports buffered and streaming generation.

    Override the default model with the ``GEMINI_MODEL`` env var or by passing
    ``model_name`` directly.
    """

    DEFAULT_MODEL = "gemini-3.6-flash"
    supports_system = True

    def __init__(self, model_name: str | None = None, timeout: float = 60.0):
        self.model_name = model_name or os.getenv("GEMINI_MODEL") or self.DEFAULT_MODEL
        self.timeout = timeout
        self.client = None
        self._initialize_client()

    def _initialize_client(self):
        """Bootstrap the Gemini client from the environment API key."""
        api_key = os.getenv("GOOGLE_API_KEY_FOR_GEMINI")
        if api_key:
            try:
                from google import genai
                try:
                    self.client = genai.Client(
                        api_key=api_key,
                        http_options={"timeout": int(self.timeout * 1000)},
                    )
                except TypeError:
                    self.client = genai.Client(api_key=api_key)
            except Exception as e:
                _log.warning("Gemini init error: %s", e)
                print(f"  ✘  Gemini init error: {e}")

    def _open_stream(self, prompt: str, system: str | None = None):
        kwargs: dict = {"model": self.model_name, "contents": prompt}
        if system:
            kwargs["config"] = {"system_instruction": system}
        return self.client.models.generate_content_stream(**kwargs)

    def generate(self, prompt: str, system: str | None = None) -> str:
        """Streams the response, rendering tokens live; returns full text."""
        return "".join(self.stream(prompt, render=True, system=system))

    def stream(self, prompt: str, render: bool = False,
               system: str | None = None) -> Iterator[str]:
        """
        Yields text chunks from the Gemini streaming API with retry/backoff.

        Args:
            prompt: Prompt text.
            render:  If True, tokens are printed live to the terminal.
            system:  Optional system instruction kept apart from user data.
        """
        if not self.client:
            self._initialize_client()
            if not self.client:
                raise ProviderError(
                    "Gemini: client not initialized — check GOOGLE_API_KEY_FOR_GEMINI."
                )

        _log.debug("Generating with Gemini (%s)", self.model_name)
        if render:
            print(f"  ⟳ Generating with Gemini ({self.model_name})…", flush=True)

        try:
            stream = _retry_with_backoff(
                self._open_stream, prompt, system, label=f"Gemini {self.model_name}",
            )
        except AttributeError:
            try:
                kwargs: dict = {"model": self.model_name, "contents": prompt}
                if system:
                    kwargs["config"] = {"system_instruction": system}
                response = _retry_with_backoff(
                    self.client.models.generate_content,
                    label=f"Gemini {self.model_name}",
                    **kwargs,
                )
                text = response.text or ""
                if render:
                    print(text, flush=True)
                yield text
            except Exception as e:
                raise ProviderError(f"Gemini: {e}") from e
            return
        except Exception as e:
            raise ProviderError(f"Gemini: {e}") from e

        if render:
            print()
        try:
            for chunk in stream:
                text = chunk.text or ""
                if text:
                    if render:
                        print(text, end="", flush=True)
                    yield text
        except Exception as e:
            raise ProviderError(f"Gemini stream: {e}") from e
        finally:
            if render:
                print()
