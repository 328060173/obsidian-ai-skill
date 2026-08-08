---
name: obsidian-ai-skill
description: Manage an Obsidian vault with a four-layer pipeline that maximizes safety — AI proposes, Policy gates, the Executor writes with hash checks and rollback.
platforms: [linux, macos, windows]
---

# Obsidian AI Skill

Read, search, create, and edit notes in an Obsidian vault, doing everything in
the safest way practically possible. **Safety is enforced by the Python scripts,
not by this file.** This file only tells you *which script to call when*; the
scripts themselves refuse dangerous operations regardless of what you or the AI
claim.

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
   > 请告诉我它的绝对路径,比如 macOS `/Users/你/Documents/MyVault`,
   > 或 Windows `C:\Users\你\Documents\MyVault`。
   > 如果还没有,可以说"新建",我帮你建一个空目录再设上。

   English example:
   > To write into your Obsidian vault I need to know where it is. Please give me
   > its absolute path (e.g. `/Users/you/Documents/MyVault` on macOS, or
   > `C:\Users\you\Documents\MyVault` on Windows). If you don't have one yet, say
   > "create" and I'll make an empty directory and set it.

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

**Cross-platform note:** Commands below use `python3`. On Windows, if `python3`
is not recognized, use `python` instead (the official installer registers `python`).
Paths may be Unix (`/Users/.../Vault`) or Windows (`C:\Users\...\Vault`) — both
work everywhere. For passing JSON on the command line, prefer `--decision-file
<path>` over inline `--decision '<json>'`: single quotes don't work in Windows
`cmd.exe` (use `--decision-file` to avoid shell-quoting issues entirely).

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

When the user gives exact content (not natural language to "organize"), drive
`execute.py` directly. This works with no AI configured (degradation mode).

**Read-only (no confirmation, auto-execute):**
```
python3 scripts/execute.py read   "notes/Foo.md"
python3 scripts/execute.py search "kernel scheduling" --top 5
```

**CREATE — no confirmation ONLY if the target does not exist.** If the target
file already exists, CREATE is treated as an overwrite and is refused (exit 8)
unless you pass `--confirmed` after getting explicit user consent. Never silently
overwrite a note:
```
python3 scripts/execute.py create "notes/Foo.md" --content "..." --summary "..." --tags "a,b"
# if notes/Foo.md already exists → exit 8; re-run with --confirmed (or use UPDATE)
```

**Modify existing data — ALWAYS requires `--confirmed`, and the target must EXIST.**
APPEND/UPDATE/DELETE/MOVE/RENAME/MERGE all mutate existing notes. You must obtain
the user's explicit verbal consent FIRST, then pass `--confirmed` (which attests
that consent). If you run these without `--confirmed` the executor refuses
(exit 8) and writes nothing — this is a code-layer hard gate, not a suggestion.
APPEND/UPDATE additionally require the target to already exist — they will NOT
silently create a new file (exit 5 `target_not_found`); use CREATE for a new note:
```
python3 scripts/execute.py append  "notes/Foo.md" --content "..." --confirmed   # Foo.md must exist
python3 scripts/execute.py update  "notes/Foo.md" --content "..." --summary "..." --confirmed   # Foo.md must exist
python3 scripts/execute.py delete  "notes/Foo.md" --confirmed
python3 scripts/execute.py move    "notes/Foo.md" "archive/Foo.md" --confirmed
python3 scripts/execute.py rename  "notes/Foo.md" "FooRenamed" --confirmed
python3 scripts/execute.py merge   "notes/Old.md" "notes/New.md" --confirmed
```

**Overwrite case for MOVE/RENAME:** if the destination already exists, the
command is refused (exit 9 `overwrite_refused`) even with `--confirmed`. To
overwrite, you need **both** `--confirmed` AND `--overwrite-confirmed`, and only
after the user explicitly agreed to overwrite (both the source and destination
are backed up, so rollback can restore either):
```
python3 scripts/execute.py move "notes/src.md" "notes/existing.md" --confirmed --overwrite-confirmed
```

**How to pass multiline content:**
- Prefer `--content-file <path>` — write the exact body to a temp file with your
  Write tool (no shell quoting), then point the script at it. Byte-exact, never
  escape-decoded. Use this for anything multiline, especially code blocks.
