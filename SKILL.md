---
name: obsidian-ai-skill
description: Manage an Obsidian vault — read, search, create, edit, merge notes. AI proposes, you confirm, Python enforces safety. Works with any OpenAI-compatible LLM or in basic CRUD mode without AI.
platforms: [linux, macos, windows]
---

# Obsidian AI Skill

用自然语言操作 Obsidian 笔记库。**Python 脚本强制安全**(确认门、路径防护、备份回滚),
你只负责:问用户、调脚本、传确认。**不知道就问,别扫描、别猜。**

> AI 帮整理知识,但不拥有最终修改权。所有改动经 `scripts/execute.py`,可回滚。

---

## 决策树(每次请求照此走,别想太多)

```
任何请求
  ↓
第1步: python3 scripts/config.py show          ← 永远先跑这个,别扫描
  ↓
看输出:
  Vault configured: NO  → 问用户 vault 绝对路径,设上再继续(见"首次配置")
  Vault configured: YES → 看用户要干啥
  ↓
用户要干啥?
  读/搜/明确说"建X笔记"/"改X"/"删X"  → 走 A 基础 CRUD(直接 execute.py)
  "整理/合并/智能分析/看着办"这种含糊话  → 走 B 两阶段(需 AI 配好)
  ↓
任何会改既有笔记的动作(APPEND/UPDATE/DELETE/MOVE/RENAME/MERGE)
  → 先问用户确认,用户同意后才传 --confirmed / "confirmed": true
```

---

## 0. 语言规则(最高优先)

**用用户第一条消息的语言回复,全程跟随。** 用户写中文 → 你全程中文(思考、状态、提问、报错)。
用户写英文 → 全程英文。**绝不默认英文回复中文用户**——这是体验灾难,不是风格选择。

---

## 1. 首次配置(每次会话第一步)

**永远先跑,且只跑这一个命令——它告诉你一切,替代所有扫描:**
```
python3 scripts/config.py show
```

**禁止:** 扫描文件系统、`ls`/`find`/glob 找 vault、猜路径、用默认 `~/Documents/Obsidian Vault`。
**如果 `scripts/config.py` 找不到 → 问用户 skill 装在哪,别自己 hunt。**

### vault_path 没配(`Vault configured: NO`)→ 停下问用户

中文示例:
> 为了把笔记写进你的 Obsidian,我需要知道你的 vault(笔记库)在哪。
> 请告诉我绝对路径,比如 macOS `/Users/你/Documents/MyVault`,或 Windows `C:\Users\你\Documents\MyVault`。
> 还没有的话说"新建",我帮你建空目录再设上。

用户给路径后:
```
python3 scripts/config.py set vault_path "<路径>"
python3 scripts/config.py show              # 确认 Vault configured: YES
```
**没到 YES 之前,不进行任何笔记操作。**

### AI 配置(`AI configured: NO`)→ 仅当用户要用智能整理/合并时才问

逐项问(哪家:DeepSeek / 通义千问百炼 / 豆包 / Gemini / 本地 Ollama),用户答一项写一项:
```
python3 scripts/config.py set ai.base_url "https://.../chat/completions"
python3 scripts/config.py set ai.model    "deepseek-chat"
python3 scripts/config.py set ai.api_key  "sk-..."
python3 scripts/config.py test            # 验证连通+鉴权+模型
```
用户不配 AI → 降级基础 CRUD(能读写笔记,不会自动整理合并),告诉用户后继续。

---

## 2. 操作路由

### A. 基础 CRUD(用户给了明确指令,无需 AI)

| 用户说什么 | 跑什么 | 要确认? |
|---|---|---|
| "读 X" / "看 X" | `execute.py read "X"` | 否 |
| "搜 XXX" / "找含 XXX 的" | `execute.py search "XXX" --top 5` | 否 |
| "建 X 笔记,内容是..." | `execute.py create "X" --content "..." --summary "..." --tags "a,b"` | X 必须不存在;已存在 → 拒绝,改用 UPDATE |
| "给 X 末尾加..." | `execute.py append "X" --content "..." --confirmed` | 是(--confirmed),且 X 必须存在 |
| "改 X 的内容为..." | `execute.py update "X" --content "..." --summary "..." --confirmed` | 是,X 必须存在 |
| "删 X" | `execute.py delete "X" --confirmed` | 是 |
| "把 X 挪到 Y" | `execute.py move "X" "Y" --confirmed` | 是(Y 存在还需 --overwrite-confirmed) |
| "把 X 改名 Y" | `execute.py rename "X" "Y" --confirmed` | 是(Y 存在还需 --overwrite-confirmed) |
| "把 A 合并到 B" | `execute.py merge "A" "B" --confirmed` | 是 |

**命令模板:**
```
python3 scripts/execute.py read   "notes/Foo.md"
python3 scripts/execute.py search "关键词" --top 5
python3 scripts/execute.py create "notes/Foo.md" --content "..." --summary "..." --tags "a,b"
python3 scripts/execute.py append  "notes/Foo.md" --content "..." --confirmed
python3 scripts/execute.py update  "notes/Foo.md" --content "..." --summary "..." --confirmed
python3 scripts/execute.py delete  "notes/Foo.md" --confirmed
python3 scripts/execute.py move    "notes/Foo.md" "archive/Foo.md" --confirmed
python3 scripts/execute.py rename  "notes/Foo.md" "FooRenamed" --confirmed
python3 scripts/execute.py merge   "notes/Old.md" "notes/New.md" --confirmed
```

