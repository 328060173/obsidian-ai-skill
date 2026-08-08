"""Filesystem Executor — the ONLY module that mutates the vault.

Layer 4. Implements the atomic, hash-guarded write pipeline:

    1. Hash Check 1  — record ``before_hash`` of every target (SHA256; None if new).
    2. (AI analysis + Policy verdict + user confirmation happen BEFORE this call.)
    3. Hash Check 2  — re-read each target right before writing. If the hash differs
                       from Check 1 (or a brand-new file now exists), ABORT with an
                       error and write nothing — the user edited the file mid-flow.
    4. Backup        — physical snapshot via ``backup.snapshot``.
    5. Apply         — write / append / delete / move / rename / merge + backlinks.
    6. Hash after    — compute ``after_hash``.
    7. History       — record the transaction via ``history.record``.

CLI subcommands (all stdlib, no AI required — basic CRUD works in degradation mode):
    read / search / create / append / update / delete / move / rename / merge
    apply --decision-file <path>   # entry point for the two-stage AI flow

Path traversal is guarded by ``vault.resolve``; every target is forced inside the vault.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import backup
import config_store
import frontmatter as fm
import history
import policy
import vault
from util import (
    decode_escapes,
    ensure_dir,
    gen_operation_id,
    read_text_preserve,
    sha256_file,
    write_text_preserve,
)

# --------------------------------------------------------------------------- #
# Backlink helpers (Obsidian [[wikilinks]])
# --------------------------------------------------------------------------- #
WIKILINK_RE = re.compile(r"\[\[([^\[\]|#]+)([#|][^\[\]]*)?\]\]")


def note_basename(path: Path) -> str:
    return path.stem


def iter_vault_notes() -> Iterable[Path]:
    root = vault.vault_root()
    if not root.exists():
        return []
    out = []
    for p in root.rglob("*.md"):
        if vault.is_inside_ai_dir(p):
            continue
        out.append(p)
    return out


def find_backlink_files(name: str) -> list[Path]:
    """Return vault notes whose body references ``[[name]]`` (basename alias)."""
    hits = []
    target = name.strip()
    for p in iter_vault_notes():
        try:
            text = read_text_preserve(p)
        except Exception:
            continue
        for m in WIKILINK_RE.finditer(text):
            if m.group(1).strip() == target:
                hits.append(p)
                break
    return hits


def rewrite_backlinks(files: Iterable[Path], old_name: str, new_name: str) -> list[Path]:
    """Rewrite ``[[old]]``→``[[new]]`` (incl. ``#``/``|`` suffixes) in the given files."""
    changed: list[Path] = []
    old, new = old_name.strip(), new_name.strip()
    if old == new:
        return changed
    for p in files:
        try:
            text = read_text_preserve(p)
        except Exception:
            continue

        def _sub(m: re.Match) -> str:
            if m.group(1).strip() == old:
                return f"[[{new}{m.group(2) or ''}]]"
            return m.group(0)

        new_text = WIKILINK_RE.sub(_sub, text)
        if new_text != text:
            write_text_preserve(p, new_text)
            changed.append(p)
    return changed


# --------------------------------------------------------------------------- #
# Hash-check pipeline
# --------------------------------------------------------------------------- #
class HashMismatchError(Exception):
    """Raised at Hash Check 2 when a file changed during the confirmation window."""


class ConfirmationRequiredError(Exception):
    """Raised by the code-layer confirmation gate (P0-1).

    A high-risk action (DELETE/MOVE/RENAME/MERGE) was submitted without the
    explicit ``confirmed`` attestation that Layer 1 sets AFTER obtaining real
    user consent. The AI's ``requires_confirmation`` field is never trusted.
    """


class OverwriteError(Exception):
    """Raised when MOVE/RENAME targets an existing file without explicit
    overwrite consent (P1-2). Refuses to clobber the destination."""


class TargetNotFoundError(Exception):
    """Raised when UPDATE/APPEND targets a file that does not exist (P0).

    UPDATE means "modify an existing note"; APPEND means "append to an existing
    note". Both silently degraded to creating a new file when the target was
    missing — violating the user's intent (they said "change X", X didn't exist,
    a new X got created). This also bypassed the CREATE overwrite gate. Refuse
    instead, and tell the user to use CREATE if they want a new note.
    """


# High-risk actions that also rewrite backlinks / delete files. Used to label
# errors and decide whether to treat an unknown action as high-risk. The set of
# actions that REQUIRE confirmation is owned by ``policy.RULES`` (single source
# of truth) and queried via ``policy.needs_user_confirmation`` — so APPEND/UPDATE
# (requires_confirmation=True, high_risk=False) are gated too. P2-8.
HIGH_RISK_ACTIONS = {"DELETE", "MOVE", "RENAME", "MERGE"}


def _enforce_confirmation_gate(action: str, decision: dict) -> None:
    """P0-1 / P2-8: the ONLY authority that can release a confirmable action.

    Uses ``policy.needs_user_confirmation`` as the single source of truth for
    *which* actions need confirmation (APPEND/UPDATE/MOVE/RENAME/MERGE/DELETE and
    any unknown action), so the code layer never drifts from the policy matrix.

    ``confirmed`` is a deliberate attestation set by Layer 1 (the Agent) after
    obtaining explicit verbal user consent — it is NOT the AI's
    ``requires_confirmation`` (which plan.py strips, and which is ignored here).
    Without it, every confirmable action is refused before any path resolution,
    hash check, or backup runs.

    Round 2: the check is strict boolean (``is True``) so a non-bool truthy value
    (e.g. the string ``"false"`` or ``"yes"``) cannot arm the gate. Combined with
    plan.py stripping attestation fields from AI output, the AI cannot self-sign.
    """
    if not policy.needs_user_confirmation(decision):
        return
    if decision.get("confirmed") is not True:
        raise ConfirmationRequiredError(
            f"Action {action} requires explicit user confirmation (per policy matrix). "
            f"Refusing to execute. The AI's 'requires_confirmation' field is ignored "
            f"and stripped by plan.py. Layer 1 must set 'confirmed: true' (strict "
            f"boolean) in the decision JSON (apply path) or pass --confirmed (CRUD "
            f"subcommand) AFTER obtaining real user consent."
        )


def _enforce_overwrite_gate(action: str, decision: dict, dst_existed: bool) -> None:
    """P1-2: refuse MOVE/RENAME onto an existing destination unless the user
    explicitly consented to overwrite. Prevents silent data loss.

    Round 2: strict boolean (``is True``); see _enforce_confirmation_gate.
    """
    if action not in ("MOVE", "RENAME") or not dst_existed:
        return
    if decision.get("overwrite_confirmed") is not True:
        raise OverwriteError(
            f"{action} target already exists; refusing to overwrite (would lose the "
            f"destination's current content). Re-run with 'overwrite_confirmed: true' "
            f"(strict boolean) in the decision JSON (apply) or --overwrite-confirmed "
            f"(CRUD) AFTER obtaining explicit user consent to overwrite."
        )


def _enforce_create_overwrite_gate(action: str, decision: dict, target_existed: bool) -> None:
    """CREATE is strictly "create a NEW note" — it must NEVER overwrite an existing
    file, not even with ``confirmed: true``. If the target exists, refuse and tell
    the caller to use UPDATE (which backs up + can roll back + needs ``--confirmed``).

    This keeps CREATE's capability minimal: it only creates. Overwrite is UPDATE's
    job. There is no ``--confirmed`` path that turns CREATE into an overwrite —
    design decision (the user can always UPDATE instead, which is equally safe).
    """
    if action != "CREATE" or not target_existed:
        return
    raise OverwriteError(
        "CREATE target already exists. CREATE only creates a new note; it will not "
        "overwrite an existing one (not even with --confirmed). Use UPDATE instead — "
        "it backs up the original, requires --confirmed, and can be rolled back."
    )


def _enforce_target_exists_gate(action: str, target_existed: bool) -> None:
    """P0: UPDATE/APPEND must only modify an EXISTING note. Silently creating a
    new file when the user said "change X" (but X didn't exist) violates intent
    and bypasses the CREATE overwrite gate. Refuse; tell the user to use CREATE
    for a new note instead. MERGE's absorbed/survivor existence is checked in
    ``_resolve_targets`` semantics (both must resolve; the absorbed must exist).
    """
    if action not in ("UPDATE", "APPEND"):
        return
    if not target_existed:
        raise TargetNotFoundError(
            f"{action} target does not exist. {action} only modifies an existing "
            f"note; it will not create one. If you want a new note, use CREATE "
            f"(and pass --confirmed / 'confirmed: true' if the path is occupied)."
        )


def _hash_or_none(p: Path) -> str | None:
    return sha256_file(p) if p.exists() else None


def _snapshot_hashes(targets: list[Path]) -> list[str | None]:
    return [_hash_or_none(p) for p in targets]


def _verify_hashes(targets: list[Path], before: list[str | None]) -> None:
    """Hash Check 2. Raise HashMismatchError if any target drifted since Check 1."""
    for p, h0 in zip(targets, before, strict=True):
        now = _hash_or_none(p)
        if now != h0:
            raise HashMismatchError(
                f"File '{p}' changed during the confirmation window "
                f"(before={h0}, now={now}). Aborting to avoid clobbering your edit."
            )


# --------------------------------------------------------------------------- #
# Decision schema validation — the explicit first gate (refactor: converged
# scattered checks into one named stage so the safety architecture is legible
# and auditable; behavior unchanged).
# --------------------------------------------------------------------------- #
def validate_decision(decision: dict) -> None:
    """Structural validation of a decision before any path resolution or mutation.

    This is the explicit schema-validation stage of the pipeline:
    1. action is a known action (whitelist);
    2. action-required fields are present (target / destination / new_name /
       absorbed / survivor).

    Path-traversal guarding is NOT done here — it is enforced inside
    ``_resolve_targets`` via ``vault.resolve`` (single resolve+guard call).
    AI-attestation stripping is NOT done here either — that is the job of
    ``plan.py._validate_plan`` (the AI-output choke point). Stripping here would
    also remove a Layer-1 attestation legally injected via a direct
    ``apply --decision '{"confirmed": true}'`` (the trusted CLI channel).
    NO_CHANGE short-circuits (no fields required).
    """
    action = (decision.get("action") or "").upper()
    if action not in ACTIONS:
        raise ValueError(f"Unknown action '{action}'. Expected one of {sorted(ACTIONS)}.")
    if action == "NO_CHANGE":
        return
    primary = decision.get("target") or decision.get("path")
    if action in ("MOVE", "RENAME"):
        if action == "RENAME":
            if not primary or not decision.get("new_name"):
                raise ValueError("RENAME requires 'target' and 'new_name'.")
        else:  # MOVE
            if not primary or not decision.get("destination"):
                raise ValueError("MOVE requires 'target' and 'destination'.")
    elif action == "MERGE":
        if not decision.get("absorbed") or not decision.get("survivor"):
            raise ValueError("MERGE requires 'absorbed' and 'survivor'.")
    else:  # CREATE / APPEND / UPDATE / DELETE
        if not primary:
            raise ValueError(f"{action} requires 'target'.")


# --------------------------------------------------------------------------- #
# Mutation primitives (called only after hash checks + backup)
# --------------------------------------------------------------------------- #
def _write_create(target: Path, content: str, meta: dict) -> str:
    ensure_dir(target.parent)
    body = fm.ensure_frontmatter(content, fm.build_frontmatter(
        summary=meta.get("summary", ""),
        change_summary=meta.get("change_summary", ""),
        tags=meta.get("tags") or [],
        outline=meta.get("outline") or [],
    ))
    write_text_preserve(target, body)
    return sha256_file(target)


def _write_update(target: Path, content: str, meta: dict) -> str:
    body = fm.ensure_frontmatter(content, fm.build_frontmatter(
        summary=meta.get("summary", ""),
        change_summary=meta.get("change_summary", ""),
        tags=meta.get("tags") or [],
        outline=meta.get("outline") or [],
        created=fm.split_frontmatter(read_text_preserve(target))[0].get("created")
        if target.exists() else None,
    ))
    write_text_preserve(target, body)
    return sha256_file(target)


def _write_append(target: Path, content: str) -> str:
    existing = read_text_preserve(target) if target.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    write_text_preserve(target, existing + content)
    return sha256_file(target)


# --------------------------------------------------------------------------- #
# Core pipeline — resolve → (prepare stamps before_hash) → apply
# --------------------------------------------------------------------------- #
ACTIONS = {"CREATE", "APPEND", "UPDATE", "MERGE", "NO_CHANGE", "MOVE", "DELETE", "RENAME"}


def _resolve_targets(decision: dict) -> tuple[list[Path], list[Path], str | None, str | None, bool]:
    """Resolve the full target set (primary + backlink files) and stamp absolute paths
    back into the decision for later mutation. Returns (targets, backlink_files,
    old_name, new_name, dst_existed).

    Structural validation (action whitelist, required fields) is done upstream by
    ``validate_decision``; this function only resolves paths (with traversal
    guarding via ``vault.resolve``) and collects the target set.

    For MOVE/RENAME, ``targets`` includes the destination too when it already
    exists, so the destination is hash-checked (catches mid-window edits) and
    backed up (so rollback can restore its original content — P1-1/P1-2).
    ``dst_existed`` tells the caller whether this was an overwrite case.
    """
    action = (decision.get("action") or "").upper()
    primary = decision.get("target") or decision.get("path")
    targets: list[Path] = []
    backlink_files: list[Path] = []
    old_name = new_name = None
    dst_existed = False

    if action in ("MOVE", "RENAME"):
        if action == "RENAME":
            src = vault.resolve(primary)
            nm = str(decision["new_name"])
            dst = src.with_name(nm if nm.endswith(".md") else nm + ".md")
        else:  # MOVE
            src = vault.resolve(primary)
            dst = vault.resolve(decision["destination"])
            # If destination is an existing directory, move INTO it (keep the
            # note's current filename) instead of treating the dir as the target
            # file path — which would either fail or clobber.
            if dst.is_dir():
                dst = dst / src.name
        old_name = note_basename(src)
        new_name = note_basename(dst)
        dst_existed = dst.exists() and not dst.is_dir()
        targets = [src]
        if dst_existed:
            # back up + hash-check the destination so rollback can restore it
            targets.append(dst)
        if old_name != new_name:
            backlink_files = find_backlink_files(old_name)
            targets.extend(backlink_files)
        decision["_src"] = str(src)
        decision["_dst"] = str(dst)
        decision["_dst_existed"] = dst_existed
    elif action == "MERGE":
        absorbed_p = vault.resolve(decision["absorbed"])
        survivor_p = vault.resolve(decision["survivor"])
        old_name = note_basename(absorbed_p)
        new_name = note_basename(survivor_p)
        targets = [absorbed_p, survivor_p]
        if old_name != new_name:
            backlink_files = find_backlink_files(old_name)
            targets.extend(backlink_files)
        decision["_absorbed"] = str(absorbed_p)
        decision["_survivor"] = str(survivor_p)
    elif action == "DELETE":
        targets = [vault.resolve(primary)]
    else:  # CREATE / APPEND / UPDATE
        targets = [vault.resolve(primary)]
    return targets, backlink_files, old_name, new_name, dst_existed


def prepare_decision(decision: dict) -> dict:
    """Hash Check 1: resolve targets and stamp ``_before_hash`` into the decision.

    Called BEFORE AI plan / user confirmation, so that ``apply`` can later re-verify the
    file hasn't been edited during the confirmation window. Returns the enriched decision
    (also mutates it in place). Safe to call on a NO_CHANGE decision (no-op).
    """
    validate_decision(decision)  # explicit schema-validation stage
    action = (decision.get("action") or "").upper()
    if action == "NO_CHANGE":
        decision["_before_hash"] = []
        return decision
    targets, _, _, _, _ = _resolve_targets(decision)
    decision["_before_hash"] = _snapshot_hashes(targets)
    return decision


def apply_decision(decision: dict) -> dict:
    """Execute an approved decision through the atomic pipeline. Returns a summary dict.

    If the decision carries ``_before_hash`` (from ``prepare_decision``), that is treated
    as Hash Check 1 and re-verified now (Hash Check 2) — this is the path that catches
    user edits made during the confirmation window. If absent (CRUD subcommands with no
    window), Check 1 is computed inline and Check 2 runs immediately after.

    P0-1: high-risk actions (DELETE/MOVE/RENAME/MERGE) are refused unless the decision
    carries ``confirmed: true`` (a Layer-1 attestation, NOT the AI's
    ``requires_confirmation``). P1-2: MOVE/RENAME onto an existing destination is
    refused unless ``overwrite_confirmed: true``.

    Pipeline order: validate_decision → confirmation gate → resolve targets →
    overwrite gates → hash check 2 → backup → mutate → history.
    """
    # ---- Stage 0: explicit schema validation (action whitelist, required
    # fields, AI-attestation stripping). Also short-circuits NO_CHANGE. ----
    validate_decision(decision)
    action = (decision.get("action") or "").upper()
    if action == "NO_CHANGE":
        return {"operation_id": None, "action": action, "status": "no_change", "target_files": []}

    # ---- P0-1: code-layer confirmation gate (before any path resolution) ----
    _enforce_confirmation_gate(action, decision)

    targets, backlink_files, old_name, new_name, dst_existed = _resolve_targets(decision)

    # ---- P1-2: refuse MOVE/RENAME overwrite without explicit consent ----
    _enforce_overwrite_gate(action, decision, dst_existed)

    # ---- P2-4: refuse CREATE onto an existing file without explicit consent ----
    _enforce_create_overwrite_gate(action, decision, targets[0].exists() if targets else False)

    # ---- P0: refuse UPDATE/APPEND onto a non-existent file (no silent create) ----
    _enforce_target_exists_gate(action, targets[0].exists() if targets else False)

    # ---- Hash Check 1 ----
    if "_before_hash" in decision:
        before_hashes = decision["_before_hash"]
        # re-resolve order matches prepare; if the set drifted in length, treat as mismatch
        if len(before_hashes) != len(targets):
            raise HashMismatchError(
                "Target set changed between prepare and apply (backlinks shifted). Aborting."
            )
    else:
        before_hashes = _snapshot_hashes(targets)

    # ---- Hash Check 2 (immediately before write) — catches mid-window user edits ----
    _verify_hashes(targets, before_hashes)

    # ---- Backup ----
    op_id = gen_operation_id()
    backup.snapshot(op_id, targets)

    # ---- Apply mutation ----
    try:
        _mutate(action, decision, targets, backlink_files, old_name, new_name)
        status = "completed"
    except Exception as e:
        history.record(
            op_id=op_id,
            action=action,
            target_files=targets,
            before_hash=before_hashes,
            after_hash=None,
            status=f"failed: {e}",
        )
        raise

    # ---- History (post-op state) ----
    # For MOVE/RENAME the post-op primary location is the destination, so the
    # history's target_files/after_hash must reference dst (not the now-gone src)
    # for rollback's drift check to pass and for rollback to find the file. P1-1.
    hist = _history_record(action, decision, targets, backlink_files,
                           before_hashes, dst_existed, old_name, new_name)
    history.record(
        op_id=op_id,
        action=action,
        target_files=hist["target_files"],
        before_hash=hist["before_hash"],
        after_hash=hist["after_hash"],
        status=status,
        extra=hist["extra"],
    )
    return {
        "operation_id": op_id,
        "action": action,
        "status": status,
        "target_files": hist["target_files"],
        "before_hash": hist["before_hash"],
        "after_hash": hist["after_hash"],
    }


def _history_record(
    action: str,
    decision: dict,
    targets: list[Path],
    backlink_files: list[Path],
    before_hashes: list[str | None],
    dst_existed: bool,
    old_name: str | None,
    new_name: str | None,
) -> dict:
    """Build the post-op history record. For MOVE/RENAME, ``target_files`` is the
    destination + backlinks (where the data lives after the move), and ``extra``
    carries src/dst/dst_existed so rollback can reverse the move precisely."""
    if action in ("MOVE", "RENAME"):
        src = Path(decision["_src"])
        dst = Path(decision["_dst"])
        # before_hashes aligns with targets = [src] + ([dst] if dst_existed) + backlinks
        if dst_existed:
            dst_before = before_hashes[1]
            bl_before = before_hashes[2:]
        else:
            dst_before = None
            bl_before = before_hashes[1:]
        hist_targets = [dst] + list(backlink_files)
        hist_before = [dst_before] + list(bl_before)
        hist_after = [sha256_file(dst) if dst.exists() else None] + [_hash_or_none(p) for p in backlink_files]
        extra = {
            "src": str(src),
            "dst": str(dst),
            "dst_existed": dst_existed,
            "backlink_files": [str(p) for p in backlink_files],
            "old_name": old_name,
            "new_name": new_name,
        }
        return {
            "target_files": [str(p) for p in hist_targets],
            "before_hash": hist_before,
            "after_hash": hist_after,
            "extra": extra,
        }
    # default: targets == history targets (CREATE/APPEND/UPDATE/DELETE/MERGE)
    hist_after = [_hash_or_none(p) for p in targets]
    extra = {"backlink_files": [str(p) for p in backlink_files]}
    return {
        "target_files": [str(p) for p in targets],
        "before_hash": list(before_hashes),
        "after_hash": hist_after,
        "extra": extra,
    }


def _mutate(
    action: str,
    decision: dict,
    targets: list[Path],
    backlink_files: list[Path],
    old_name: str | None,
    new_name: str | None,
) -> list[str | None]:
    meta = decision
    content = decision.get("content") or decision.get("patch") or ""

    if action == "CREATE":
        return [_write_create(targets[0], content, meta)]
    if action == "APPEND":
        return [_write_append(targets[0], content)]
    if action == "UPDATE":
        return [_write_update(targets[0], content, meta)]
    if action == "DELETE":
        p = targets[0]
        p.unlink()
        return [None]
    if action in ("MOVE", "RENAME"):
        src = Path(decision["_src"])
        dst = Path(decision["_dst"])
        ensure_dir(dst.parent)
        # P1-1 (cross-platform): shutil.move handles cross-device moves on Windows
        # (Path.rename raises OSError on cross-drive moves). On same-device it
        # delegates to os.rename, preserving atomicity.
        shutil.move(str(src), str(dst))
        # P3-10: if the renamed note referenced itself (``[[old_name]]`` in its own
        # body), it appears in backlink_files under the now-stale src path. Rewrite
        # that entry to dst (where the content now lives) so the self-reference is
        # updated like any other backlink instead of silently skipped.
        bl_files = [dst if p == src else p for p in backlink_files]
        # rewrite backlinks in the affected files (now under old basename → new)
        rewrite_backlinks(bl_files, old_name, new_name)
        after = [sha256_file(dst) if dst.exists() else None]
        after += [_hash_or_none(p) for p in bl_files]
        return after
    if action == "MERGE":
        absorbed = Path(decision["_absorbed"])
        survivor = Path(decision["_survivor"])
        survivor_text = read_text_preserve(survivor)
        # survivor_text starts with its frontmatter; keep only the body for merging,
        # then re-inject refreshed frontmatter afterwards.
        survivor_fm, survivor_body = fm.split_frontmatter(survivor_text)
        if survivor_body and not survivor_body.endswith("\n"):
            survivor_body += "\n"
        # Strip the absorbed note's frontmatter before appending — otherwise a
        # second '---' block lands inside the survivor body and Obsidian renders
        # the merged note as malformed (frontmatter shown as plain text).
        absorbed_body = fm.split_frontmatter(read_text_preserve(absorbed))[1]
        merged_body = survivor_body + "\n" + absorbed_body.lstrip("\n")
        # P2-7: refresh frontmatter (bump `updated`, note the merge in change_summary)
        # rather than leaving the survivor's stale metadata on the merged note.
        # Preserve the survivor's existing summary/tags/outline unless the decision
        # explicitly overrides them — merging must not blank out prior metadata.
        merged = fm.ensure_frontmatter(
            merged_body,
            fm.build_frontmatter(
                summary=meta.get("summary") or str(survivor_fm.get("summary") or ""),
                change_summary=meta.get("change_summary", "") or "merged: " + str(absorbed.name),
                tags=meta.get("tags") or list(survivor_fm.get("tags") or []),
                outline=meta.get("outline") or list(survivor_fm.get("outline") or []),
            ),
        )
        write_text_preserve(survivor, merged)
        rewrite_backlinks(backlink_files, old_name, new_name)
        absorbed.unlink()
        after = [None, sha256_file(survivor)]
        after += [_hash_or_none(p) for p in backlink_files]
        return after
    raise ValueError(f"Unhandled action in _mutate: {action}")


# --------------------------------------------------------------------------- #
# Read-only operations (no hash pipeline)
# --------------------------------------------------------------------------- #
def cmd_read(path: str) -> str:
    p = vault.resolve(path)
    if not p.exists():
        raise FileNotFoundError(f"Note not found: {p}")
    return read_text_preserve(p)


def cmd_search(query: str, top: int = 10, content_only: bool = False) -> list[dict]:
    root = vault.vault_root()
    if not root.exists():
        return []
    q = query.lower()
    results: list[dict] = []
    for p in iter_vault_notes():
        rel = vault.relative_to_vault(p)
        score = 0
        if not content_only and q in p.name.lower():
            score += 5
        try:
            text = read_text_preserve(p)
        except Exception:
            text = ""
        # simple relevance: count case-insensitive occurrences
        cnt = text.lower().count(q)
        score += cnt
        if score > 0:
            results.append({"path": rel, "score": score, "snippet": _snippet(text, q)})
    results.sort(key=lambda r: r["score"], reverse=True)
    return results[:top]


def _snippet(text: str, q: str, width: int = 120) -> str:
    i = text.lower().find(q)
    if i < 0:
        return text[:width].replace("\n", " ")
    start = max(0, i - 20)
    return text[start : start + width].replace("\n", " ")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _emit(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


class ExecutorError(Exception):
    """User-facing executor error (hash mismatch, traversal, bad decision, missing file)."""


def _run(fn, *a, **kw):
    """Run a pipeline fn, returning its result or printing a clean JSON error + exit code.

    Pass a thunk (``lambda: ...``) when the call needs to load/parse inputs first,
    so JSON parse errors and missing decision files are caught here too instead of
    escaping as a raw traceback.
    """
    try:
        return fn(*a, **kw), 0
    except ConfirmationRequiredError as e:
        return {"error": "confirmation_required", "message": str(e)}, 8
    except OverwriteError as e:
        return {"error": "overwrite_refused", "message": str(e)}, 9
    except TargetNotFoundError as e:
        return {"error": "target_not_found", "message": str(e)}, 5
    except HashMismatchError as e:
        return {"error": "hash_mismatch", "message": str(e)}, 3
    except vault.VaultError as e:
        return {"error": "vault_error", "message": str(e)}, 4
    except FileNotFoundError as e:
        return {"error": "not_found", "message": str(e)}, 5
    except (ValueError, KeyError) as e:  # json.JSONDecodeError is a ValueError
        return {"error": "bad_decision", "message": str(e)}, 6
    except Exception as e:  # noqa: BLE001 — last-resort so the CLI never dumps a traceback
        return {"error": "internal_error", "message": f"{type(e).__name__}: {e}"}, 1


def _build_decision_from_args(args) -> dict:
    """Synthesize a decision dict from a CRUD subcommand for the apply pipeline.

    Uses ``getattr`` with defaults because only the write subcommands (create/append/
    update) define content/metadata arguments; move/rename/delete/merge do not.
    """
    content = getattr(args, "content", "") or ""
    content_file = getattr(args, "content_file", None)
    if content_file:
        # byte-exact path: file content is written verbatim, NO escape decoding
        content = read_text_preserve(content_file)
    else:
        # inline --content: shell single/double quotes leave \n literal, so decode
        # the common C-style escapes here to keep multiline markdown correct.
        content = decode_escapes(content)
    d: dict = {"action": args.action.upper(), "content": content}
    if getattr(args, "target", None):
        d["target"] = args.target
    for k in ("destination", "new_name", "absorbed", "survivor", "summary",
              "change_summary"):
        v = getattr(args, k, None)
        if v:
            d[k] = v
    # P0-1 / P1-2: forward explicit Layer-1 confirmation attestations.
    if getattr(args, "confirmed", False):
        d["confirmed"] = True
    if getattr(args, "overwrite_confirmed", False):
        d["overwrite_confirmed"] = True
    tags = getattr(args, "tags", None)
    if tags:
        d["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
    return d


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="execute.py", description="Obsidian vault executor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_read = sub.add_parser("read", help="Print a note")
    p_read.add_argument("target")

    p_search = sub.add_parser("search", help="Search notes (filename + content)")
    p_search.add_argument("query")
    p_search.add_argument("--top", type=int, default=10)
    p_search.add_argument("--content-only", action="store_true")

    def _add_write(name: str, help_: str, action: str, *,
                   needs_confirmed: bool = False, confirmed_help: str = ""):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("target")
        sp.add_argument(
            "--content", default="",
            help="note body. Inline form decodes \\n \\t \\r \\\\ to real chars "
                 "(shell quotes leave \\n literal, so this makes 'a\\nb' produce a "
                 "real newline). Do NOT use for notes with a literal backslash-n "
                 "(e.g. code block r'\\n') — use --content-file instead.",
        )
        sp.add_argument(
            "--content-file", default=None,
            help="read body from a file; byte-exact, no escape decoding. "
                 "Preferred for multiline/code/tables.",
        )
        sp.add_argument("--summary", default="")
        sp.add_argument("--change-summary", default="")
        sp.add_argument("--tags", default="")
        if needs_confirmed:
            sp.add_argument(
                "--confirmed", action="store_true",
                help=confirmed_help or "required — attests the user explicitly "
                     "consented to this modification of an existing note (per policy matrix)",
            )
        sp.set_defaults(action=action, _build=True)
        return sp

    # P2-4: CREATE only requires --confirmed when the target already exists
    # (overwrite); a brand-new file still needs no confirmation.
    _add_write("create", "Create a new note (frontmatter injected)", "CREATE",
               needs_confirmed=True,
               confirmed_help="required only if the target already exists — attests "
                               "explicit consent to overwrite the existing note")
    # P2-8: APPEND/UPDATE require confirmation per policy.RULES (requires_confirmation=True)
    _add_write("append", "Append content to a note (requires --confirmed)", "APPEND",
               needs_confirmed=True)
    # UPDATE: no --confirmed shortcut — must go through prepare/diff/apply (rewrite is
    # destructive; the two-stage flow forces a diff the user can review).
    _add_write("update", "Replace a note's body — refused directly; use prepare/apply "
                         "(rewrites the note, must go through diff + user consent)",
               "UPDATE", needs_confirmed=False)

    p_del = sub.add_parser("delete",
                           help="Delete a note — refused directly; use prepare/apply "
                                "(delete is irreversible, must go through diff + user consent)")
    p_del.add_argument("target")
    p_del.set_defaults(action="DELETE", _build=True, content="")

    p_move = sub.add_parser("move", help="Move a note (high-risk, rewrites backlinks)")
    p_move.add_argument("target")
    p_move.add_argument("destination")
    p_move.add_argument("--confirmed", action="store_true",
                        help="P0-1: required — attests the user explicitly consented to move")
    p_move.add_argument("--overwrite-confirmed", action="store_true",
                        help="P1-2: required if destination exists — attests consent to overwrite")
    p_move.set_defaults(action="MOVE", _build=True, content="")

    p_rename = sub.add_parser("rename", help="Rename a note (high-risk, rewrites backlinks)")
    p_rename.add_argument("target")
    p_rename.add_argument("new_name")
    p_rename.add_argument("--confirmed", action="store_true",
                          help="P0-1: required — attests the user explicitly consented to rename")
    p_rename.add_argument("--overwrite-confirmed", action="store_true",
                          help="P1-2: required if target name exists — attests consent to overwrite")
    p_rename.set_defaults(action="RENAME", _build=True, content="")

    p_merge = sub.add_parser("merge", help="Merge absorbed into survivor (high-risk)")
    p_merge.add_argument("absorbed")
    p_merge.add_argument("survivor")
    p_merge.add_argument("--confirmed", action="store_true",
                         help="P0-1: required — attests the user explicitly consented to merge")
    p_merge.set_defaults(action="MERGE", _build=True, content="")

    p_apply = sub.add_parser("apply", help="Apply an approved decision JSON")
    p_apply.add_argument("--decision-file", default=None)
    p_apply.add_argument("--decision", default=None, help="inline JSON")
    p_apply.set_defaults(action="APPLY")

    p_prep = sub.add_parser("prepare", help="Hash Check 1: stamp before_hash into a decision")
    p_prep.add_argument("--decision-file", default=None)
    p_prep.add_argument("--decision", default=None, help="inline JSON")
    p_prep.set_defaults(action="PREPARE")

    args = parser.parse_args(argv)

    # P2-5: refuse every note operation if the vault is not configured. The
    # DEFAULT_VAULT fallback in vault.py is a runtime safety net only; operating
    # on it silently violates the pre-flight rule (SKILL.md: unset means stop).
    # prepare/apply also hit this because they resolve targets via vault.resolve.
    if not config_store.is_vault_configured():
        _emit({"error": "vault_not_configured",
               "message": "vault_path is not set. Run `python3 scripts/config.py set "
                          "vault_path <abs/path>` before any note operation."})
        return 10

    if args.cmd == "read":
        result, code = _run(cmd_read, args.target)
        if code == 0:
            sys.stdout.write(result + ("" if result.endswith("\n") else "\n"))
        else:
            _emit(result)
        return code
    if args.cmd == "search":
        result, code = _run(cmd_search, args.query, args.top, args.content_only)
        _emit(result)
        return code

    def _load_decision():
        if getattr(args, "decision_file", None):
            return json.loads(Path(args.decision_file).read_text(encoding="utf-8"))
        if getattr(args, "decision", None):
            return json.loads(args.decision)
        return json.loads(sys.stdin.read())

    if args.cmd == "prepare":
        result, code = _run(lambda: prepare_decision(_load_decision()))
        _emit(result)
        return code

    if args.cmd == "apply":
        result, code = _run(lambda: apply_decision(_load_decision()))
        _emit(result)
        return code

    # CRUD write subcommands → synthesize decision and run pipeline. Wrapped in a
    # thunk so a missing --content-file surfaces as a clean JSON error, not a
    # traceback.
    result, code = _run(lambda: apply_decision(_build_decision_from_args(args)))
    _emit(result)
    return code


if __name__ == "__main__":
    sys.exit(main())
