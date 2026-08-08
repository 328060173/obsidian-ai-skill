"""Physical backup snapshots for the transactional executor.

Layer 4. On every mutating operation, ``snapshot()`` copies each target file (preserving
its vault-relative path) under ``.obsidian-ai/backups/<op_id>/`` and writes a ``meta.json``
describing the snapshot. ``restore()`` (used by ``rollback.py``) copies them back.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from pathlib import Path

import vault
from util import ensure_dir, sha256_file


def backup_root_for(op_id: str) -> Path:
    return vault.backups_dir() / op_id


def snapshot(op_id: str, target_files: Iterable[Path]) -> Path:
    """Snapshot every existing target file into ``backups/<op_id>/``.

    Files that do not yet exist (CREATE case) are recorded in ``meta.json`` with
    ``before_hash: null`` and ``existed: false`` so rollback knows to delete them.
    Returns the backup directory.
    """
    bdir = ensure_dir(backup_root_for(op_id))
    entries: list[dict] = []
    for fpath in target_files:
        fpath = Path(fpath).resolve(strict=False)
        rel = vault.relative_to_vault(fpath)
        dest = bdir / rel
        if fpath.exists():
            ensure_dir(dest.parent)
            shutil.copy2(fpath, dest)
            entries.append(
                {
                    "rel": rel,
                    "existed": True,
                    "before_hash": sha256_file(fpath),
                }
            )
        else:
            entries.append({"rel": rel, "existed": False, "before_hash": None})
    meta = {
        "operation_id": op_id,
        "entries": entries,
    }
    (bdir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    return bdir


def load_meta(op_id: str) -> dict:
    meta_path = backup_root_for(op_id) / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"No backup snapshot for operation {op_id}.")
    return json.loads(meta_path.read_text())


def restore(op_id: str) -> list[dict]:
    """Restore all files from a backup snapshot. Returns the meta entries restored.

    For entries with ``existed: false`` (CREATE), the current file is deleted if present.
    """
    meta = load_meta(op_id)
    bdir = backup_root_for(op_id)
    restored: list[dict] = []
    for entry in meta["entries"]:
        rel = entry["rel"]
        dest = vault.vault_root() / rel
        src = bdir / rel
        if entry["existed"]:
            # restore the snapshot
            ensure_dir(dest.parent)
            shutil.copy2(src, dest)
        else:
            # the file was created by the op; remove it to roll back
            if dest.exists():
                dest.unlink()
        restored.append(entry)
    return restored