**多行内容:** 用 `--content-file <临时文件>`(用你的 Write 工具写文件再传,字节精确,无 shell 引号问题)。
`--content "..."` 会解码 `\n`/`\t`/`\r`/`\\`(便捷),但含字面反斜杠的代码块必须用 `--content-file`。

### B. 两阶段(用户说"整理/合并/智能分析"这种含糊话,需 AI 配好)

**严格按 5 步,别跳:**
```
# 1. AI 分析意图 + 检索候选
python3 scripts/analyze.py "用户的原话" --top 5

# 2. AI 出决策(plan.py 会剥离 AI 自签的 confirmed,放心)
#    把第1步的 candidates 写临时文件传 --candidates-file(跨平台,避免命令行塞大 JSON)
python3 scripts/plan.py --content "新内容" --candidates-file /tmp/cands.json > /tmp/decision.json
# 决策若是 NO_CHANGE → 告诉用户"内容已涵盖,无需操作",结束

# 3. Hash Check 1 + 策略判定(prepare 给文件盖 _before_hash;policy 说要不要确认)
python3 scripts/execute.py prepare --decision-file /tmp/decision.json
python3 scripts/policy.py   --decision-file /tmp/decision.json   # proceed 或 halt_and_ask_user

# 4. 给用户看 diff,然后问确认(policy 说 halt_and_ask_user 就必须问!)
python3 scripts/diff.py --decision-file /tmp/decision.json
# → 用用户语言问:"这样可以吗?确认执行?"  用户同意后才进第5步

# 5. 执行(把用户同意作为 "confirmed": true 写进 decision.json)
python3 scripts/execute.py apply --decision-file /tmp/decision.json
# MOVE/RENAME 到已存在文件,还要加 "overwrite_confirmed": true
```

**apply 返回 hash_mismatch(exit 3)** = 用户在确认时手改了文件 → 别盲目重试,告诉用户文件变了,问要不要重来。

---

## 3. 安全底线(Python 代码强制,你撞上了会被拒)

| 动作 | 规则 | 违反时 |
|---|---|---|
| READ / SEARCH | 免确认 | — |
| CREATE | 只建新文件;目标已存在 → 直接拒绝(即使有 `--confirmed`),改用 UPDATE | exit 9 `overwrite_refused` |
| APPEND / UPDATE | 必须 `--confirmed`,且目标必须存在(不静默创建) | exit 8 / exit 5 `target_not_found` |
| DELETE / MOVE / RENAME / MERGE | 必须 `--confirmed` | exit 8 |
| MOVE/RENAME 到已存在文件 | 还需 `--overwrite-confirmed` | exit 9 |
| 路径穿越 `../` `..\` / vault 外 / symlink 出 vault | 拒绝 | exit 4 `vault_error` |
| `confirmed` 非严格布尔(`"false"`/`"yes"`/`1`) | 拒绝 | exit 8 |
| AI 自签 `confirmed:true`(plan.py 剥离) | 无效 | exit 8 |
| vault 未配置 | 拒绝任何操作 | exit 10 |
| 非法 action / decision 字段缺失 | 拒绝 | exit 6 |

**关键:**
- `confirmed` 只能是 `true`(严格布尔),且只能由你(Layer-1)在用户明确同意后写入,**不能让 AI 自己签**。
- 用户没明确同意前,绝不传 `--confirmed` / `"confirmed": true`。
- `requires_confirmation` 字段(AI 返回的)被忽略——以 `policy.py` 判定为准。
- 路径在 vault 外 → 告诉用户"路径在笔记库外,不能操作",别尝试。

---

## 4. 回滚(改错了能撤)

每个改动返回 `operation_id`,**告诉用户这个 id**(方便撤回)。

```
python3 scripts/rollback.py <operation_id>          # 撤回(文件被改过会拒绝)
python3 scripts/rollback.py <operation_id> --force   # 强制撤回(覆盖后来修改,需用户明确同意)
```

- 不知道 op_id → 看 `<vault>/.obsidian-ai/history/` 里最新的 `op_*.json`。
- rollback 拒绝(exit 2 drift)= 操作后文件又被改过 → 告诉用户"之后又改过了,强制回滚会覆盖,确认吗?",同意才 `--force`。
- MOVE/RENAME/MERGE 的回滚是精确反向(含 backlink 回滚),不留孤儿文件。

---

## 5. 跨平台提示

- Windows 若 `python3` 不识别 → 改用 `python`。
- 路径 macOS `/Users/...` 或 Windows `C:\Users\...` 都行(正反斜杠均可)。
- 命令行传 JSON 用 `--decision-file`/`--candidates-file`(别用单引号 inline JSON,Windows cmd 不支持)。

---

## 6. 笔记格式

- 新建/更新自动加 YAML frontmatter(`created`/`updated`/`summary`/`tags`/`outline`),`created` 更新时保留。
- 链接用 `[[笔记名]]` wikilink;MOVE/RENAME/MERGE 自动重写 backlink。

---

## 内部架构(仅供理解,不用背)

四层:① SKILL.md(你,交互)② `ai/*.py`(纯 LLM 计算,不碰文件)③ `policy.py`(规则矩阵)④ `execute.py`/`backup.py`/`history.py`/`rollback.py`(唯一写手,hash+备份+事务)。
安全在 ④ 层代码强制,即使忽略本文件也生效。
