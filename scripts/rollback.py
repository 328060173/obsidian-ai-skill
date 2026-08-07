"""Transaction rollback — precise reverse recovery by operation_id.

Layer 4. Usage::

    python3 scripts/rollback.py <operation_id> [--force]

Loads the history record for ``op_id``, restores every target file from its backup
snapshot (or deletes it, for files that were CREATED by the op), re-verifies hashes,
and records a new history entry describing the rollback.

Safety: if a target's *current* hash no longer equals the operation's ``after_hash``,
the vault has drifted since the op and rollback is refused unless ``--force`` is given
(force restores anyway, potentially clobbering later edits — explicit human override).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List

import backup
import history
import vault
from util import gen_operation_id, sha256_file


class RollbackError(Exception):
    pass


def rollback(op_id: str, force: bool = False) -> dict:
    rec = history.load(op_id)
    targets: List[str] = rec.get("target_files", [])
    after_hashes = rec.get("after_hash", [])
    before_hashes = rec.get("before_hash", [])

    # Drift check: each target's current hash should match after_hash.
    drifted = []
    for t, ah in zip(targets, after_hashes):
        p = Path(t)
        now = sha256_file(p) if p.exists() else None
        if now != ah:
            drifted.append({"path": t, "after_hash": ah, "current_hash": now})
    if drifted and not force:
        raise RollbackError(
            "Vault has drifted since the operation; refusing to roll back. Drifted files: "
            + json_dumps(drifted)
            + " Re-run with --force to override (may clobber later edits)."
        )

    # Restore from backup snapshot.
    restored = backup.restore(op_id)

    # Record a rollback transaction.
    rb_id = gen_operation_id()
    after_rb = []
    for t in targets:
        p = Path(t)
        after_rb.append(sha256_file(p) if p.exists() else None)
    history.record(
        op_id=rb_id,
        action="ROLLBACK",
        target_files=targets,
        before_hash=after_hashes,  # state just before rollback == op's after state
        after_hash=after_rb,       # state after rollback == op's before state
        status="completed" if not drifted else "completed_forced",
        extra={"rolled_back_op": op_id, "drift": drifted},
    )
    return {
        "rollback_operation_id": rb_id,
        "rolled_back_op": op_id,
        "restored_files": [e["rel"] for e in restored],
        "drift": drifted,
        "forced": bool(drifted) and force,
    }


def json_dumps(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False)


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(prog="rollback.py", description="Roll back an operation")
    parser.add_argument("operation_id")
    parser.add_argument("--force", action="store_true", help="restore even if the vault drifted")
    args = parser.parse_args(argv)
    try:
        result = rollback(args.operation_id, force=args.force)
    except RollbackError as e:
        sys.stderr.write(f"ROLLBACK REFUSED: {e}\n")
        return 2
    print(json_dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
