"""Provider router — returns the configured AI provider. Layer 2.

There is now a single provider, :class:`OpenAICompatibleProvider`, driven by the
``ai.base_url`` / ``ai.model`` / ``ai.api_key`` triple in ``config.json`` (with
``OBSIDIAN_AI_SKILL_AI_*`` env overrides). Selection is "configured or not":

  * All three fields set → returns the provider.
  * Any field missing → raises :class:`AIUnavailable` so callers (analyze.py /
    plan.py) degrade to the no-AI CRUD path and tell the user smart-merge is off.

This module imports the provider lazily and adds the ``scripts/`` dir to
``sys.path`` so the provider can import :mod:`config_store` whether it is loaded
as ``ai.router`` or ``router``.
"""

from __future__ import annotations

import os
import sys

# Ensure scripts/ is importable so `import config_store` works from this
# submodule regardless of how the caller set sys.path.
_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import config_store  # noqa: E402

from .base import AIUnavailable  # noqa: E402


def available_providers() -> list:
    return ["openai_compatible"]


def get_provider():
    """Return the configured :class:`OpenAICompatibleProvider`.

    Raises :class:`AIUnavailable` if any of base_url/model/api_key is unset.
    """
    if not config_store.is_ai_configured():
        missing = [k for k, v in config_store.get_ai_config().items() if not v]
        raise AIUnavailable(
            "AI provider is not fully configured (missing: "
            + ", ".join(missing)
            + "). Smart two-stage analysis is unavailable. You can still use "
            "basic read/search/create/append/update/delete via execute.py. "
            "Fix with: python3 scripts/config.py set ai.base_url <url> && "
            "python3 scripts/config.py set ai.model <name> && "
            "python3 scripts/config.py set ai.api_key <key> && "
            "python3 scripts/config.py test"
        )
    # Lazy import so `available_providers()` and non-AI paths don't require it.
    from .openai_compatible import OpenAICompatibleProvider
    return OpenAICompatibleProvider()
