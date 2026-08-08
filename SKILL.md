---
name: obsidian-ai-skill
description: Manage an Obsidian vault with a safety-first, four-layer pipeline — AI proposes, Policy gates, the Executor writes with hash checks and rollback.
platforms: [linux, macos, windows]
---

# Obsidian AI Skill

Read, search, create, and edit notes in an Obsidian vault with a strict safety
model. **Safety is enforced by the Python scripts, not by this file.** This file
only tells you *which script to call when*; the scripts themselves refuse
dangerous operations regardless of what you or the AI claim.

> **AI assists in organizing knowledge, but AI never owns the final modification
> authority or the low-level execution strategy.**

You (the Agent) talk to the user and orchestrate. You do **not** write note files
directly with file tools — every mutation goes through `scripts/execute.py`.

## The four layers

| Layer | Module | Responsibility |
|------|--------|----------------|
| 1 — Interaction | `SKILL.md` (this file) | Talk to the user, show plans, ask confirmation. |
| 2 — AI Analysis | `scripts/ai/*.py` | Pure LLM compute → decision JSON. Never touches the vault. |
| 3 — Policy / Safety | `scripts/policy.py` | Hardcoded rule matrix. Decides confirmation from `action` only. |
| 4 — Executor | `scripts/execute.py`, `backup.py`, `history.py`, `rollback.py` | The only writer. Hash-guarded atomic pipeline + backups + rollback. |

Lower layers never call higher layers. The confirmation gate, path-traversal
guard, AI-attestation stripping, and overwrite refusal are all **code-layer
hard safety** in Layer 4 — they fire even if this file is ignored.

## Configuration (mandatory pre-flight)

**Before any note operation**, run `config.py show` and inspect the four fields:
`vault_path`, `ai.base_url`, `ai.model`, `ai.api_key`. Do not assume, do not
reuse memory, do not skip. Run it, read it.

```
python3 scripts/config.py show        # prints each field + (unset) if missing;
                                      # also prints "Vault configured:" / "AI configured:" YES/NO
```

- **`vault_path` unset → STOP.** Do not invent a directory, do not use the
  default. Ask the user (state *why*), then `config.py set vault_path "<path>"`
  and confirm with another `show`. Do not proceed until `Vault configured: YES`.
- **Any `ai.*` field unset → ask one field at a time**, writing each immediately:
  ```
  python3 scripts/config.py set ai.base_url "https://.../chat/completions"
  python3 scripts/config.py set ai.model    "deepseek-chat"
  python3 scripts/config.py set ai.api_key  "sk-..."
  python3 scripts/config.py test            # verify connectivity + auth + model
  ```
  One question, one answer, one `set`. If the user declines AI, smart merge is
  unavailable but basic CRUD (path A) still works. Lead with the purpose and the
  cost of skipping, never a bare "input X".

Any OpenAI-compatible endpoint works (DeepSeek, Qwen DashScope, Doubao Ark,
OpenAI, local Ollama, …). Env overrides `OBSIDIAN_AI_SKILL_*` exist for CI use
and win over `config.json` — check `field_source` in `show` output.

## When to use which path

### A. Basic CRUD / search (no AI needed)

When the user gives exact content, drive `execute.py` directly. Works with no AI
configured.

```
python3 scripts/execute.py read "notes/Foo.md"
python3 scripts/execute.py search "kernel scheduling" --top 5
python3 scripts/execute.py create "notes/Foo.md" --content "..." --summary "..." --tags "a,b"
```

Actions that modify existing data require `--confirmed` (attests you obtained
explicit user consent). `MOVE`/`RENAME` onto an existing file also require
`--overwrite-confirmed`.

```
python3 scripts/execute.py append  "notes/Foo.md" --content "..." --confirmed
python3 scripts/execute.py update  "notes/Foo.md" --content "..." --summary "..." --confirmed
python3 scripts/execute.py delete  "notes/Foo.md" --confirmed
python3 scripts/execute.py move    "notes/Foo.md" "archive/Foo.md" --confirmed
python3 scripts/execute.py rename  "notes/Foo.md" "FooRenamed" --confirmed
python3 scripts/execute.py merge   "notes/Old.md" "notes/New.md" --confirmed
```

**Multiline content:** prefer `--content-file <path>` (byte-exact, no shell
quoting). The inline `--content` decodes `\n`/`\t`/`\r`/`\\` for convenience but
must not be used for notes that legitimately contain a literal `\n` (e.g. a code
block documenting `r"\n"`) — use `--content-file` there. See `execute.py --help`.

### B. Smart two-stage flow (AI proposes, you confirm)

When the user gives natural language ("add this meeting note and merge it with
whatever exists"), run the staged pipeline:

```
# 1. analyze + retrieve candidates
python3 scripts/analyze.py "the user's request, in their words" --top 5

# 2. AI decision (plan.py strips any attestation the AI emits)
python3 scripts/plan.py --content "the new content" --candidates '<stage-1 JSON>'

# 3. Hash Check 1 + policy verdict
python3 scripts/execute.py prepare --decision '<decision JSON>'   # stamps _before_hash
python3 scripts/policy.py   --decision '<decision JSON>'           # proceed or halt_and_ask_user

# 4. show the diff and ask the user
python3 scripts/diff.py --decision '<decision JSON>'

# 5. Hash Check 2 + execute (carry your consent as "confirmed": true)
python3 scripts/execute.py apply --decision '<decision JSON (with _before_hash) + "confirmed": true>'
```

Returns an `operation_id`. For `MOVE`/`RENAME` onto an existing file, also add
`"overwrite_confirmed": true`. `plan.py` strips `confirmed`/`requires_confirmation`
from AI output, so only your Layer-1 attestation arms the gate.

## The confirmation gate (code-enforced — non-negotiable)

Every confirmable action is refused at **exit 8** (`confirmation_required`)
unless the decision carries `"confirmed": true` (strict boolean) or the CRUD
subcommand passes `--confirmed`. The gate reads `policy.needs_user_confirmation`
— the single source of truth — and ignores the AI's `requires_confirmation`.

| Action | Confirmation | Notes |
|--------|--------------|-------|
| `READ`, `SEARCH` | auto | read-only |
| `CREATE` | **only if target does NOT exist** | target exists → exit 8, needs `--confirmed` (prevents silent overwrite) |
| `APPEND`, `UPDATE` | **must confirm** | modifies existing note |
| `MERGE`, `MOVE`, `RENAME`, `DELETE` | **must confirm** | high-risk, human-in-the-loop |
| `NO_CHANGE` | auto | no mutation |

Never trust the `requires_confirmation` field the AI returns — `plan.py` strips
it; the gate derives the verdict from `action` alone.

## Recovery

```
python3 scripts/rollback.py <operation_id>          # refuses if the vault drifted since
python3 scripts/rollback.py <operation_id> --force   # override (may clobber later edits)
```

Every mutation is transactional: `before_hash` → backup → apply → `after_hash` →
history record. Rollback restores the pre-op state from the backup snapshot.
Backups live in `<vault>/.obsidian-ai/backups/<op_id>/`; history in
`<vault>/.obsidian-ai/history/<op_id>.json`.

## Frontmatter & links

Created/updated notes get YAML frontmatter (`created`/`updated`/`change_summary`/
`summary`/`tags`/`outline`); `created` is preserved on update. Links use
`[[Note Name]]` wikilinks; `MOVE`/`RENAME`/`MERGE` rewrite backlinks accordingly.
