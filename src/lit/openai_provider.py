from __future__ import annotations

import json
import random
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from .config import LLMProviderConfig, load_config
from .llm_provider import LLMProvider


class OpenAIProvider(LLMProvider):
    """OpenAI-compatible provider using Chat Completions endpoint."""

    def __init__(self, config: LLMProviderConfig) -> None:
        self.config = config

    @classmethod
    def from_config(cls) -> "OpenAIProvider":
        """Create provider instance from config file."""
        cfg = load_config()
        return cls(cfg.llm.openai)

    def generate(self, prompt: str) -> str:
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": "You must output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        response = self._request("/chat/completions", payload)
        try:
            return response["choices"][0]["message"]["content"]
        except Exception as exc:
            raise RuntimeError(f"Unexpected OpenAI response: {response}") from exc

    def _request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        base = self.config.base_url.rstrip("/") + "/"
        url = urljoin(base, path.lstrip("/"))
        headers = {
            "Content-Type": "application/json",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        attempt = 0
        while True:
            req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            try:
                with urlopen(req, timeout=self.config.timeout_sec) as resp:
                    data = resp.read().decode("utf-8")
                    return json.loads(data)
            except HTTPError as exc:
                if exc.code == 429 or 500 <= exc.code <= 599:
                    if attempt >= self.config.max_retries:
                        raise
                    delay = (2**attempt) + random.uniform(0, 1)
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise
            except URLError:
                if attempt >= self.config.max_retries:
                    raise
                delay = (2**attempt) + random.uniform(0, 1)
                time.sleep(delay)
                attempt += 1
                continue
