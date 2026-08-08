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
import shutil
import sys
from pathlib import Path
from typing import List

import backup
import history
import vault
from util import ensure_dir, gen_operation_id, sha256_file


class RollbackError(Exception):
    pass


def _restore_one(bdir: Path, dest: Path) -> None:
    """Restore a single file from its backup snapshot (bdir/<vault-rel>) to dest."""
    rel = vault.relative_to_vault(dest)
    src_backup = bdir / rel
    if not src_backup.exists():
        raise RollbackError(f"Backup snapshot missing for '{rel}' (op backup incomplete).")
    ensure_dir(dest.parent)
    shutil.copy2(src_backup, dest)


def _rollback_move_rename(rec: dict, op_id: str, force: bool) -> dict:
    """Precise reverse recovery for MOVE/RENAME (P1-1).

    The op's history records target_files = [dst] + backlinks (post-op locations)
    and extra = {src, dst, dst_existed, backlink_files}. To reverse:
      1. drift-check dst + backlinks (current hash == recorded after_hash);
      2. restore src from its backup snapshot (src's original content);
      3. if dst pre-existed, restore dst's original content; else delete dst
         (it was created by the move);
      4. restore backlink files from their snapshots (reverses [[new]]→[[old]]).

    No orphan files remain. Does not rely on --force for correct recovery.
    """
    extra = rec.get("extra") or {}
    src = Path(extra["src"])
    dst = Path(extra["dst"])
    dst_existed = extra.get("dst_existed", False)
    bl_files = [Path(p) for p in extra.get("backlink_files", [])]

    # Drift check on post-op locations: dst + backlinks.
    targets = rec.get("target_files", [])
    after_hashes = rec.get("after_hash", [])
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

    bdir = backup.backup_root_for(op_id)

    # 1. restore src (original content) from backup
    _restore_one(bdir, src)
    # 2. dst: restore original if it pre-existed, else remove the moved copy
    if dst_existed:
        _restore_one(bdir, dst)
    else:
        if dst.exists():
            dst.unlink()
    # 3. restore backlink files (reverses the [[old]]→[[new]] rewrite)
    for bl in bl_files:
        _restore_one(bdir, bl)

    rb_id = gen_operation_id()
    rb_targets = [src] + ([dst] if dst_existed else []) + bl_files
    after_rb = [sha256_file(p) if p.exists() else None for p in rb_targets]
    history.record(
        op_id=rb_id,
        action="ROLLBACK",
        target_files=[str(p) for p in rb_targets],
        before_hash=after_hashes,
        after_hash=after_rb,
        status="completed" if not drifted else "completed_forced",
        extra={"rolled_back_op": op_id, "drift": drifted},
    )
    restored_rels = [vault.relative_to_vault(p) for p in rb_targets]
    return {
        "rollback_operation_id": rb_id,
        "rolled_back_op": op_id,
        "restored_files": restored_rels,
        "drift": drifted,
        "forced": bool(drifted) and force,
    }


def rollback(op_id: str, force: bool = False) -> dict:
    rec = history.load(op_id)
    action = (rec.get("action") or "").upper()
    # MOVE/RENAME need a precise reverse move (src↔dst), not a generic copy-back.
    if action in ("MOVE", "RENAME"):
        return _rollback_move_rename(rec, op_id, force)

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
    # P2-2: emit clean JSON errors (not tracebacks) for missing history/backup and
    # any other failure. RollbackError (drift) stays a stderr refusal + exit 2 to
    # preserve the existing contract; others go to stdout as JSON.
    try:
        result = rollback(args.operation_id, force=args.force)
    except RollbackError as e:
        sys.stderr.write(f"ROLLBACK REFUSED: {e}\n")
        return 2
    except FileNotFoundError as e:
        print(json_dumps({"error": "not_found", "message": str(e)}))
        return 5
    except Exception as e:  # noqa: BLE001 — last-resort so the CLI never dumps a traceback
        print(json_dumps({"error": "internal_error",
                          "message": f"{type(e).__name__}: {e}"}))
        return 1
    print(json_dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