- The inline `--content "..."` decodes `\n`/`\t`/`\r`/`\\` to real chars for
  convenience (so `--content "a\nb"` produces a real newline). Do NOT use it for
  notes that legitimately contain a literal `\n` (e.g. a code block showing
  `r"\n"`) — use `--content-file` there. See `execute.py --help` for the detail.

### B. Smart two-stage flow (AI proposes, you confirm)

When the user gives natural language like *"add this meeting note and merge it
with whatever exists"* or *"整理一下这周的日记和相关的笔记"*, run the staged
pipeline. **You must follow this exact sequence — do not skip steps.**

**Stage 1 — analyze + retrieve candidates.** Pass the user's request in their
own words. Returns AI analysis (keywords/topics/tags/search_queries) plus the
Top N candidate notes (path + body + score):
```
python3 scripts/analyze.py "the user's request, in their words" --top 5
```

**Stage 2 — AI decision.** Pass the new content and the candidates from Stage 1.
`plan.py` strips any `confirmed`/`requires_confirmation` the AI emits (so the AI
cannot self-sign). Returns a decision JSON `{action, target, content, ...}`
where `action ∈ {CREATE, APPEND, UPDATE, MERGE, NO_CHANGE, MOVE, DELETE, RENAME}`.
Write the Stage-1 candidates JSON to a temp file (with your Write tool) and pass
`--candidates-file` — avoids shell-quoting issues with large JSON on Windows cmd:
```
python3 scripts/plan.py --content "the new content" --candidates-file /tmp/cands.json
```
Write plan's decision output to a file too (e.g. `/tmp/decision.json`); Stages 3-5
read it via `--decision-file` (cross-platform — no single-quote JSON on the CLI):
```
python3 scripts/plan.py ... > /tmp/decision.json     # (or write via your tool)
```
If the decision is `NO_CHANGE`, stop and tell the user the content is already
well-represented — nothing to do.

