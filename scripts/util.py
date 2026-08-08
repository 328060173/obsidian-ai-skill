"""Small shared utilities: hashing and operation-id generation.

Layer 4 helper used by backup/history/execute/rollback. Kept dependency-free.
"""

from __future__ import annotations

import hashlib
import os
import re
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


# --------------------------------------------------------------------------- #
# Shell-escape decoding for ``--content`` CLI args
# --------------------------------------------------------------------------- #
# When a caller passes ``--content "line1\nline2"`` through a shell, single and
# double quotes do NOT interpret backslash escapes — the two characters '\' and
# 'n' arrive literally and end up written verbatim into the note, so Obsidian
# renders the whole thing on one line with a visible "\n". ``decode_escapes``
# translates the common C-style escapes back to real characters so the
# convenience ``--content`` arg is safe to use for multiline markdown.
#
# IMPORTANT: only the ``--content`` (inline string) path decodes. The
# ``--content-file`` / stdin / decision-JSON paths stay byte-exact, so notes
# that legitimately contain a literal backslash-n (e.g. a code block showing
# ``r"\n"``) are never corrupted — pass those via ``--content-file``.
#
# ASCII-only regex: non-ASCII (Chinese, emoji, ...) is never touched, so this
# is safe to run on UTF-8 text. A real newline already in the string contains
# no backslash and passes through untouched (so callers that DID quote
# correctly with $'...' are not double-processed).
_ESCAPE_MAP = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
_ESCAPE_RE = re.compile(r"\\([ntr\\])")


def decode_escapes(s: str) -> str:
    """Translate literal ``\\n``/``\\t``/``\\r``/``\\\\`` in ``s`` to real chars.

    Leaves everything else (including real newlines and non-ASCII) untouched.
    """
    return _ESCAPE_RE.sub(lambda m: _ESCAPE_MAP[m.group(1)], s)


def read_text_preserve(path: Union[str, Path]) -> str:
    """Read a vault note as text, preserving original line endings (P2-3).

    ``Path.read_text`` uses universal-newline mode by default, translating
    ``\\r\\n`` → ``\\n`` and ``\\r`` → ``\\n``. That silently rewrites Windows
    notes on every read-modify-write cycle, producing spurious whole-file diffs
    and corrupting CRLF content. ``newline=""`` disables translation so the
    bytes' original line endings survive. UTF-8 decoding still happens.
    """
    p = Path(path)
    with p.open("r", encoding="utf-8", newline="") as f:
        return f.read()


def write_text_preserve(path: Union[str, Path], text: str) -> None:
    """Write text preserving the line endings already in ``text`` (P2-3).

    ``Path.write_text`` translates ``\\n`` → ``os.linesep`` on write (Windows
    → ``\\r\\n``), which would alter content the caller crafted with explicit
    ``\\n``. ``newline=""`` disables that translation so bytes round-trip.
    """
    p = Path(path)
    with p.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
