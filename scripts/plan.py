"""Stage 2 — merge decision + patch generation (driver).

Takes new content and the candidate notes (from ``analyze.py``) and asks the AI provider
to choose an action and emit a decision JSON (CREATE/APPEND/UPDATE/MERGE/NO_CHANGE/MOVE/
DELETE/RENAME + patch fields). Prints the decision JSON for the Policy layer to evaluate.

If no AI provider is configured, prints a degradation message and exits non-zero.

CLI::

    python3 scripts/plan.py --content-file new.md --candidates-file cand.json
    python3 scripts/plan.py --content "..." --candidates '<json>'
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ai import router  # noqa: E402
from ai.base import AIError, AIUnavailable  # noqa: E402
from util import decode_escapes  # noqa: E402


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(prog="plan.py", description="Stage 2: decision + patch")
    parser.add_argument("--content", default=None, help="new content as a string")
    parser.add_argument("--content-file", default=None, help="file with new content")
    parser.add_argument("--candidates", default=None, help="inline candidates JSON")
    parser.add_argument("--candidates-file", default=None, help="file with candidates JSON")
    args = parser.parse_args(argv)

    if args.content_file:
        # byte-exact path: file content is written verbatim, NO escape decoding
        content = Path(args.content_file).read_text(encoding="utf-8")
    elif args.content is not None:
        # inline --content: shell single/double quotes leave \n literal, so decode
        # the common C-style escapes here so multiline markdown survives intact.
        content = decode_escapes(args.content)
    else:
        content = sys.stdin.read()  # fallback: byte-exact, NO decoding

    if args.candidates_file:
        candidates = json.loads(Path(args.candidates_file).read_text(encoding="utf-8"))
    elif args.candidates:
        candidates = json.loads(args.candidates)
    else:
        candidates = []

    try:
        provider = router.get_provider()
    except AIUnavailable as e:
        print(json.dumps({"error": "ai_unavailable", "message": str(e)}, ensure_ascii=False))
        return 7

    # P2-1: catch AI-layer failures and emit a clean JSON error + exit code.
    try:
        decision = provider.plan(content, candidates)
    except AIError as e:
        print(json.dumps({"error": "ai_error", "message": str(e)}, ensure_ascii=False))
        return 8
    print(json.dumps(decision, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