**Stage 3 — Hash Check 1 + Policy verdict.** `prepare` stamps `_before_hash`
(so `apply` can later detect if the user edited the file mid-flow). `policy.py`
returns `proceed` (auto) or `halt_and_ask_user` (needs confirmation, derived
from `action` alone — it ignores the AI's `requires_confirmation`):
```
python3 scripts/execute.py prepare --decision-file /tmp/decision.json   # stamps _before_hash
python3 scripts/policy.py   --decision-file /tmp/decision.json           # proceed or halt_and_ask_user
```
(`prepare` rewrites the file with `_before_hash` stamped in.)

**Stage 4 — Show the diff, then ASK THE USER.** If policy says
`halt_and_ask_user` (i.e. any of APPEND/UPDATE/MERGE/MOVE/RENAME/DELETE, or
CREATE onto an existing file), you MUST show the diff and obtain explicit verbal
consent before executing. Do not apply on your own:
```
python3 scripts/diff.py --decision-file /tmp/decision.json
```
Present the diff to the user in their language. Ask clearly: *"这样可以吗?确认执行?"*
Only after the user says yes do you proceed to Stage 5.

**Stage 5 — Hash Check 2 + execute.** Carry the user's consent as
`"confirmed": true` (strict boolean). Edit `/tmp/decision.json` (which now has
`_before_hash` from Stage 3) to add `"confirmed": true`, then apply via
`--decision-file`. The executor re-verifies the file hasn't changed since Stage 3
(catches edits the user made while you were confirming), backs up, writes, and
records the transaction. Returns an `operation_id`:
```
python3 scripts/execute.py apply --decision-file /tmp/decision.json
```
For `MOVE`/`RENAME` onto an existing file, also add `"overwrite_confirmed": true`
to the decision file (after the user explicitly agreed to overwrite). `plan.py`
already stripped any `confirmed`/`requires_confirmation` the AI emitted, so only
your Layer-1 attestation arms the gate.

**If apply returns `hash_mismatch` (exit 3):** the user edited the file while you
were confirming. Do NOT retry blindly. Tell the user the file changed, show the
new state, and ask whether to redo the analysis.

## The confirmation gate (code-enforced — non-negotiable)

Every confirmable action is refused at **exit 8** (`confirmation_required`)
unless the decision carries `"confirmed": true` (strict boolean) or the CRUD
subcommand passes `--confirmed`. The gate reads `policy.needs_user_confirmation`
— the single source of truth — and ignores the AI's `requires_confirmation`.

| Action | Confirmation | Notes |
|--------|--------------|-------|
| `READ`, `SEARCH` | auto | read-only |
| `CREATE` | **only if target does NOT exist** | target exists → exit 8, needs `--confirmed` (prevents silent overwrite) |
| `APPEND`, `UPDATE` | **must confirm; target must EXIST** | modifies an existing note; target missing → exit 5 `target_not_found` (will NOT silently create — use CREATE for a new note) |
| `MERGE`, `MOVE`, `RENAME`, `DELETE` | **must confirm** | high-risk, human-in-the-loop |
| `NO_CHANGE` | auto | no mutation |

Never trust the `requires_confirmation` field the AI returns — `plan.py` strips
it; the gate derives the verdict from `action` alone.

## Path & file safety (code-enforced)

Every path the user or AI gives is resolved inside the vault root and
**traversal-guarded** by `vault.resolve` in code — this fires regardless of what
SKILL.md says. So you do not need to police paths yourself, but you should know
the behavior so you can explain refusals to the user:

- Paths may be vault-relative (`"notes/Foo.md"`) or absolute — macOS
  (`"/Users/.../vault/notes/Foo.md"`) or Windows (`"C:\\Users\\...\\vault\\notes\\Foo.md"`,
  forward slashes `C:/Users/.../vault/notes/Foo.md` also work). All are fine as
  long as they resolve inside the vault.
- `../` or `..\` traversal (`"../../etc/passwd"`, `"..\\..\\etc"`), absolute
  paths outside the vault (`"/etc/passwd"`, `"C:\\Windows\\system32"`), and
  symlinks/junctions pointing outside the vault are all refused with **exit 4
  `vault_error`**. The file is never touched.
- Do not pass unresolved `$VAR` shell strings — they won't expand.
- If the user asks to read/write something outside the vault, tell them plainly:
  *"这个路径在你的笔记库外面,为了安全我不能操作。"* Do not attempt it.

## Recovery (rollback)

Every mutation is transactional: `before_hash` → backup snapshot → apply →
`after_hash` → history record. Each returns an `operation_id` — **always tell the
user the `operation_id` after a mutation**, so they (or you) can roll it back.

**How to get the op_id to roll back:**
- Every `apply` / CRUD mutation prints `operation_id` in its JSON output.
- If the user says "撤回刚才那个 / undo the last thing" and you don't have the
  op_id in context, look in `<vault>/.obsidian-ai/history/` — the most recent
  `op_*.json` file (by mtime) is usually it. Read it to confirm the action/target
  match what the user means, then roll it back.

**Roll back an operation:**
```
python3 scripts/rollback.py <operation_id>
```
This restores every target file from its backup snapshot (or deletes it, for
files the op created). For MOVE/RENAME it does a precise reverse move (source
restored, destination removed or restored to its pre-op content, backlinks
reversed) — no orphan files. For MERGE it restores the absorbed note and
reverts the survivor + backlinks.

**Drift refusal:** rollback refuses (exit 2) if a target's current hash no longer
matches the op's `after_hash` — meaning the vault changed since the op (the user
edited something after). This protects later edits from being clobbered. Tell the
user: *"那次操作之后文件又被改过了,直接回滚会覆盖后来的修改。确认要强制回滚吗?"*
Only if the user explicitly says yes, use `--force`:
```
python3 scripts/rollback.py <operation_id> --force   # may clobber later edits — explicit override
```

**What rollback cannot undo:** a rollback is itself a history entry; you can
roll back a rollback the same way. But rollback does not restore notes that were
deleted by a rollback's `--force` if they had unsaved later edits — `--force` is
a deliberate override. Encourage the user to check the diff before forcing.

Backups live in `<vault>/.obsidian-ai/backups/<op_id>/`; history in
`<vault>/.obsidian-ai/history/<op_id>.json`.

## Frontmatter & links

Created/updated notes get YAML frontmatter (`created`/`updated`/`change_summary`/
`summary`/`tags`/`outline`); `created` is preserved on update. Links use
`[[Note Name]]` wikilinks; `MOVE`/`RENAME`/`MERGE` rewrite backlinks accordingly.
