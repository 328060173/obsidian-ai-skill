---
name: obsidian-ai-skill
description: Manage an Obsidian vault with a safety-first, four-layer pipeline — AI proposes, Policy gates, the Executor writes with hash checks and rollback.
platforms: [linux, macos, windows]
---

# Obsidian AI Skill

Use this skill to **read, search, create, and edit** notes in an Obsidian vault with a
strict safety model. The guiding principle is non-negotiable:

> **AI assists in organizing knowledge, but AI never owns the final modification
> authority or the low-level execution strategy.**

You (the Agent) talk to the user and orchestrate. You do **not** write note files
directly with file tools — every mutation goes through `scripts/execute.py`, which
enforces hash checks, backups, and a transaction log.

## The four layers (do not cross them)

| Layer | Module | Responsibility |
|------|--------|----------------|
| 1 — Interaction | `SKILL.md` (this file) | Talk to the user, show plans, ask confirmation. |
| 2 — AI Analysis | `scripts/ai/*.py` | Pure LLM compute. Turns natural language into decision JSON. **Never touches the filesystem.** |
| 3 — Policy / Safety | `scripts/policy.py` | Hardcoded rule matrix. Decides if confirmation is needed, from `action` only. **Ignores the AI's `requires_confirmation`.** |
| 4 — Executor | `scripts/execute.py`, `backup.py`, `history.py`, `rollback.py` | The only writer. Hash-guarded atomic pipeline + backups + rollback. |

Lower layers never call higher layers. The AI layer has no `os`/`open`/`pathlib` imports.

## Configuration (first-time setup — no shell files to edit)

The skill stores its config in `config.json` at the skill root (gitignored). You do
**not** edit `.zshrc` / `.bash_profile` — drive `scripts/config.py` instead, and the
skill records everything itself. Two fields matter:

- `vault_path` — absolute path to the Obsidian vault root.
- `ai.base_url` / `ai.model` / `ai.api_key` — any OpenAI-compatible chat-completions
  endpoint (DeepSeek, Qwen DashScope, Doubao Ark, OpenAI, local Ollama, …). All three
  must be set to enable the smart two-stage flow; any missing → degradation mode.

To configure during a conversation, ask the user for the values, then run:
```
python3 scripts/config.py set vault_path  "/Users/.../MyVault"
python3 scripts/config.py set ai.base_url "https://api.deepseek.com/v1/chat/completions"
python3 scripts/config.py set ai.model    "deepseek-chat"
python3 scripts/config.py set ai.api_key  "sk-..."
python3 scripts/config.py test            # sends a minimal request to verify connectivity + auth + model
python3 scripts/config.py show            # prints current config (api_key masked) + each field's source
```
`config.py test` is the fastest way to answer "is the model configured correctly?" — it
reports OK with the model's response, or FAIL with a targeted troubleshooting hint
(401/403 → bad key; 404 → wrong base_url or model name; timeout → unreachable).

**Env overrides** (optional, for CI / temporary use; never the primary path): prefix
`OBSIDIAN_AI_SKILL_` — `OBSIDIAN_AI_SKILL_VAULT_PATH`, `OBSIDIAN_AI_SKILL_AI_BASE_URL`,
`OBSIDIAN_AI_SKILL_AI_MODEL`, `OBSIDIAN_AI_SKILL_AI_API_KEY`. These win over `config.json`.

## Vault path

