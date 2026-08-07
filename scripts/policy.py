"""Policy / Safety layer — the hardcoded permission matrix.

Layer 3. Sits between the AI Analysis layer (which produces a decision JSON) and the
Filesystem Executor. It decides, *solely from the action*, whether an operation may
auto-run, must wait for explicit user confirmation, or is high-risk and requires a
deliberate human-in-the-loop sign-off.

Critical rule: the AI's own ``requires_confirmation`` field is **never trusted**. The
verdict is derived only from ``action``. This is the safety net that prevents a
misbehaving model from auto-running a destructive operation.

CLI::

    python3 scripts/policy.py --decision-file <path>     # or --decision '<json>' or stdin

Prints a verdict JSON: ``{action, requires_confirmation, high_risk, reason, recommendation}``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------- #
# Rule matrix — hardcoded, single source of truth
# --------------------------------------------------------------------------- #
# action -> (requires_confirmation, high_risk, reason)
RULES: "dict[str, tuple[bool, bool, str]]" = {
    "READ":    (False, False, "Read-only operation; auto-execute."),
    "SEARCH":  (False, False, "Search is read-only; auto-execute."),
    "CREATE":  (False, False, "Creating a new note does not overwrite existing data; "
                              "suggest the target path to the user but no forced confirmation."),
    "APPEND":  (True,  False, "Append modifies an existing note; requires explicit user confirmation."),
    "UPDATE":  (True,  False, "Update rewrites an existing note's body; requires explicit user confirmation."),
    "MERGE":   (True,  True,  "HIGH-RISK: merge deletes the absorbed note and rewrites backlinks; "
                              "explicit human-in-the-loop consent required."),
    "MOVE":    (True,  True,  "HIGH-RISK: move relocates a note and may rewrite backlinks; "
                              "explicit human-in-the-loop consent required."),
    "RENAME":  (True,  True,  "HIGH-RISK: rename changes a note's identity and rewrites backlinks; "
                              "explicit human-in-the-loop consent required."),
    "DELETE":  (True,  True,  "HIGH-RISK: deletion is destructive and irreversible without rollback; "
                              "explicit human-in-the-loop consent required."),
    "NO_CHANGE": (False, False, "No mutation proposed; nothing to confirm."),
}


RECOMMENDATIONS = {
    False: "proceed",
    True:  "halt_and_ask_user",
}


class PolicyDecision(dict):
    """Verdict object (a dict subclass for easy JSON serialization)."""


def evaluate(decision: dict) -> PolicyDecision:
    """Evaluate a decision against the hardcoded rule matrix.

    The AI's ``requires_confirmation`` field is intentionally ignored.
    """
    action = (decision.get("action") or "").upper()
    if action not in RULES:
        return PolicyDecision(
            {
                "action": action,
                "requires_confirmation": True,
                "high_risk": True,
                "reason": f"Unknown action '{action}'; treating as high-risk and requiring "
                          f"explicit confirmation.",
                "recommendation": "halt_and_ask_user",
                "ai_requires_confirmation_ignored": decision.get("requires_confirmation"),
            }
        )
    requires, high_risk, reason = RULES[action]
    return PolicyDecision(
        {
            "action": action,
            "requires_confirmation": requires,
            "high_risk": high_risk,
            "reason": reason,
            "recommendation": RECOMMENDATIONS[requires],
            # explicitly note we ignored the AI's self-assessment
            "ai_requires_confirmation_ignored": decision.get("requires_confirmation"),
        }
    )


def needs_user_confirmation(decision: dict) -> bool:
    """Convenience predicate for callers that just want the gate answer."""
    return bool(evaluate(decision)["requires_confirmation"])


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _load_decision(args) -> dict:
    if args.decision_file:
        return json.loads(Path(args.decision_file).read_text(encoding="utf-8"))
    if args.decision:
        return json.loads(args.decision)
    return json.loads(sys.stdin.read())


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(prog="policy.py", description="Permission/safety gate")
    parser.add_argument("--decision-file", default=None)
    parser.add_argument("--decision", default=None, help="inline decision JSON")
    args = parser.parse_args(argv)
    try:
        decision = _load_decision(args)
    except (json.JSONDecodeError, FileNotFoundError) as e:
        print(json.dumps({"error": "bad_input", "message": str(e)}))
        return 6
    print(json.dumps(evaluate(decision), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
