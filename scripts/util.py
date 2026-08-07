"""Small shared utilities: hashing and operation-id generation.

Layer 4 helper used by backup/history/execute/rollback. Kept dependency-free.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Union


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Union[str, Path]) -> str:
    """SHA256 hex of a file's bytes. Raises FileNotFoundError if missing."""
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def gen_operation_id() -> str:
    """Generate a sortable, unique operation id.

    Format: ``op_YYYYMMDD_HHMMSS_xxxxxx``. Uses wall-clock time (this is a normal CLI
    process, not a workflow script, so ``time`` is fine) plus 3 bytes of randomness.
    """
    ts = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    rand = secrets.token_hex(3)
    return f"op_{ts}_{rand}"


def ensure_dir(path: Union[str, Path]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p
