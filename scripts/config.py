#!/usr/bin/env python3
"""Configuration management CLI for the obsidian-ai-skill.

This skill has NO built-in LLM — the host agent (Claude Code / Codex / Cursor /
千问办公 …) IS the LLM and does all analysis/decision-making itself. So the only
config that matters is ``vault_path``. ``ai.*`` fields in config.json are
ignored (kept only for backward compatibility with older configs).

Subcommands::

    config.py show                          # print vault_path + source
    config.py get vault_path                # print the vault path
    config.py set vault_path <path>         # set the vault path

Exit codes: 0 success, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# allow running as a script from scripts/ dir
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config_store  # noqa: E402


# --------------------------------------------------------------------------- #
# Subcommands
# --------------------------------------------------------------------------- #
def cmd_show(_args) -> int:
    cfg = config_store.load_raw_config()
    print("config.json:", config_store.CONFIG_PATH)
    print()
    if config_store.is_vault_configured():
        vp = config_store.get_vault_path()
    else:
        vp = "(unset)"
    print(f"  vault_path      = {vp}    [source: {config_store.field_source('vault_path')}]")
    print()
    print("Vault configured:", "YES" if config_store.is_vault_configured() else
          "NO — STOP and ask the user for the vault path before any note operation")
    print()
    # Raw dump (no secrets to mask now — no api_key is used — but keep it for
    # transparency so the user can see what's in config.json).
    print("Raw config.json on disk:")
    print(json.dumps(cfg, ensure_ascii=False, indent=2) if cfg else "{}")
    return 0


def cmd_get(args) -> int:
    if args.key == "vault_path":
        print(config_store.get_vault_path())
        return 0
    print(f"error: unknown key '{args.key}'. Only 'vault_path' is used "
          f"(this skill has no built-in LLM; the host agent does all analysis).",
          file=sys.stderr)
    return 2


def cmd_set(args) -> int:
    if args.key != "vault_path":
        print(f"error: unknown key '{args.key}'. Only 'vault_path' is used "
              f"(this skill has no built-in LLM; the host agent does all analysis).",
              file=sys.stderr)
        return 2
    value = os.path.expanduser(args.value)  # expand ~ so stored value is portable
    config_store.set_dotted("vault_path", value)
    print(f"set vault_path = {value}    (saved to {config_store.CONFIG_PATH})")
    return 0


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="config.py",
        description="Manage obsidian-ai-skill config. Only vault_path matters "
                    "(no built-in LLM — the host agent does all analysis).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("show", help="print current configuration")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("get", help="print one config value")
    sp.add_argument("key", help="vault_path")
    sp.set_defaults(func=cmd_get)

    sp = sub.add_parser("set", help="set one config value in config.json")
    sp.add_argument("key", help="vault_path")
    sp.add_argument("value", help="the value to store")
    sp.set_defaults(func=cmd_set)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
