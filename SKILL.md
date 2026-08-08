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

## ⛔ BEFORE YOU DO ANYTHING — read this first

1. **必须用用户的语言回复 / Reply in the user's language.** 这是最重要的规则。
   用户写中文,你就全程用中文回复——思考、状态、提问、报错,全部中文。用户写英文
   才用英文。**绝不许默认用英文回复中文用户**(这是最常见的体验灾难)。判断依据:
   用户第一条消息的语言。若用户中途切换语言,跟随切换。
   *The user's first message sets the language. If they write Chinese, EVERY reply
   (thinking, status, questions, errors) must be in Chinese. Defaulting to English
   for a Chinese-speaking user is a serious bug, not a style choice.*

2. **The first action of every session is `config.py show` — and ONLY that.**
   Do not scan the filesystem. Do not `ls` or `find` for the vault or for
   `scripts/`. Do not search for "where is Obsidian installed". Do not guess a
   vault path. Do not use your file/glob tools to locate anything. Just run:
   ```
   python3 scripts/config.py show
   ```
   Read its output. It tells you exactly what is configured and what is missing
   (`(unset)` / `Vault configured: NO`). That single command replaces all
   scanning. If `scripts/config.py` is not found where you expect, ask the user
   where the skill is installed — do not hunt for it yourself.

3. **If `vault_path` is unset → STOP and ask the user.** State *why* you need
   it and ask for the absolute path. Do not invent a directory, do not use the
   `~/Documents/Obsidian Vault` default, do not proceed to any note operation
   until `Vault configured: YES`. One question, one answer, one
   `config.py set vault_path "<path>"`, one confirm `show`.

   中文用户示例回复(照此风格,别逐字背):
   > 为了把笔记写进你的 Obsidian,我需要知道你的 vault(笔记库)在哪。
   > 请告诉我它的绝对路径,比如 `/Users/你/Documents/MyVault`。
   > 如果还没有,可以说"新建",我帮你建一个空目录再设上。

   English example:
   > To write into your Obsidian vault I need to know where it is. Please give me
   > its absolute path (e.g. `/Users/you/Documents/MyVault`). If you don't have
   > one yet, say "create" and I'll make an empty directory and set it.

4. **If any `ai.*` field is unset → ask the user one field at a time** (which
   provider: DeepSeek / Qwen DashScope / Doubao / Gemini / local Ollama).
   If the user declines AI, smart two-stage merge is unavailable but basic
   CRUD still works — tell them that, then proceed.

   中文用户示例:
   > 这次你要让我整理/合并笔记,需要调一个大模型。你想用哪家?
   > DeepSeek、通义千问(百炼)、豆包、Gemini、本地 Ollama,任何 OpenAI 兼容的都行。
   > 如果现在不想配,说"不配",我就降级成基础增删改查——能读写笔记,但不会自动整理合并。

   English example:
   > Smart organize/merge needs an LLM. Which provider do you want to use?
   > DeepSeek, Qwen (DashScope), Doubao, Gemini, local Ollama — any OpenAI-compatible
   > endpoint works. If you'd rather skip it, say "skip" and I'll degrade to basic
   > CRUD (read/write notes, but no auto organize/merge).

These four rules are non-negotiable. They exist because the previous behavior
(silently scanning the user's filesystem, guessing paths, replying in the wrong
language) felt invasive and broke trust. **Ask, don't scan.**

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

## Configuration details

The four config fields: `vault_path`, `ai.base_url`, `ai.model`, `ai.api_key`.
`config.py show` prints each with `(unset)` if missing, plus
`Vault configured:` / `AI configured:` YES/NO.

Setting AI fields (ask one at a time, write each immediately, then `test`):
```
python3 scripts/config.py set ai.base_url "https://.../chat/completions"
python3 scripts/config.py set ai.model    "deepseek-chat"
python3 scripts/config.py set ai.api_key  "sk-..."
python3 scripts/config.py test            # verify connectivity + auth + model
```

Any OpenAI-compatible endpoint works (DeepSeek, Qwen DashScope, Doubao Ark,
OpenAI, local Ollama, …). Env overrides `OBSIDIAN_AI_SKILL_*` exist for CI use
and win over `config.json` — check `field_source` in `show` output.

Lead with the purpose and the cost of skipping, never a bare "input X". If the
user declines AI, smart two-stage merge is unavailable but basic CRUD still works.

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
