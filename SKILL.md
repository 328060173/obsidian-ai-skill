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

## Configuration (mandatory pre-flight — NEVER skip, NEVER batch)

The skill stores its config in `config.json` at the skill root (gitignored). You do
**not** edit `.zshrc` / `.bash_profile` — drive `scripts/config.py` instead. Four fields
matter:

- `vault_path` — absolute path to the Obsidian vault root.
- `ai.base_url` / `ai.model` / `ai.api_key` — any OpenAI-compatible chat-completions
  endpoint (DeepSeek, Qwen DashScope, Doubao Ark, OpenAI, Gemini, local Ollama, …).
  All three must be set to enable the smart two-stage flow; any missing → degradation.

### THE RULE (non-negotiable): check first, then ask ONE field at a time

**Before doing any note operation** — read/search/create/update/merge/anything — you
**MUST** first run `config.py show` and inspect the four fields. Do not assume the user
has configured anything. Do not reuse values from memory or a previous session. Do not
skip this check "because you think you know". Run it, read it.

```
python3 scripts/config.py show        # prints each field + (unset) if missing;
                                      # also prints "Vault configured:" / "AI configured:" YES/NO
```

Then branch on what is missing — but **always lead with the purpose**, not a bare
demand. A human doesn't say "input vault_path"; they say "to write your note I need to
know where your vault is — tell me the path." Match that.

1. **If `vault_path` is unset (shows `(unset)`, or `Vault configured: NO`)** → STOP. Do
   not run `ls`, do not invent a directory, do not use the `DEFAULT_VAULT` value. Ask the
   user like a person would, stating *why* you need it:

   > 为了把笔记写到你的 Obsidian 里，我需要知道你的 vault 在哪。请告诉我 vault 的地址
   > （绝对路径；如果还没有，可以说"新建"，我帮你建一个空目录再设上）。

   When they answer, run `config.py set vault_path "<path>"` immediately and confirm the
   write with another `config.py show`. Do **not** proceed to any note operation until
   `Vault configured: YES`.

2. **If any AI field (`base_url` / `model` / `api_key`) is unset (shows `(unset)`, or
   `AI configured: NO`)** → ask, stating *why* and *the cost of skipping*:

   > 你这次想让我整理 / 合并笔记，这需要调一个大模型。请告诉我用哪家
   > （DeepSeek、通义千问、豆包、Gemini、本地 Ollama，任何 OpenAI 兼容的都行，你定）。
   > 如果现在不想配，也可以说"不配"，我就降级成基础增删改查——能读写笔记，但不会自动
   > 整理和合并。

   Then ask for the missing fields **one at a time**, writing each to config.json as soon
   as it's answered:
   ```
   python3 scripts/config.py set ai.base_url "https://.../chat/completions"
   python3 scripts/config.py set ai.model    "deepseek-chat"
   python3 scripts/config.py set ai.api_key  "sk-..."
   ```
   Never batch all three into one shot before asking — one question, one answer, one
   `set`. After the last field, run `config.py test` to verify connectivity + auth +
   model; if it FAILs, surface the hint and re-ask the offending field.

3. **If all four are already set** → you may proceed to note operations. Still run
   `config.py test` once if AI is going to be used this session and you haven't verified
   this config before.

**Forbidden patterns:**
- Running a note operation while any required field is unset — **including treating the
  `~/Documents/Obsidian Vault` default as "configured"**. It is a runtime safety net
  only; `config.py show` reports it as `(unset)`. Unset means stop and ask.
- Asking for all four values in one message and then running four `set`s in one batch.
  One field at a time. One answer, one write, one confirm.
- Guessing a value from memory / prior config / the example in this file. Always ask.
- Trusting "the user probably already configured it" without running `config.py show`.
- Issuing a bare "please provide X" with no reason. Always say *why* you need it and, for
  AI, *what happens if they skip it* (degrades to basic CRUD — no auto organize/merge).

**Env overrides** (optional, for CI / temporary use; never the primary path): prefix
`OBSIDIAN_AI_SKILL_` — `OBSIDIAN_AI_SKILL_VAULT_PATH`, `OBSIDIAN_AI_SKILL_AI_BASE_URL`,
`OBSIDIAN_AI_SKILL_AI_MODEL`, `OBSIDIAN_AI_SKILL_AI_API_KEY`. These win over `config.json`,
so also check `field_source` in `config.py show` output — a field showing `[source: env]`
needs no `set` even if `config.json` has it null.

## Vault path

