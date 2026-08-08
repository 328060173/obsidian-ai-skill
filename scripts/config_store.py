"""Configuration store — the single source of truth for vault + AI settings.

This module reads and writes ``config.json`` at the skill root, and layers
``OBSIDIAN_AI_SKILL_*`` environment variables on top as overrides (env wins, for
CI / temporary use). It is dependency-free (stdlib only) and is imported by both
Layer 2 (``ai/``) and Layer 4 (``vault.py``, ``execute.py``).

Why a config file instead of env vars alone: the user should not have to edit
``.zshrc`` / ``.bash_profile``. The skill records its own config through the
``config.py`` CLI (which calls :func:`save_config` here). Env vars remain as an
opt-in override, never the primary path.

Schema of ``config.json``::

    {
      "vault_path": "/abs/path/to/vault",
      "ai": {
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-chat",
        "api_key": "sk-..."
      }
    }
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

# Skill root = parent of this file's directory (scripts/).
SKILL_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_ROOT / "config.json"

# Unified env-var prefix. Env overrides config.json values.
ENV_VAULT = "OBSIDIAN_AI_SKILL_VAULT_PATH"
ENV_AI_BASE_URL = "OBSIDIAN_AI_SKILL_AI_BASE_URL"
ENV_AI_MODEL = "OBSIDIAN_AI_SKILL_AI_MODEL"
ENV_AI_API_KEY = "OBSIDIAN_AI_SKILL_AI_API_KEY"

# The vault has an internal fallback used ONLY by vault.py as a last-resort path
# to resolve when callers ignored the unset check. It is NEVER reported as a
# configured value: `field_source('vault_path')` returns "(unset)" until the
# user actually sets one. AI has no fallback at all (unset → degradation mode).
DEFAULT_VAULT = "~/Documents/Obsidian Vault"


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def load_raw_config() -> dict[str, Any]:
    """Return the raw config.json dict (empty if missing or unparseable)."""
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _env(name: str) -> Optional[str]:
    v = os.environ.get(name)
    return v.strip() if v else None


def get_vault_path() -> str:
    """Resolve the vault root path.

    Priority: ``OBSIDIAN_AI_SKILL_VAULT_PATH`` env > ``config.json vault_path`` >
    ``DEFAULT_VAULT``. Expands ``~`` and env vars. Caller (vault.py) resolves
    to an absolute :class:`~pathlib.Path`.

    .. warning::
       The ``DEFAULT_VAULT`` fallback here is a safety net for code paths that
       ignore :func:`is_vault_configured` — it does **not** mean the vault is
       configured. Always gate note operations on :func:`is_vault_configured`
       and on ``field_source('vault_path') != "(unset)"``. Never treat a
       ``source: default`` value as "already configured".
    """
    for src in (_env(ENV_VAULT), load_raw_config().get("vault_path")):
        if src:
            return src
    return DEFAULT_VAULT


def is_vault_configured() -> bool:
    """True iff the user has actually set a vault path (env or config.json).

    The :data:`DEFAULT_VAULT` fallback does NOT count as configured.
    """
    return bool(_env(ENV_VAULT) or load_raw_config().get("vault_path"))


def get_ai_config() -> dict[str, str]:
    """Return the AI provider config as ``{base_url, model, api_key}``.

    .. deprecated::
       This skill no longer has a built-in LLM — the host agent does all
       analysis. These fields are read only for backward compatibility with
       older ``config.json`` files that still carry an ``ai`` block; they are
       ignored by the executor. Kept so old configs don't error on load.
    """
    raw = load_raw_config().get("ai") or {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "base_url": _env(ENV_AI_BASE_URL) or str(raw.get("base_url") or ""),
        "model": _env(ENV_AI_MODEL) or str(raw.get("model") or ""),
        "api_key": _env(ENV_AI_API_KEY) or str(raw.get("api_key") or ""),
    }


def is_ai_configured() -> bool:
    """Deprecated: this skill has no built-in LLM. Always returns False-ish for
    new configs; kept for backward compatibility."""
    cfg = get_ai_config()
    return all(cfg.values())


def get_ai_field(field: str) -> str:
    return get_ai_config().get(field, "")


# --------------------------------------------------------------------------- #
# Write
# --------------------------------------------------------------------------- #
def save_config(cfg: dict[str, Any]) -> None:
    """Atomically write ``cfg`` to config.json (temp file + rename)."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    # Atomic write: create temp file in the same dir, then rename.
    fd, tmp = tempfile.mkstemp(
        prefix=".config.", suffix=".tmp", dir=str(CONFIG_PATH.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, CONFIG_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def set_dotted(key: str, value: str) -> dict[str, Any]:
    """Set a dotted key (e.g. ``ai.base_url`` or ``vault_path``) and save.

    Returns the updated full config dict.
    """
    cfg = load_raw_config()
    parts = key.split(".")
    node = cfg
    for p in parts[:-1]:
        if not isinstance(node.get(p), dict):
            node[p] = {}
        node = node[p]
    node[parts[-1]] = value
    save_config(cfg)
    return cfg


# --------------------------------------------------------------------------- #
# Display helpers
# --------------------------------------------------------------------------- #
def mask(secret: str) -> str:
    """Mask a secret for display: show first 4 and last 4 chars only."""
    if not secret:
        return "(unset)"
    if len(secret) <= 10:
        return "*" * len(secret)
    return f"{secret[:4]}…{secret[-4:]}"


def field_source(field: str) -> str:
    """Return ``'env'`` / ``'config'`` / ``'default'`` for a logical field.

    ``field`` is one of: ``vault_path``, ``ai.base_url``, ``ai.model``,
    ``ai.api_key``.
    """
    env_map = {
        "vault_path": ENV_VAULT,
        "ai.base_url": ENV_AI_BASE_URL,
        "ai.model": ENV_AI_MODEL,
        "ai.api_key": ENV_AI_API_KEY,
    }
    env_name = env_map.get(field)
    if env_name and _env(env_name):
        return "env"
    if field == "vault_path":
        if load_raw_config().get("vault_path"):
            return "config"
        # NOT "default" — an unset vault must read as unset so the pre-flight
        # rule trips. The DEFAULT_VAULT fallback is only a runtime safety net.
        return "(unset)"
    raw = load_raw_config().get("ai") or {}
    if isinstance(raw, dict) and raw.get(field.split(".", 1)[1]):
        return "config"
    return "(unset)"
