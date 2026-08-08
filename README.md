# obsidian-ai-skill

An Agent Skill for managing a local [Obsidian](https://obsidian.md) vault, doing
everything in the safest way practically possible — every mutation is hash-guarded,
backed up, and reversible.

**The host agent (Claude Code / Codex / Cursor / 通义千问 …) does all analysis and
decision-making; Python enforces safety (confirmation gate, path guard, backup,
rollback).** No external LLM API key is needed — the host agent IS the LLM.

```
Host Agent (you)              ← analyzes intent, searches, reads, decides
   ↓ generates decision JSON
Python (execute.py + policy)  ← validates, gates, backs up, writes, rolls back
   ↓
Vault
```

## 中文简介

一个用**尽可能安全的方式**管理本地 [Obsidian](https://obsidian.md) 笔记库的 Agent Skill。

核心理念:**宿主 Agent(你)负责分析决策,Python 负责安全执行。** 不需要配外部大模型——
宿主 agent 本身就是大模型。所有改动带哈希校验、自动备份、事务回滚——改错了能一键撤回。

适合谁用:
- 用 Obsidian 记笔记,想让 AI 帮忙自动整理、合并相关笔记
- 但不放心让 AI 直接改文件,要有确认、能回滚、防误删
- 给 Claude Code / Cursor / 通义千问等 Agent 装上,用自然语言操作笔记库

主要能力:
- 增删改查:create / read / search / append / update / delete / move / rename / merge
- 宿主 agent 自己分析意图 + 检索 + 决策,Python 校验 + 确认 + 执行
- 安全护栏:路径穿越防护、危险操作强制确认、CREATE 永不覆盖、UPDATE/APPEND 目标必须存在
- 事务可逆:每个操作有 `operation_id`,rollback 精确恢复(含 backlink 回滚)
- 数据完整:CRLF / 代码块 / wikilink / 表格 / 中文 emoji 全程不破坏

无需 `pip install`,纯 Python 标准库,无需配 API key,装上就能用。

详见 [SKILL.md](SKILL.md) 与 [AUDIT_REPORT.md](AUDIT_REPORT.md)。


## Requirements

- Python 3.10+ (uses only the standard library; **no `pip install` required**).
  - PyYAML is used if present (faster, more robust YAML); otherwise a built-in
    minimal frontmatter handler is used automatically.
- An Obsidian vault directory on disk.
- A host agent that loads SKILL.md (Claude Code, Codex, Cursor, 通义千问, etc.).
  **No external LLM API key needed** — the host agent does all analysis.

## Configuration (`config.json` — no shell files to edit)

The skill records its own config in `config.json` at the skill root (gitignored). You do
**not** edit `.zshrc` / `.bash_profile`. Drive `scripts/config.py` instead:

```bash
python3 scripts/config.py set vault_path "$HOME/Documents/MyVault"
python3 scripts/config.py show            # print current config
```

`config.json` schema:

| Key | Default | Purpose |
|-----|---------|---------|
| `vault_path` | `~/Documents/Obsidian Vault` | Absolute path to your vault root. |

(Older versions had `ai.*` fields for a built-in LLM; those are now ignored — the host
agent does all analysis. They're kept in config.json only for backward compatibility.)

**Env override** (optional, CI / temporary): `OBSIDIAN_AI_SKILL_VAULT_PATH` wins over
`config.json`.

## Quickstart

```bash
python3 scripts/execute.py search "kernel scheduling"
python3 scripts/execute.py create "notes/Ideas.md" --content "A new idea." --summary "ideas"

# for a merge/organize decision, the host agent writes a decision JSON, then:
python3 scripts/execute.py prepare --decision-file /tmp/decision.json
python3 scripts/policy.py   --decision-file /tmp/decision.json
python3 scripts/diff.py     --decision-file /tmp/decision.json      # review with the user
python3 scripts/execute.py apply --decision-file /tmp/decision.json   # add "confirmed": true after user consents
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
| `CREATE` | Only if target does NOT exist; otherwise refused (use UPDATE). |
| `APPEND`, `UPDATE` | Requires explicit user confirmation; target must exist. |
| `MERGE`, `MOVE`, `RENAME`, `DELETE` | **High-risk** — human-in-the-loop consent required. |

The Policy layer derives this **only from the action**.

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
├── SKILL.md                  # Agent prompt (host agent reads this)
├── README.md                 # this file
├── config.example.json       # sample config (copy to config.json or use config.py)
└── scripts/
    ├── execute.py            # the only writer; CRUD + prepare/apply; hash-check, backup, rollback
    ├── policy.py             # permission matrix (which actions need confirmation)
    ├── diff.py               # unified-diff display (never writes)
    ├── backup.py             # physical snapshots
    ├── history.py            # transaction log
    ├── rollback.py           # reverse an operation by id
    ├── vault.py              # path resolution + traversal guard
    ├── frontmatter.py        # YAML frontmatter (fixed schema)
    ├── config_store.py       # config.json read/write + env overrides
    ├── config.py             # config CLI: show/get/set (vault_path only)
    └── util.py               # hashing + operation-id + line-ending-preserving IO
```

## Acknowledgements

The base note-taking skill is derived from
[Nous Research's hermes-agent](https://github.com/NousResearch/hermes-agent)
(note-taking/obsidian skill, MIT License). Many thanks to Nous Research for the
upstream work.

Everything beyond that base — the safety architecture, the policy/executor pipeline,
the hash-guarded transaction system with backup & rollback, the code-layer
confirmation gate, and the multi-round audit hardening — is original to this project.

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