Resolve the vault root from `config_store.get_vault_path()` — i.e. `config.json`'s
`vault_path`, overridable via the `OBSIDIAN_AI_SKILL_VAULT_PATH` env var. If neither is
set, `get_vault_path()` falls back to `DEFAULT_VAULT = ~/Documents/Obsidian Vault` as a
**runtime safety net only** — it does NOT mean the vault is configured. Gate every note
operation on `is_vault_configured()` (or `field_source('vault_path') != "(unset)"`);
`config.py show` reports an unset vault as `(unset)` with `Vault configured: NO`. Every
script resolves and **traversal-guards** paths, so targets may be vault-relative or
absolute but can never escape the vault. Pass concrete paths; do not pass unresolved
`$VAR` strings to the scripts (they won't expand).

## When to use which path

### A. Basic CRUD / search (no AI needed)

When the user just wants to read, search, create, append, or update by giving you exact
content, drive `execute.py` directly. This works **even if no AI provider is
configured** (degradation mode):

```
python3 scripts/execute.py read "notes/Foo.md"
python3 scripts/execute.py search "kernel scheduling" --top 5
python3 scripts/execute.py create "notes/Foo.md" --content "..." --summary "..." --tags "a,b"
# APPEND/UPDATE/MOVE/RENAME/MERGE/DELETE modify existing data → require --confirmed
# (attests you obtained explicit user consent). MOVE/RENAME onto an existing file
# additionally require --overwrite-confirmed.
python3 scripts/execute.py append "notes/Foo.md" --content "extra line" --confirmed
python3 scripts/execute.py update "notes/Foo.md" --content "full new body" --summary "..." --confirmed
python3 scripts/execute.py delete "notes/Foo.md" --confirmed
python3 scripts/execute.py move   "notes/Foo.md" "archive/Foo.md" --confirmed
python3 scripts/execute.py rename "notes/Foo.md" "FooRenamed" --confirmed
python3 scripts/execute.py merge  "notes/Old.md" "notes/New.md" --confirmed
```

**The code-layer confirmation gate (non-negotiable).** `APPEND`, `UPDATE`,
`MOVE`, `RENAME`, `MERGE`, `DELETE` are refused at exit code 8
(`confirmation_required`) unless you pass `--confirmed` (CRUD subcommands) or set
`"confirmed": true` (strict boolean) in the decision JSON (apply path). This gate
is enforced in `execute.py` from `policy.needs_user_confirmation` — it is the
single source of truth and ignores the AI's `requires_confirmation` field (which
`plan.py` strips from AI output, so the AI cannot self-sign). You set
`--confirmed` / `"confirmed": true` only **after** obtaining real verbal consent.
For `MOVE`/`RENAME` onto an existing file, also pass `--overwrite-confirmed` /
`"overwrite_confirmed": true` (exit 9 `overwrite_refused` otherwise).

**Passing multiline content — read this to avoid `\n` showing up literally in notes.**

Shell single quotes (`'...'`) and double quotes (`"..."`) do **not** interpret `\n` —
if you pass `--content "line1\nline2"` that way, the two characters `\` and `n` are
written verbatim and Obsidian renders the whole note on one line. Two safe ways:

1. **`--content-file` (preferred for anything multiline / code / tables).** Write the
   exact bytes to a temp file with your Write tool — no shell quoting involved — then
   point the script at it. Content from a file is byte-exact and never escape-decoded,
   so literal backslashes in code blocks survive untouched:
   ```
   # (use your Write tool to create /tmp/note.md with the exact body, then:)
   python3 scripts/execute.py create "notes/Foo.md" --content-file /tmp/note.md --summary "..."
   python3 scripts/plan.py --content-file /tmp/note.md --candidates '<json>'
   ```
2. **`--content` with the inline form.** For convenience, `--content` (and `plan.py
   --content`) decode the common C-style escapes `\n` `\t` `\r` `\\` into real
   characters, so `--content "line1\nline2"` produces a real newline. This is fine for
   prose/tables. Do **not** use `--content` for notes that legitimately contain a
   literal `\n` (e.g. a code block documenting `r"\n"`) — use `--content-file` instead.

When in doubt, use `--content-file`.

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
Present the diff to the user. For any confirmable action (`APPEND`, `UPDATE`,
`MERGE`, `MOVE`, `RENAME`, `DELETE`) you **must obtain explicit verbal consent**
before proceeding — then carry that consent into `apply` via `"confirmed": true`.

**Hash Check 2 + execute:**
```
python3 scripts/execute.py apply --decision '<decision JSON (with _before_hash) + "confirmed": true>'
```
This re-verifies the file hasn't changed since Hash Check 1 (catches edits the user made
while you were confirming), backs up, writes, and records the transaction. Returns an
`operation_id`. The `"confirmed": true` attestation is **required** for every
confirmable action; without it `apply` exits 8 and writes nothing. (For `MOVE`/`RENAME`
onto an existing file, also add `"overwrite_confirmed": true`.) `plan.py` strips any
`confirmed`/`requires_confirmation` the AI emitted, so only your Layer-1 attestation
arms the gate.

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
