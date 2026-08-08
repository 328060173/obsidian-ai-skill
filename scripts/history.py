"""Transaction log for the executor.

Layer 4. Writes one JSON record per operation to ``.obsidian-ai/history/<op_id>.json``
with the fields: ``operation_id, timestamp, action, target_files, before_hash,
after_hash, status``. Also supports appending rollback/audit entries.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Union

import vault
from util import ensure_dir


def history_path(op_id: str) -> Path:
    return vault.history_dir() / f"{op_id}.json"


def record(
    *,
    op_id: str,
    action: str,
    target_files: Iterable[Union[str, Path]],
    before_hash: str | None | list,
    after_hash: str | None | list,
    status: str,
    extra: dict[str, Any] | None = None,
) -> dict:
    """Write (or merge into) the history record for ``op_id``.

    ``target_files``/``before_hash``/``after_hash`` may be single values or lists for
    multi-file ops; they are normalized to lists.
    """
    ensure_dir(vault.history_dir())

    def _as_list(x):
        if isinstance(x, (list, tuple)):
            return list(x)
        return [x]

    target_list = [str(p) for p in _as_list(target_files)]
    record_dict = {
        "operation_id": op_id,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        "action": action,
        "target_files": target_list,
        "before_hash": _as_list(before_hash),
        "after_hash": _as_list(after_hash),
        "status": status,
    }
    if extra:
        record_dict["extra"] = extra
    history_path(op_id).write_text(
        json.dumps(record_dict, indent=2, ensure_ascii=False)
    )
    return record_dict


def load(op_id: str) -> dict:
    p = history_path(op_id)
    if not p.exists():
        raise FileNotFoundError(f"No history record for operation {op_id}.")
    return json.loads(p.read_text())


def list_all() -> list[dict]:
    d = vault.history_dir()
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("op_*.json")):
        try:
            out.append(json.loads(f.read_text()))
        except Exception:
            continue
    return out
