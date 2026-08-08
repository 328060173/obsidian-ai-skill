"""Stage 1 — intent analysis + candidate retrieval (driver).

Orchestrates Layer 2 (AI ``analyze``) and a Layer-4 vault search. Given the user's
natural-language input, it:

  1. Asks the AI provider for ``{keywords, topics, tags, search_queries}``.
  2. Runs each ``search_query`` against the vault (filename + content) and collects the
     Top N candidate notes (deduped, ranked).
  3. Prints a JSON object with the analysis and the candidate notes (path + body).

If no AI provider is configured, prints a degradation message and exits non-zero so the
caller can fall back to basic CRUD.

CLI::

    python3 scripts/analyze.py "user's natural language request" [--top 5]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# allow running as a script from scripts/ dir
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import execute  # noqa: E402
import vault  # noqa: E402
from ai import router  # noqa: E402
from ai.base import AIError, AIUnavailable  # noqa: E402
from util import read_text_preserve  # noqa: E402


def gather_candidates(search_queries: list, top: int) -> list:
    """Run every search query, merge results, dedupe by path, keep Top N with bodies."""
    scored: "dict[str, dict]" = {}
    for q in search_queries:
        if not q:
            continue
        for hit in execute.cmd_search(q, top=top * 2):
            path = hit["path"]
            if path not in scored or hit["score"] > scored[path]["score"]:
                scored[path] = hit
    ranked = sorted(scored.values(), key=lambda r: r["score"], reverse=True)[:top]
    # attach body
    out = []
    for r in ranked:
        p = vault.vault_root() / r["path"]
        try:
            body = read_text_preserve(p)  # P2-3: preserve line endings
        except Exception:
            body = ""
        out.append({"path": r["path"], "score": r["score"], "body": body})
    return out


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(prog="analyze.py", description="Stage 1: analyze + retrieve")
    parser.add_argument("user_input")
    parser.add_argument("--top", type=int, default=5, help="max candidate notes")
    args = parser.parse_args(argv)

    try:
        provider = router.get_provider()
    except AIUnavailable as e:
        print(json.dumps({"error": "ai_unavailable", "message": str(e)}, ensure_ascii=False))
        return 7

    # P2-1: catch AI-layer failures (HTTP 500/429, timeout, non-JSON, bad shape,
    # schema violation) and emit a clean JSON error + exit code instead of a raw
    # traceback. Only AIUnavailable (no provider) is a distinct degradation case.
    try:
        analysis = provider.analyze(args.user_input)
    except AIError as e:
        print(json.dumps({"error": "ai_error", "message": str(e)}, ensure_ascii=False))
        return 8
    candidates = gather_candidates(analysis.get("search_queries", []), args.top)
    print(
        json.dumps(
            {
                "analysis": analysis,
                "candidates": candidates,
                "provider": provider.name,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
