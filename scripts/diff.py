"""Diff display tool — renders a unified diff for the Agent to show the user.

Display-only: it never writes to the vault. Given a target note and a proposed new body
(or a decision JSON containing ``content``), it prints a unified diff between the current
file and the proposed content, so the user can review exactly what will change before
confirming.

CLI::

    python3 scripts/diff.py <target> --content "new body"
    python3 scripts/diff.py <target> --content-file new.md
    python3 scripts/diff.py --decision-file decision.json
"""

from __future__ import annotations

import argparse
import difflib
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frontmatter as fm  # noqa: E402
import vault  # noqa: E402
from util import decode_escapes, read_text_preserve  # noqa: E402


def _current_lines(target: str) -> list:
    p = vault.resolve(target)
    if not p.exists():
        return []
    # P2-3: preserve original line endings so CRLF notes diff faithfully
    return read_text_preserve(p).splitlines(keepends=True)


def _proposed_lines(content: str) -> list:
    # mirror what execute would write (frontmatter-ensured) so the diff is faithful
    return fm.ensure_frontmatter(content, fm.build_frontmatter()).splitlines(keepends=True)


def render_diff(target: str, proposed: str) -> str:
    cur = _current_lines(target)
    new = _proposed_lines(proposed)
    return "".join(
        difflib.unified_diff(
            cur,
            new,
            fromfile=f"{target} (current)",
            tofile=f"{target} (proposed)",
            lineterm="",
        )
    )


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(prog="diff.py", description="Show a proposed change as a diff")
    parser.add_argument("target", nargs="?", default=None)
    parser.add_argument("--content", default=None)
    parser.add_argument("--content-file", default=None)
    parser.add_argument("--decision-file", default=None)
    parser.add_argument("--decision", default=None, help="inline decision JSON")
    args = parser.parse_args(argv)

    import json

    if args.decision_file:
        decision = json.loads(Path(args.decision_file).read_text(encoding="utf-8"))
    elif args.decision:
        decision = json.loads(args.decision)
    else:
        decision = None

    if decision is not None:
        target = decision.get("target") or decision.get("path")
        proposed = decision.get("content") or decision.get("patch") or ""
    else:
        if not args.target:
            parser.error("target is required (or pass --decision-file).")
        target = args.target
        if args.content_file:
            # byte-exact, no escape decoding (mirrors execute.py --content-file)
            proposed = read_text_preserve(args.content_file)
        else:
            # P2-6: decode \n/\t/\r so the diff matches what execute would write
            # from the same inline --content string (otherwise the diff shows
            # literal \n while the note gets real newlines).
            proposed = decode_escapes(args.content or "")

    sys.stdout.write(render_diff(target, proposed))
    if not render_diff(target, proposed).endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
