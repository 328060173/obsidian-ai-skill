# obsidian-ai-skill

An Agent Skill for managing a local [Obsidian](https://obsidian.md) vault, doing
everything in the safest way practically possible — every mutation is hash-guarded,
backed up, and reversible.

**AI assists in organizing your knowledge, but AI never owns the final modification
authority or the low-level execution strategy.** The project is split into four strictly
decoupled layers; mutations are hash-guarded, backed up, and reversible.

```
Layer 1  SKILL.md                  ← Agent talks to you, shows the plan, asks confirmation
Layer 2  scripts/ai/*.py           ← pure LLM compute; never touches your files
Layer 3  scripts/policy.py         ← hardcoded rule matrix; gates every mutation
Layer 4  scripts/execute.py …      ← the only writer; hash-check, backup, rollback
```

## 中文简介

一个用**尽可能安全的方式**管理本地 [Obsidian](https://obsidian.md) 笔记库的 Agent Skill。

核心理念:**AI 帮你整理知识,但 AI 永不拥有最终修改权,也不碰底层文件操作。**
所有改动都经四层管道,带哈希校验、自动备份、事务回滚——改错了能一键撤回。

适合谁用:
- 用 Obsidian 记笔记,想让 AI 帮忙自动整理、合并相关笔记
- 但不放心让 AI 直接改文件,要有确认、能回滚、防误删
- 给 Claude Code / Cursor / 通义千问等 Agent 装上,用自然语言操作笔记库

主要能力:
- 基础增删改查:create / read / search / append / update / delete / move / rename / merge
- 智能两阶段:AI 分析意图 → 出决策 → 你看 diff 确认 → 执行(任何改动都需你点头)
- 安全护栏:路径穿越防护、危险操作强制确认、AI 不能自签确认、CREATE 不许隐式覆盖
- 事务可逆:每个操作有 `operation_id`,rollback 精确恢复(含 backlink 回滚)
- 数据完整:CRLF / 代码块 / wikilink / 表格 / 中文 emoji 全程不破坏

无需 `pip install`,纯 Python 标准库,装上就能用。配一个大模型(DeepSeek / 通义千问 /
豆包 / Gemini / 本地 Ollama,任选)即可开启智能整理;不配也能用基础增删改查。

详见 [SKILL.md](SKILL.md) 与 [AUDIT_REPORT.md](AUDIT_REPORT.md)。


## Requirements

- Python 3.10+ (uses only the standard library; **no `pip install` required**).
  - PyYAML is used if present (faster, more robust YAML); otherwise a built-in
    minimal frontmatter handler is used automatically.
- An Obsidian vault directory on disk.
- *(Optional)* An API key + endpoint for any OpenAI-compatible LLM provider, to enable
  the smart two-stage merge flow. Without it, basic read/search/create/edit still work.

## Configuration (`config.json` — no shell files to edit)

The skill records its own config in `config.json` at the skill root (gitignored). You do
**not** edit `.zshrc` / `.bash_profile`. Drive `scripts/config.py` instead:

```bash
python3 scripts/config.py set vault_path  "$HOME/Documents/MyVault"
python3 scripts/config.py set ai.base_url "https://api.deepseek.com/v1/chat/completions"
python3 scripts/config.py set ai.model    "deepseek-chat"
python3 scripts/config.py set ai.api_key  "sk-xxxxxxxx"
python3 scripts/config.py test            # verify connectivity + auth + model name
python3 scripts/config.py show            # print current config (api_key masked)
```

`config.json` schema:

| Key | Default | Purpose |
|-----|---------|---------|
| `vault_path` | `~/Documents/Obsidian Vault` | Absolute path to your vault root. |
| `ai.base_url` | *(unset)* | OpenAI-compatible `/chat/completions` URL. |
| `ai.model` | *(unset)* | Model name (or Ark endpoint id for Doubao). |
| `ai.api_key` | *(unset)* | Bearer token. All three `ai.*` must be set to enable AI. |

Any OpenAI-compatible endpoint works — DeepSeek, Qwen DashScope, Doubao Ark, OpenAI,
local Ollama (`http://localhost:11434/v1/chat/completions`), etc. See
`config.example.json` for ready-to-copy values.

**Env overrides** (optional, CI / temporary; prefix `OBSIDIAN_AI_SKILL_`):
`OBSIDIAN_AI_SKILL_VAULT_PATH`, `OBSIDIAN_AI_SKILL_AI_BASE_URL`,
`OBSIDIAN_AI_SKILL_AI_MODEL`, `OBSIDIAN_AI_SKILL_AI_API_KEY`. These win over `config.json`.

## Quickstart

```bash
# basic CRUD works with NO AI provider configured
python3 scripts/execute.py search "kernel scheduling"
python3 scripts/execute.py create "notes/Ideas.md" --content "A new idea." --summary "ideas"

# smart two-stage flow (needs ai.base_url/model/api_key set via config.py)
python3 scripts/analyze.py "add a note about today's meeting and link related project notes" --top 5
python3 scripts/plan.py --content "Meeting notes…" --candidates '<stage-1 candidates JSON>'
python3 scripts/execute.py prepare --decision '<decision JSON>'
python3 scripts/policy.py   --decision '<decision JSON>'
python3 scripts/diff.py     --decision '<decision JSON>'      # review with the user
python3 scripts/execute.py apply --decision '<decision JSON with _before_hash>'
```

## The safety model in one paragraph

Before any write, the executor records the target file's SHA256 (**Hash Check 1**) during
`prepare`. You then review the diff and confirm. At `apply`, the executor re-reads the
file (**Hash Check 2**); if the hash changed because you edited the file by hand in the
meantime, it **aborts and writes nothing**. Otherwise it backs up the original, applies
the change, and records a transaction. If you dislike the result, `rollback.py <op_id>`
restores the pre-op state.

## Policy matrix

| Action | Behavior |
|--------|----------|
| `READ`, `SEARCH` | Auto-execute. |
| `CREATE` | Suggested; no forced confirmation. |
| `APPEND`, `UPDATE` | Requires explicit user confirmation. |
| `MERGE`, `MOVE`, `RENAME`, `DELETE` | **High-risk** — human-in-the-loop consent required. |

The Policy layer derives this **only from the action** and ignores any
`requires_confirmation` value the AI emits.

## Recovery

```bash
python3 scripts/rollback.py op_20260807_231637_7a4e71
```

Runtime artifacts live inside your vault under `.obsidian-ai/`:
- `backups/<op_id>/` — physical snapshots of every file touched by the operation.
- `history/<op_id>.json` — `{operation_id, timestamp, action, target_files, before_hash, after_hash, status}`.

Rollback refuses to run if the vault has drifted since the operation (current hash ≠ the
recorded `after_hash`); pass `--force` to override.

## Project layout

```
obsidian-ai-skill/
├── SKILL.md                  # Agent prompt (Layer 1)
├── README.md                 # this file
├── config.example.json       # sample config (copy to config.json or use config.py)
└── scripts/
    ├── ai/
    │   ├── base.py              # AIProvider ABC + JSON-schema validation (Layer 2)
    │   ├── _http.py             # shared OpenAI-compatible HTTP client (stdlib)
    │   ├── openai_compatible.py # single generic provider (base_url+model+api_key)
    │   └── router.py            # configured-or-not; AIUnavailable when incomplete
    ├── analyze.py            # Stage 1: analyze + candidate retrieval
    ├── plan.py               # Stage 2: decision + patch
    ├── policy.py             # Layer 3: permission matrix
    ├── diff.py               # unified-diff display (never writes)
    ├── execute.py            # Layer 4: atomic hash-guarded writer (only writer)
    ├── backup.py             # physical snapshots
    ├── history.py            # transaction log
    ├── rollback.py           # reverse an operation by id
    ├── vault.py              # path resolution + traversal guard
    ├── frontmatter.py        # YAML frontmatter (fixed schema)
    ├── config_store.py       # config.json read/write + env overrides
    ├── config.py             # config CLI: show/get/set/test
    └── util.py               # hashing + operation-id
```

## Acknowledgements

The base note-taking skill is derived from
[Nous Research's hermes-agent](https://github.com/NousResearch/hermes-agent)
(note-taking/obsidian skill, MIT License). Many thanks to Nous Research for the
upstream work.

Everything beyond that base — the four-layer safety architecture, the
AI/Policy/Executor pipeline, the hash-guarded transaction system with backup &
rollback, the code-layer confirmation gate, schema validation, and the
multi-round audit hardening — is original to this project.

## Author

**xpd** · speeddong@outlook.com

License: Apache-2.0 (this project) · MIT (upstream hermes-agent skill, retained
as required). See [LICENSE](LICENSE) for the full notices.

## Buy the author a coffee ☕

If this skill saved you time, a coffee is very welcome — WeChat pay:

![WeChat pay](https://costx.ouu365.com/web-official/wei_chat_pay.jpg)

## Another project by the author

If browser-tab hoarding is your problem too, try **Tab Master (浏览器标签大师)** —

- **Tab backup** — archive all open tabs in one click; survive reinstall / new machine
- **Auto backup** — background session saving; recover even after a crash or power loss
- **One-click "call it a day"** — collapse & save all tabs, resume tomorrow
- Four views (tile / list / icon / tree), smart sort & grouping
- State-aware (playing / muted / unsaved form), custom marks, focus mode, bulk ops
- Bilingual (中/EN), Mac & Windows

🌐 Official site: <https://www.ouu365.com> · search「浏览器标签大师」on the Chrome / Edge
extension store.
