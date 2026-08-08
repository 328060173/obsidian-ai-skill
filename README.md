# 🛡️ Obsidian AI Skill

> **给你的 AI Agent(Claude Code / Cursor / Codex / 千问办公 / workBuddy / 百度搭子等)装上物理级安全缰绳。**
>
> 让 AI 智能检索、整理、创建、修改和合并 Obsidian 知识库,同时防止误删、静默覆盖、路径越界与知识断链。

[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-blue)](#)
[![License](https://img.shields.io/badge/license-Apache--2.0%20%2F%20MIT-green)](#)
[![Zero API Key](https://img.shields.io/badge/API%20Key-NOT%20REQUIRED-brightgreen)](#)

---

## 🔥 为什么需要这个 Skill?

普通的 Agent 可以理解你的需求,但**理解正确 ≠ 执行安全**。

当 Agent 操作真实的 Obsidian Vault 时,一个错误的路径、一次错误的覆盖,甚至一次错误的删除,都可能直接破坏你的知识库。

Obsidian AI Skill 采用一个简单的原则:

> **Agent 负责思考,Python 负责守住安全底线。**

Agent 可以自由理解用户意图、搜索笔记、分析内容和制定修改方案,但真正涉及文件系统的操作,统一交给 Python 安全执行层。

---

## 1. 🛑 物理级防覆写:高危操作强制 Diff

AI 可能判断错误,但执行层不会因为 AI 的判断而绕过安全规则。

对于 `UPDATE`、`DELETE` 等高危操作,**取消一键快捷路径**,强制进入:

```text
prepare  →  policy  →  diff  →  用户明确确认  →  apply
```

在真正修改文件之前,你可以看到实际的变更内容。**没有用户明确确认,就不会执行。**

同时:
- `CREATE` 不允许静默覆盖已有文件(即使带 `--confirmed` 也拒绝,改用 UPDATE)
- `UPDATE` / `APPEND` 不允许静默创建不存在的文件(目标必须存在)
- `DELETE` 必须经过确认
- `MOVE` / `RENAME` 覆盖已有目标需要额外 `--overwrite-confirmed`
- Agent 不能通过伪造 `confirmed` 绕过——必须是严格布尔 `true`,字符串/数字/列表全拒

---

## 2. 🔒 Vault 沙盒:Agent 不能随意访问你的电脑

所有文件操作都受到 Vault 根目录限制。Python 执行层会阻止:
- `../` / `..\` 路径穿越
- Vault 外部文件访问(绝对路径如 `/etc/passwd`、`C:\Windows`)
- 指向 Vault 外部的符号链接 / junction
- 未配置 Vault 时的任何文件操作(不会静默用默认路径)

```text
Agent 想操作某文件
      ↓
Python Safety Layer(路径校验 + 操作校验)
      ↓
允许 / 拒绝(exit 4 vault_error)
```

**安全不是靠 Agent "记住规则",而是由代码强制执行。** Agent 不扫描你的电脑找 vault——不知道就问用户。

---

## 3. 🔄 事务级备份与安全回滚

每次修改都会生成唯一的 `operation_id`,记录 `before_hash` → 备份快照 → `after_hash` → history。

改错了?一句 *"撤回刚才的操作"*:

```bash
python3 scripts/rollback.py <operation_id>
```

系统带**漂移检测(Drift Detection)**:若文件在操作之后又被编辑过,直接回滚会覆盖新修改——系统拒绝并提示,只有用户明确同意才用 `--force`。不是简单的 Ctrl+Z,而是带状态校验的安全回滚。

> MOVE / RENAME / MERGE 的回滚是精确反向(含 backlink 回滚),不留孤儿文件。

---

## 4. 🔗 Obsidian 知识图谱保护

Obsidian 的价值不仅是 Markdown 文件,更重要的是文件之间的链接关系。

执行 `MOVE` / `RENAME` / `MERGE` 时,执行层自动重写全 Vault 的 `[[Wikilinks]]` 反向链接,降低断链风险。笔记的 YAML Frontmatter(`created` / `updated` / `summary` / `tags` / `outline`)也由执行层统一维护,`created` 更新时保留。

---

## 5. ⚡ 不需要额外配置 AI API

**这是本 Skill 与很多 "AI + Skill" 方案的重要区别。**

你已经在用 Claude Code / Cursor / Codex / 千问办公等 Agent——**宿主 Agent 本身就是 AI**。本 Skill 不需要再配置 DeepSeek / OpenAI / Gemini / Qwen 的 API Key,也不会为了整理一次笔记再额外调用一个 LLM(拒绝 Token "套娃消费")。

```text
用户自然语言
   ↓
宿主 AI Agent(理解 / 搜索 / 分析 / 决策)
   ↓
Python Safety Layer(校验 + 确认 + 备份)
   ↓
Obsidian Vault
```

- 不需要额外 API Key
- 不产生第二套 LLM 调用
- 不增加额外 AI 服务依赖

---

# 🧠 核心设计理念

**Agent 负责"聪明":** 理解自然语言、搜索相关笔记、阅读上下文、判断哪些笔记相关、决定创建/更新/合并/移动、生成修改内容。

**Python 负责"安全":** Vault 路径隔离、路径穿越防护、操作合法性校验、CREATE/UPDATE 语义隔离、Confirmation Gate、Diff、Backup、Hash/Drift Detection、Rollback、操作记录。

> **Prompt 是软约束,代码是硬约束。** 让 Agent 决定"应该做什么",让代码决定"什么可以做"。

---

# ⚙️ 与普通 Obsidian Skill 的区别

| 能力 | 普通文件型 Skill | Obsidian AI Skill |
|---|---|---|
| 自然语言理解 / 搜索 / 读写笔记 / Agent 自主分析 | ✅ | ✅ |
| 统一 Python 执行层 | ❌ | ✅ |
| Vault 沙盒隔离 | 依赖 Agent | **代码强制** |
| CREATE 防覆盖 | 依赖 Agent | **代码强制**(永不覆盖) |
| UPDATE/APPEND 目标必须存在 | 依赖 Agent | **代码强制** |
| 高危操作 Diff | 通常没有 | **支持** |
| 用户确认门 | 依赖 Prompt | **代码强制** |
| 修改前备份 + Operation ID + Rollback | 通常没有 | **支持** |
| Drift Detection | 通常没有 | **支持** |
| Wikilink 反向链接保护 | 不一定 | **支持** |
| 外部 AI API | 可能需要 | **不需要** |

---

# 🚀 极简工作流

用户只需自然地告诉 Agent:

> "把我今天的会议记录整理一下,合并到项目笔记里。"

```text
搜索相关笔记 → 阅读候选 → 分析生成方案
      ↓
Python 校验(prepare + policy)
      ↓
生成 Diff 展示给用户 → "确认执行吗?"
      ↓
用户确认 → 安全执行 → 返回 operation_id
```

用户不需要学复杂的文件命令。

---

# 📦 核心命令

| 脚本 | 作用 |
|---|---|
| `config.py` | 配置与 Vault 检查(`show` / `set vault_path`) |
| `execute.py` | 读取 / 搜索 / 创建 / 修改 / 移动 / 删除 / 合并 + `prepare` / `apply` |
| `policy.py` | 安全策略判断(哪些动作需确认) |
| `diff.py` | 生成修改预览(never writes) |
| `rollback.py` | 安全回滚(带 drift 检测) |
| `backup.py` / `history.py` | 修改备份 / 操作历史 |

**所有写操作统一经过执行层**,Agent 不直接碰 Vault 文件。

---

# 🛡️ 安全四原则

1. **不猜** — 不知道 Vault 在哪就问用户;不扫描用户电脑找 vault。
2. **不绕** — Agent 不能绕过 Python 执行层直接改 Vault。
3. **不静默覆盖** — 已有文件不会被 CREATE 静默覆盖;不存在的文件不会被 UPDATE/APPEND 静默创建。
4. **不未经确认执行高危修改** — DELETE/UPDATE 强制 Diff → 用户确认 → apply。

---

# 🌍 跨平台

支持 macOS / Windows / Linux。Vault 用对应平台绝对路径:

```
macOS:   /Users/username/Documents/MyVault
Windows: C:\Users\username\Documents\MyVault
Linux:   /home/username/Documents/MyVault
```

Windows 下若 `python3` 不可用,改用 `python`。命令行传 JSON 用 `--decision-file`(避 cmd 单引号问题)。

---

# 📥 安装与配置

**Requirements:** Python 3.10+(纯标准库,无需 `pip install`)。PyYAML 可选(有则更健壮,无则用内置解析器)。

**配置(只一项):**
```bash
python3 scripts/config.py set vault_path "$HOME/Documents/MyVault"
python3 scripts/config.py show            # 确认 Vault configured: YES
```

`config.json` schema:

| Key | Purpose |
|---|---|
| `vault_path` | Absolute path to your vault root. |

(旧版的 `ai.*` 字段已废弃——宿主 agent 自带 AI,无需外部 key。保留仅为兼容旧 config。)

Env override:`OBSIDIAN_AI_SKILL_VAULT_PATH` 胜过 config.json。

---

# 🔧 Quickstart

```bash
# 基础读写搜索(免确认)
python3 scripts/execute.py search "kernel scheduling"
python3 scripts/execute.py create "notes/Ideas.md" --content "A new idea." --summary "ideas"
python3 scripts/execute.py read   "notes/Ideas.md"

# 追加 / 移动 / 改名 / 合并(需 --confirmed,可 rollback)
python3 scripts/execute.py append "notes/Ideas.md" --content "more" --confirmed
python3 scripts/execute.py move   "notes/Ideas.md" "archive/Ideas.md" --confirmed
python3 scripts/execute.py merge  "notes/Old.md" "notes/New.md" --confirmed

# DELETE / UPDATE 没有一键快捷路径 —— 走两阶段(强制 Diff 让用户喊停):
echo '{"action":"DELETE","target":"notes/x.md"}' > /tmp/dec.json
python3 scripts/execute.py prepare --decision-file /tmp/dec.json
python3 scripts/policy.py          --decision-file /tmp/dec.json   # halt_and_ask_user
python3 scripts/diff.py            --decision-file /tmp/dec.json   # 给用户看
# 用户确认后加 "confirmed": true 再 apply:
python3 scripts/execute.py apply    --decision-file /tmp/dec.json
```

**回滚:**
```bash
python3 scripts/rollback.py op_20260807_231637_7a4e71          # 漂移则拒绝
python3 scripts/rollback.py op_20260807_231637_7a4e71 --force   # 强制(需用户明确同意)
```

运行时产物在 `<vault>/.obsidian-ai/`:`backups/<op_id>/`(快照)+ `history/<op_id>.json`(记录)。

---

# 🎯 适合谁?

如果你:长期用 Obsidian、有大量 Markdown 笔记、用 Claude Code / Cursor / Codex 等 Agent、希望 AI 帮整理知识库、又不希望 AI 直接拥有"随便改文件"的权限——**这个 Skill 就是为你准备的。**

> **让 AI 保持聪明,但让文件操作保持克制。**

---

## ⭐ 架构一图

```text
                AI Agent
          ┌─────────────────┐
          │ 理解 / 搜索 / 分析 / 决策 │
          └────────┬────────┘
                   ↓
          ┌─────────────────┐
          │ Python Safety Layer │
          │ 路径隔离 / Policy / Diff │
          │ Backup / Hash / Rollback │
          └────────┬────────┘
                   ↓
             Obsidian Vault
```

> **让 Agent 决定"应该做什么",让代码决定"什么可以做"。**

详见 [SKILL.md](SKILL.md)(Agent 行为准则)与 [AUDIT_REPORT.md](AUDIT_REPORT.md)(七轮审计)。

---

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