Resolve the vault root from `config_store.get_vault_path()` — i.e. `config.json`'s
`vault_path` (default `~/Documents/Obsidian Vault`), overridable via the
`OBSIDIAN_AI_SKILL_VAULT_PATH` env var. Every script resolves and **traversal-guards**
paths, so targets may be vault-relative or absolute but can never escape the vault. Pass
concrete paths; do not pass unresolved `$VAR` strings to the scripts (they won't expand).

## When to use which path

### A. Basic CRUD / search (no AI needed)

When the user just wants to read, search, create, append, or update by giving you exact
content, drive `execute.py` directly. This works **even if no AI provider is
configured** (degradation mode):

```
python3 scripts/execute.py read "notes/Foo.md"
python3 scripts/execute.py search "kernel scheduling" --top 5
python3 scripts/execute.py create "notes/Foo.md" --content "..." --summary "..." --tags "a,b"
python3 scripts/execute.py append "notes/Foo.md" --content "extra line"
python3 scripts/execute.py update "notes/Foo.md" --content "full new body" --summary "..."
python3 scripts/execute.py delete "notes/Foo.md"          # high-risk: get explicit consent first
python3 scripts/execute.py move   "notes/Foo.md" "archive/Foo.md"
python3 scripts/execute.py rename "notes/Foo.md" "FooRenamed"
python3 scripts/execute.py merge  "notes/Old.md" "notes/New.md"
```

### B. Smart two-stage flow (AI proposes, you confirm)

When the user gives natural language like *"add this meeting note and merge it with
whatever exists"*, run the staged pipeline. **You must follow this exact sequence:**

**Stage 1 — analyze + retrieve candidates:**
```
python3 scripts/analyze.py "the user's request, in their words" --top 5
```
Returns `{analysis: {keywords, topics, tags, search_queries}, candidates: [{path, body, score}]}`.

**Stage 2 — AI decision:**
```
python3 scripts/plan.py --content "the new content" --candidates '<candidates JSON from stage 1>'
```
Returns a decision JSON: `{action, target, content, ...}` where `action ∈
{CREATE, APPEND, UPDATE, MERGE, NO_CHANGE, MOVE, DELETE, RENAME}`.

**Hash Check 1 + Policy gate:**
```
python3 scripts/execute.py prepare --decision '<decision JSON>'   # stamps _before_hash (Hash Check 1)
python3 scripts/policy.py   --decision '<decision JSON>'           # verdict: proceed or halt_and_ask_user
```

**Show the diff and ask the user** (only if `requires_confirmation` is true):
```
python3 scripts/diff.py --decision '<decision JSON>'
```
Present the diff to the user. For high-risk actions (`MERGE`, `MOVE`, `RENAME`,
`DELETE`) you **must obtain explicit verbal consent** before proceeding.

**Hash Check 2 + execute:**
```
python3 scripts/execute.py apply --decision '<decision JSON (with _before_hash)>'
```
This re-verifies the file hasn't changed since Hash Check 1 (catches edits the user made
while you were confirming), backs up, writes, and records the transaction. Returns an
`operation_id`.

## The Policy matrix (hardcoded — your source of truth)

| Action | Confirmation | High-risk |
|--------|--------------|-----------|
| `READ`, `SEARCH` | auto | no |
| `CREATE` | suggest only, no forced confirm | no |
| `APPEND`, `UPDATE` | **must confirm** | no |
| `MERGE`, `MOVE`, `RENAME`, `DELETE` | **must confirm — human-in-the-loop** | **yes** |
| `NO_CHANGE` | auto | no |

Never trust the `requires_confirmation` field the AI returns — always run it through
`policy.py`, which derives the verdict from `action` alone.

## Recovery

If anything went wrong (wrong content, accidental merge), roll back by operation id:
```
python3 scripts/rollback.py <operation_id>          # refuses if the vault drifted since
python3 scripts/rollback.py <operation_id> --force   # override (may clobber later edits)
```
Backups live in `<vault>/.obsidian-ai/backups/<op_id>/`; the transaction log is
`<vault>/.obsidian-ai/history/<op_id>.json`.

## Frontmatter & links

- Every created/updated note gets YAML frontmatter: `created`, `updated`,
  `change_summary`, `summary`, `tags`, `outline`. On update, `created` is preserved and
  `updated` is bumped.
- Inter-note links use `[[Note Name]]` wikilinks. `MOVE`/`RENAME` rewrite backlinks
  `[[old]]→[[new]]`; `MERGE` repoints the absorbed note's inbound links to the survivor,
  then deletes the absorbed note.

## Degradation

If any of `ai.base_url` / `ai.model` / `ai.api_key` is unset, `analyze.py` and `plan.py`
exit with code 7 and a clear message pointing to `config.py set ai.*`. Tell the user
smart two-stage merge is unavailable and use path A (basic CRUD), or offer to configure
the AI provider via `config.py` and run `config.py test`.
