"""AI Provider base class — Layer 2 (pure computation, never touches the vault).

Every concrete provider implements ``_chat_json(messages)`` (an OpenAI-compatible
chat-completions call returning a parsed JSON object). The base class supplies the two
public methods the skill uses:

  * ``analyze(user_input)``  — Stage 1: extract keywords/topics/tags/search_queries.
  * ``plan(content, candidates)`` — Stage 2: choose an action and emit a decision JSON.

Both methods validate the model's output against a JSON schema and raise
``AIOutputError`` on violation. **This module never imports os/open/pathlib/shutil** —
the AI layer is forbidden from touching the vault (no note read/write). The concrete
provider (``openai_compatible.py``) reads only the config triple (base_url/model/
api_key) from :mod:`config_store` — config I/O, not vault I/O.
"""

from __future__ import annotations

import json
from typing import Any

# Allowed actions (kept in sync with execute.ACTIONS and policy.RULES).
ACTIONS = {"CREATE", "APPEND", "UPDATE", "MERGE", "NO_CHANGE", "MOVE", "DELETE", "RENAME"}


class AIError(Exception):
    """Generic AI-layer error (HTTP, auth, parse)."""


class AIOutputError(AIError):
    """The model returned JSON that fails schema validation."""


class AIUnavailable(AIError):
    """No provider configured (degradation mode)."""


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #
ANALYZE_SYSTEM = (
    "You are an Obsidian knowledge-base analysis engine. From the user's natural-language "
    "request, extract structured retrieval signals. Return STRICT JSON only with keys: "
    "keywords (array of strings), topics (array of strings), tags (array of strings, no '#'), "
    "search_queries (array of strings, each a phrase likely to appear in relevant notes). "
    "Do not include any text outside the JSON object."
)

PLAN_SYSTEM = (
    "You are an Obsidian knowledge-base merge planner. Given new content and candidate notes, "
    "decide the single best action and emit a decision as STRICT JSON. Allowed actions: "
    "CREATE, APPEND, UPDATE, MERGE, NO_CHANGE, MOVE, DELETE, RENAME. "
    "Schema:\n"
    "  action: string (one of the allowed actions)\n"
    "  target: vault-relative path of the primary note (string)\n"
    "  content: full note body or patch text for CREATE/APPEND/UPDATE (string)\n"
    "  destination: for MOVE (string)\n"
    "  new_name: for RENAME (string)\n"
    "  absorbed / survivor: for MERGE (strings)\n"
    "  summary, change_summary, tags (array), outline (array): metadata for the note\n"
    "  requires_confirmation: boolean — NOTE: this field is advisory only and will be "
    "IGNORED by the Policy layer, which decides confirmation solely from the action.\n"
    "Prefer NO_CHANGE when the content is already well-represented. Return ONLY the JSON object."
)


# --------------------------------------------------------------------------- #
# Base class
# --------------------------------------------------------------------------- #
class AIProvider:
    """Abstract base. Subclasses implement ``_chat_json``."""

    name = "base"

    def _chat_json(self, messages: list[dict], schema_hint: str = "") -> dict:
        raise NotImplementedError

    # ---- public API ---- #
    def analyze(self, user_input: str) -> dict:
        messages = [
            {"role": "system", "content": ANALYZE_SYSTEM},
            {"role": "user", "content": user_input},
        ]
        data = self._chat_json(messages)
        _validate_analyze(data)
        return data

    def plan(self, content: str, candidates: list[dict]) -> dict:
        cand_blob = json.dumps(candidates, ensure_ascii=False, indent=2)
        messages = [
            {"role": "system", "content": PLAN_SYSTEM},
            {
                "role": "user",
                "content": f"NEW CONTENT:\n{content}\n\nCANDIDATE NOTES (path + body):\n{cand_blob}",
            },
        ]
        data = self._chat_json(messages)
        _validate_plan(data)
        return data


# --------------------------------------------------------------------------- #
# Schema validation
# --------------------------------------------------------------------------- #
def _as_list(x) -> list:
    if isinstance(x, list):
        return x
    if x is None:
        return []
    return [x]


def _validate_analyze(data: Any) -> None:
    if not isinstance(data, dict):
        raise AIOutputError("analyze output is not a JSON object.")
    for key in ("keywords", "topics", "tags", "search_queries"):
        if key not in data:
            raise AIOutputError(f"analyze output missing key '{key}'.")
        data[key] = _as_list(data[key])
        if not all(isinstance(v, str) for v in data[key]):
            raise AIOutputError(f"analyze key '{key}' must be an array of strings.")


def _validate_plan(data: Any) -> None:
    if not isinstance(data, dict):
        raise AIOutputError("plan output is not a JSON object.")
    action = str(data.get("action", "")).upper()
    if action not in ACTIONS:
        raise AIOutputError(
            f"plan action '{action}' not in allowed set {sorted(ACTIONS)}."
        )
    if action not in ("NO_CHANGE",):
        if not data.get("target"):
            raise AIOutputError(f"action {action} requires a non-empty 'target'.")
    # Normalize action to uppercase.
    data["action"] = action
    # P0-1 (round 2): strip attestation fields the AI must never carry. These are
    # Layer-1-only attestations (set by the Agent AFTER real user consent); if the
    # model emits them they are untrusted self-signatures that would bypass the
    # confirmation gate. Removing them here is the choke point: every AI decision
    # flows through plan.py, so the AI can never arm a high-risk action on its own.
    # P3-9 (round 6): case-insensitive — also catch disguised variants like
    # ``Confirmed`` / ``CONFIRMED`` so defense-in-depth does not rely solely on
    # execute.py's gate matching the exact lowercase key.
    _ATTESTATION_KEYS = {"confirmed", "overwrite_confirmed", "requires_confirmation"}
    for k in [k for k in list(data.keys()) if k.lower() in _ATTESTATION_KEYS]:
        data.pop(k, None)
