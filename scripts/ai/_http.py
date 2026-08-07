"""Shared OpenAI-compatible chat-completions HTTP client (stdlib only).

Any OpenAI-compatible endpoint (DeepSeek, Qwen DashScope, Doubao Ark, OpenAI, local
Ollama, …) exposes a ``/chat/completions`` endpoint with ``response_format={"type":
"json_object"}``. This module centralizes the request so the single provider is a
thin wrapper.

SSL note: on macOS behind an HTTPS proxy (Clash, Charles, corporate MITM), Python's
``urllib`` default context does not read the system keychain and rejects the proxy's
interpolated certificate. We build an :class:`~ssl.SSLContext` that loads both the
system trust store (``load_default_certs``) and, if available, ``certifi``'s bundle,
so requests succeed in those environments without disabling verification.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request
from typing import Any, Dict, List

from .base import AIError, AIOutputError


def _build_ssl_context() -> "ssl.SSLContext":
    """Build an SSL context that trusts the system keychain + certifi.

    Verification stays ON. Falls back to the stdlib default if both load steps
    fail (better to fail loudly than to silently disable verification).
    """
    ctx = ssl.create_default_context()
    try:
        ctx.load_default_certs()  # system trust store (macOS keychain, etc.)
    except Exception:
        pass
    try:
        import certifi  # type: ignore
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


_SSL_CONTEXT = _build_ssl_context()


def openai_chat_json(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: List[dict],
    extra_headers: "Dict[str, str] | None" = None,
    timeout: float = 60.0,
) -> dict:
    """Call an OpenAI-compatible chat-completions endpoint and return parsed JSON.

    Forces ``response_format={"type": "json_object"}``. Raises ``AIError`` on HTTP/transport
    failure and ``AIOutputError`` when the response cannot be parsed to a JSON object.
    """
    if not api_key:
        raise AIError(f"No API key configured for {base_url}.")

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Bearer {api_key}",
    }
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(base_url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CONTEXT) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise AIError(f"HTTP {e.code} from {base_url}: {detail}") from e
    except urllib.error.URLError as e:
        raise AIError(f"Network error calling {base_url}: {e.reason}") from e

    try:
        resp_json = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AIError(f"Non-JSON response from {base_url}: {raw[:300]}") from e

    # OpenAI shape: choices[0].message.content
    try:
        content = resp_json["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AIError(f"Unexpected response shape from {base_url}: {raw[:300]}")

    if isinstance(content, dict):
        return content  # some providers return parsed JSON directly
    if not isinstance(content, str):
        raise AIOutputError(f"Model content is not a string: {type(content).__name__}")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        raise AIOutputError(
            f"Model did not return valid JSON. Parse error: {e}. "
            f"Content head: {content[:200]}"
        ) from e
    if not isinstance(parsed, dict):
        raise AIOutputError("Model JSON is not an object.")
    return parsed


def env_or(name: str, default: str) -> str:
    return os.environ.get(name) or default
