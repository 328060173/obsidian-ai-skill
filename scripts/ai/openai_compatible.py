"""Generic OpenAI-compatible provider. Layer 2 — no filesystem access.

A single provider that talks to any OpenAI-compatible ``/chat/completions``
endpoint (DeepSeek, Qwen DashScope compatible mode, Doubao Ark, OpenAI itself,
local Ollama/LM Studio, etc.). Configuration — ``base_url`` + ``model`` +
``api_key`` — comes from :mod:`config_store` (``config.json`` with
``OBSIDIAN_AI_SKILL_*`` env overrides), the same triple the user sets via
``config.py set ai.*``.

This replaces the former per-vendor modules (deepseek.py / qwen.py / doubao.py),
which hard-coded ``BASE_URL`` and vendor-specific env-var names. There is now
exactly one provider; selection is "configured or not", not "which vendor".
"""

from __future__ import annotations

from typing import List

from ._http import openai_chat_json
from .base import AIProvider
import config_store


class OpenAICompatibleProvider(AIProvider):
    """Single provider driven by the ``ai.*`` config triple.

    Reads config at construction time. If any of base_url/model/api_key is empty,
    construction still succeeds (the router checks :func:`is_ai_configured`
    first and raises ``AIUnavailable``); a later ``_chat_json`` call would raise
    a clear ``AIError`` from the HTTP layer instead.
    """

    name = "openai_compatible"

    def __init__(self) -> None:
        cfg = config_store.get_ai_config()
        self.base_url = cfg["base_url"]
        self.model = cfg["model"]
        self.api_key = cfg["api_key"]

    def _chat_json(self, messages: List[dict], schema_hint: str = "") -> dict:
        return openai_chat_json(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            messages=messages,
        )
