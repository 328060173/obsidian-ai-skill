"""YAML frontmatter reader/writer for the fixed Obsidian note schema.

The enforced schema (Layer 4 concern; injected/refreshed on CREATE/UPDATE/MERGE)::

    ---
    created: YYYY-MM-DD
    updated: YYYY-MM-DD
    change_summary: "..."
    summary: "..."
    tags: [...]
    outline:
      - ...
    ---

Uses PyYAML if available for robust parsing; otherwise falls back to a small stdlib
parser/serializer that handles only the scalar/list shapes this schema uses, so the
skill has no hard third-party dependency.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

try:  # optional fast path
    import yaml  # type: ignore

    _HAS_YAML = True
except Exception:  # pragma: no cover - exercised when PyYAML absent
    _HAS_YAML = False


FRONTMATTER_DELIM = "---"
SCHEMA_KEYS = ("created", "updated", "change_summary", "summary", "tags", "outline")


class FrontmatterError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
def split_frontmatter(text: str) -> tuple[dict, str]:
    """Split a note into (frontmatter_dict, body).

    If no frontmatter is present, returns ``({}, text)``.
    """
    if not text.startswith(FRONTMATTER_DELIM):
        return {}, text
    # Find the closing delimiter on its own line.
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", text, re.DOTALL)
    if not m:
        return {}, text
    raw_yaml, body = m.group(1), m.group(2)
    if _HAS_YAML:
        try:
            data = yaml.safe_load(raw_yaml) or {}
            if not isinstance(data, dict):
                raise FrontmatterError("Frontmatter did not parse to a mapping.")
            return data, body
        except yaml.YAMLError as e:  # type: ignore
            raise FrontmatterError(f"Invalid YAML frontmatter: {e}") from e
    return _stdlib_parse(raw_yaml), body


def _stdlib_parse(raw: str) -> dict:
    """Minimal parser for the fixed schema: scalars and ``- item`` lists."""
    data: dict[str, Any] = {}
    current_key = None
    for line in raw.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        list_match = re.match(r"^\s*-\s+(.*)$", line)
        if list_match and current_key is not None:
            data.setdefault(current_key, []).append(_coerce(list_match.group(1)))
            continue
        kv = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if kv:
            key, val = kv.group(1), kv.group(2)
            current_key = key
            if val.strip() == "":
                data[key] = []  # list pending items
            else:
                data[key] = _coerce(val)
    return data


def _coerce(val: str) -> Any:
    v = val.strip()
    # strip surrounding quotes
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    # inline list [a, b]
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [_coerce(x.strip()) for x in inner.split(",")]
    return v


# --------------------------------------------------------------------------- #
# Serialization
# --------------------------------------------------------------------------- #
def serialize_frontmatter(data: dict) -> str:
    """Serialize a mapping to a YAML frontmatter block (including delimiters)."""
    if _HAS_YAML:
        body = yaml.safe_dump(
            {k: data[k] for k in SCHEMA_KEYS if k in data},
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        ).strip()
    else:
        body = _stdlib_dump({k: data[k] for k in SCHEMA_KEYS if k in data})
    return f"{FRONTMATTER_DELIM}\n{body}\n{FRONTMATTER_DELIM}\n"


def _stdlib_dump(data: dict) -> str:
    lines = []
    for key in SCHEMA_KEYS:
        if key not in data:
            continue
        val = data[key]
        if isinstance(val, list):
            lines.append(f"{key}:")
            for item in val:
                lines.append(f"  - {_quote(str(item))}")
        else:
            lines.append(f"{key}: {_quote(str(val))}")
    return "\n".join(lines)


def _quote(s: str) -> str:
    # Quote strings that contain colons, leading/trailing spaces, or are empty, to be safe.
    if s == "" or ":" in s or s != s.strip() or s.startswith(('"', "'")):
        return '"' + s.replace('"', '\\"') + '"'
    return s


# --------------------------------------------------------------------------- #
# High-level operations
# --------------------------------------------------------------------------- #
def today() -> str:
    return date.today().isoformat()


def build_frontmatter(
    *,
    summary: str = "",
    change_summary: str = "",
    tags: list[str] | None = None,
    outline: list[str] | None = None,
    created: str | None = None,
    updated: str | None = None,
) -> dict:
    """Build a schema-conformant frontmatter dict."""
    return {
        "created": created or today(),
        "updated": updated or today(),
        "change_summary": change_summary,
        "summary": summary,
        "tags": list(tags or []),
        "outline": list(outline or []),
    }


def ensure_frontmatter(text: str, fm: dict) -> str:
    """Inject frontmatter if absent; merge ``fm`` into existing frontmatter otherwise.

    On merge, ``created`` is preserved from the existing block; ``updated`` is bumped to
    today unless ``fm`` explicitly carries one.
    """
    existing, body = split_frontmatter(text)
    merged = build_frontmatter()
    # preserve existing created
    if "created" in existing and existing["created"]:
        merged["created"] = existing["created"]
    # carry over any schema keys present in existing (e.g. tags, outline) as defaults
    for k in ("summary", "change_summary", "tags", "outline"):
        if k in existing:
            merged[k] = existing[k]
    # explicit overrides from fm win
    for k in SCHEMA_KEYS:
        if k in fm and fm[k] is not None:
            merged[k] = fm[k]
    if not fm.get("updated"):
        merged["updated"] = today()
    # P3-6: do NOT lstrip the body — that stripped intentional leading blank lines the
    # user placed after the frontmatter. ``serialize_frontmatter`` ends with a single
    # trailing newline, so the frontmatter/body separation is already exactly one
    # newline; any further newlines belong to the user's content.
    return serialize_frontmatter(merged) + body
