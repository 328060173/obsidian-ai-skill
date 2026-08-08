#!/usr/bin/env python3
"""Configuration management CLI for the obsidian-ai-skill.

This is the user-facing config tool. The Agent drives it during conversation
(``config.py set ...``) so the user never edits shell files by hand. It reads
and writes ``config.json`` via :mod:`config_store`, with ``OBSIDIAN_AI_SKILL_*``
env vars acting as overrides (shown in ``show`` output, never written back).

Subcommands::

    config.py show                          # print current config (api_key masked)
    config.py get <dotted.key>              # print one value (api_key masked if ai.api_key)
    config.py set vault_path <path>
    config.py set ai.base_url <url>
    config.py set ai.model <name>
    config.py set ai.api_key <key>          # stored verbatim, never echoed
    config.py test                          # minimal live request to verify AI config

Exit codes: 0 success, 2 usage error, 7 AI not configured (for ``test``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List

# allow running as a script from scripts/ dir
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config_store  # noqa: E402

# Keys that are secrets and must be masked in any echo.
_SECRET_KEYS = {"ai.api_key"}


# --------------------------------------------------------------------------- #
# Subcommands
# --------------------------------------------------------------------------- #
def _mask_secrets(cfg: dict) -> dict:
    """Return a deep copy of cfg with any secret (ai.api_key) masked (P1-3).

    Ensures `config.py show` never prints a plaintext API key, including in the
    'Raw config.json on disk' dump which previously echoed the file verbatim.
    """
    import copy
    safe = copy.deepcopy(cfg)
    ai = safe.get("ai")
    if isinstance(ai, dict) and "api_key" in ai:
        ai["api_key"] = config_store.mask(str(ai.get("api_key") or ""))
    return safe


def cmd_show(_args) -> int:
    cfg = config_store.load_raw_config()
    ai = config_store.get_ai_config()  # env-merged
    print("config.json:", config_store.CONFIG_PATH)
    print()
    # vault
    if config_store.is_vault_configured():
        vp = config_store.get_vault_path()
    else:
        vp = "(unset)"
    print(f"  vault_path      = {vp}    [source: {config_store.field_source('vault_path')}]")
    # ai
    print(f"  ai.base_url     = {ai['base_url'] or '(unset)'}    [source: {config_store.field_source('ai.base_url')}]")
    print(f"  ai.model        = {ai['model'] or '(unset)'}    [source: {config_store.field_source('ai.model')}]")
    print(f"  ai.api_key      = {config_store.mask(ai['api_key'])}    [source: {config_store.field_source('ai.api_key')}]")
    print()
    print("Vault configured:", "YES" if config_store.is_vault_configured() else "NO — STOP and ask the user for the vault path before any note operation")
    print("AI configured:   ", "YES" if config_store.is_ai_configured() else "NO (smart two-stage flow unavailable — run `config.py set ai.*`)")
    print()
    # P1-3: mask secrets in the raw dump so the plaintext api_key is never echoed.
    print("Raw config.json on disk (secrets masked):")
    print(json.dumps(_mask_secrets(cfg), ensure_ascii=False, indent=2) if cfg else "{}")
    return 0


def cmd_get(args) -> int:
    key = args.key
    if key == "vault_path":
        val = config_store.get_vault_path()
    elif key.startswith("ai."):
        val = config_store.get_ai_field(key.split(".", 1)[1])
    else:
        print(f"error: unknown key '{key}'. Use vault_path or ai.<field>.", file=sys.stderr)
        return 2
    if key in _SECRET_KEYS:
        print(config_store.mask(val))
    else:
        print(val)
    return 0


def cmd_set(args) -> int:
    key = args.key
    value = args.value
    # Validate known keys to catch typos early.
    allowed = {"vault_path", "ai.base_url", "ai.model", "ai.api_key"}
    if key not in allowed:
        print(f"error: unknown key '{key}'. Allowed: {sorted(allowed)}", file=sys.stderr)
        return 2
    if key == "vault_path":
        # expand ~ so the stored value is portable / already resolved
        value = os.path.expanduser(value)
    config_store.set_dotted(key, value)
    # Confirm without echoing the secret verbatim.
    if key in _SECRET_KEYS:
        print(f"set {key} = {config_store.mask(value)}    (saved to {config_store.CONFIG_PATH})")
    else:
        print(f"set {key} = {value}    (saved to {config_store.CONFIG_PATH})")
    return 0


def cmd_test(_args) -> int:
    """Send a minimal chat request to verify AI connectivity + auth + model."""
    if not config_store.is_ai_configured():
        print("error: AI not fully configured. Run `config.py show` and set any "
              "missing field via `config.py set ai.base_url|ai.model|ai.api_key`.",
              file=sys.stderr)
        return 7
    ai = config_store.get_ai_config()
    print(f"Testing AI provider:")
    print(f"  base_url = {ai['base_url']}")
    print(f"  model    = {ai['model']}")
    print(f"  api_key  = {config_store.mask(ai['api_key'])}")
    print()

    # Minimal request: ask the model to return a tiny JSON object. This exercises
    # connectivity, auth, and that the model name is accepted by the endpoint.
    messages = [
        {"role": "system", "content": "Return STRICT JSON: {\"ok\": true}"},
        {"role": "user", "content": "ping"},
    ]
    try:
        # Import lazily so `show`/`set` don't pay for AI-layer import cost.
        # Load the ai package as a proper module so _http's relative imports resolve.
        import importlib
        _here = os.path.dirname(os.path.abspath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        http_mod = importlib.import_module("ai._http")
        openai_chat_json = http_mod.openai_chat_json
    except Exception as e:
        print(f"error: failed to load HTTP client: {e}", file=sys.stderr)
        return 2

    try:
        result = openai_chat_json(
            base_url=ai["base_url"],
            api_key=ai["api_key"],
            model=ai["model"],
            messages=messages,
            timeout=30.0,
        )
    except Exception as e:
        print(f"FAIL: request raised — {type(e).__name__}: {e}", file=sys.stderr)
        print("\nTroubleshooting:")
        print("  - HTTP 401/403 → api_key wrong or lacks permission for this model")
        print("  - HTTP 402      → account has insufficient balance / quota — top up at the provider")
        print("  - HTTP 404      → base_url path wrong, or model name not found at this endpoint")
        print("  - timeout/URL   → base_url unreachable from this machine, or not OpenAI-compatible")
        print("  - SSL CERTIFICATE_VERIFY_FAILED → an HTTPS proxy is intercepting; the skill loads")
        print("    the system keychain + certifi, but if it still fails check your proxy's CA")
        return 2

    print(f"OK: model responded with valid JSON: {json.dumps(result, ensure_ascii=False)}")
    print("\nSmart two-stage flow (analyze.py / plan.py) is ready to use.")
    return 0


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="config.py",
        description="Manage obsidian-ai-skill config (config.json + env overrides).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("show", help="print current configuration (secrets masked)")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("get", help="print one config value (secrets masked)")
    sp.add_argument("key", help="dotted key, e.g. vault_path or ai.model")
    sp.set_defaults(func=cmd_get)

    sp = sub.add_parser("set", help="set one config value in config.json")
    sp.add_argument("key", help="one of: vault_path, ai.base_url, ai.model, ai.api_key")
    sp.add_argument("value", help="the value to store")
    sp.set_defaults(func=cmd_set)

    sp = sub.add_parser("test", help="send a minimal request to verify the AI config works")
    sp.set_defaults(func=cmd_test)
    return p


def main(argv: "List[str] | None" = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
