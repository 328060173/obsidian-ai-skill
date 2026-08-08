"""Vault path resolution and traversal guard.

Layer 4 (Filesystem Executor) utility. Resolves the Obsidian vault root from
:mod:`config_store` (``config.json`` with ``OBSIDIAN_AI_SKILL_VAULT_PATH`` env
override; default ``~/Documents/Obsidian Vault``) and enforces that every
operated-on path stays inside the vault root, so no AI-suggested patch can
escape into the surrounding filesystem.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Union

# Ensure scripts/ is importable so `import config_store` works when this module
# is loaded directly from the scripts/ directory.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import config_store  # noqa: E402

DEFAULT_VAULT = config_store.DEFAULT_VAULT
AI_DIR_NAME = ".obsidian-ai"  # runtime dir for backups/history, lives at vault root


class VaultError(Exception):
    """Raised when a path would escape the vault root or the vault is misconfigured."""


def vault_root() -> Path:
    """Resolve and return the absolute vault root path.

    Reads the vault path from :func:`config_store.get_vault_path` (env
    ``OBSIDIAN_AI_SKILL_VAULT_PATH`` > ``config.json`` > default). Expands ``~``
    and environment variables. The path need not exist yet (CREATE on a fresh
    vault is legal), but its parent must be reachable.
    """
    raw = config_store.get_vault_path()
    root = Path(os.path.expandvars(os.path.expanduser(raw))).resolve()
    return root


def ai_dir() -> Path:
    """Return the ``.obsidian-ai/`` runtime directory at the vault root."""
    return vault_root() / AI_DIR_NAME


def backups_dir() -> Path:
    return ai_dir() / "backups"


def history_dir() -> Path:
    return ai_dir() / "history"


def resolve(rel_or_abs: Union[str, Path]) -> Path:
    """Resolve a user-/AI-supplied path to an absolute path inside the vault.

    Accepts either an absolute path or a path relative to the vault root. Rejects any
    result that resolves outside the vault root (path traversal guard).
    """
    p = Path(os.path.expandvars(os.path.expanduser(str(rel_or_abs))))
    if not p.is_absolute():
        p = vault_root() / p
    p = p.resolve(strict=False)  # file may not exist yet on CREATE
    root = vault_root()
    try:
        p.relative_to(root)
    except ValueError as e:
        raise VaultError(
            f"Path '{rel_or_abs}' resolves outside the vault root '{root}'. "
            f"Refusing to operate outside the vault."
        ) from e
    return p


def relative_to_vault(abs_path: Union[str, Path]) -> str:
    """Return the vault-relative form of an absolute path (for snapshot storage)."""
    p = Path(abs_path).resolve(strict=False)
    root = vault_root()
    try:
        rel = p.relative_to(root)
    except ValueError as e:
        raise VaultError(f"Path '{abs_path}' is not inside the vault root '{root}'.") from e
    return rel.as_posix()


def is_inside_ai_dir(abs_path: Union[str, Path]) -> bool:
    """True if the path lives under ``.obsidian-ai/`` (i.e. is runtime metadata)."""
    p = Path(abs_path).resolve(strict=False)
    try:
        p.relative_to(ai_dir())
        return True
    except ValueError:
        return False
