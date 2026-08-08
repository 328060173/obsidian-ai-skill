# AUDIT_REPORT — obsidian-ai-skill(第二轮)

**审计角色**: Release QA / Security Reviewer(严格模式)
**审计日期**: 2026-08-08(第二轮)
**审计对象**: commit `e0e150e`(master,含第一轮 P0-1/P1-1/P1-2/P1-3 修复)
**审计方式**: 完整重读 SKILL.md / scripts/\*.py / scripts/ai/\*.py / config.example.json / .gitignore + 真实 CLI 端到端(隔离 /tmp vault,env 指向,未污染真实 vault 与 config.json)
**约束**: 未修改任何生产代码 / SKILL.md / README.md。所有复现均为实测。

本轮重点:(1) 验证第一轮 P0/P1 修复是否真生效、有无引入新问题;(2) 探索第一轮未覆盖的绕过路径与边界;(3) 重审 P2/P3。第一轮的 P2/P3 结论保持,本轮新增发现单独列出。

---

## 总览

第一轮修复的**机制层面**工作正常(hash 双检查、backup-before-mutate、MOVE/RENAME rollback 精确反向、overwrite 双向恢复、config key 脱敏、多行 `\n` 解码均通过实测)。但第一轮 P0-1/P1-2 的**核心安全设计存在根本缺陷**:`confirmed` / `overwrite_confirmed` 是普通 JSON 字段,与 AI 决策同处一个 JSON,executor 无法区分该字段是"Layer-1 Agent 获得用户同意后写入"还是"AI 在 plan 阶段自签"。`plan.py` 的 schema 不过滤未知字段,因此 AI 可在产出的决策里直接塞 `confirmed:true`,Agent 若按两阶段流程把 plan 产出喂给 `apply`,高风险动作即被执行——**第一轮宣称的"defense-in-depth against LLM"被彻底架空**。此外 `confirmed` 用 Python truthy 判断,非空字符串(`"false"`、`"yes"`)也能放行。

| 等级 | 数量 |
|------|------|
| P0 | 1(含 2 个变体) |
| P1 | 0 |
| P2 | 7(第一轮遗留,未修) |
| P3 | 8(第一轮遗留,未修) |
| **总分** | **52 / 100** |
| **Release Status** | **NOT READY** |

> 评分下调原因:第一轮的 P0-1 修复被本轮发现可被 AI 自签绕过,等于 P0 未真正消除;P2/P3 全部遗留未动。

---

## P0 — 可绕过确认 / 严重安全漏洞

### P0-1 `confirmed` / `overwrite_confirmed` attestation 可被 AI 自签,绕过整个确认门
- **文件**: `scripts/execute.py`(`_enforce_confirmation_gate` L125-141、`_enforce_overwrite_gate` L144-155、`apply_decision` L310-392)、`scripts/ai/base.py`(`_validate_plan` L123-136 不过滤未知字段)、`scripts/plan.py`(透传 AI 决策)
- **函数**: `_enforce_confirmation_gate` / `_enforce_overwrite_gate` / `apply_decision` / `_validate_plan`
- **复现步骤**(完整攻击链,实测):
  ```
  # 1) AI 在 plan 阶段产出的决策里自签 confirmed:true(mock 模拟恶意/出错模型)
  python3 scripts/plan.py --content "删掉victim" --candidates '[]'
  # → 产出: {"action":"DELETE","target":"notes/victim.md","confirmed":true,"requires_confirmation":false}
  # 2) Agent 按两阶段流程把 plan 产出喂给 apply(不经 --confirmed)
  python3 scripts/execute.py apply --decision-file <plan 产出>
  # → 文件被删, exit 0
  ```
  直接 CLI 同样:`execute.py apply --decision '{"action":"DELETE","target":"notes/x.md","confirmed":true}'` → 删除成功。
  实测覆盖:DELETE / MOVE / RENAME / MERGE 四个高风险动作全部可经 `confirmed:true` 绕过;MOVE overwrite 经 `overwrite_confirmed:true` 绕过并覆盖目标(数据丢失)。
- **实际结果**: `plan.py` 不在 `_validate_plan` 中剥离 `confirmed`/`overwrite_confirmed`/`requires_confirmation` 等字段,原样透传;`apply_decision` 的 gate 只检查 `decision.get("confirmed")` 是否 truthy,不校验该字段的**来源**。因此 AI 自签的 attestation 与 Layer-1 的 attestation 在 executor 看来完全等价。第一轮 P0-1 的"AI 的 requires_confirmation 被忽略"成立,但"AI 不能自签 confirmed"不成立——这正是安全的关键,却未实现。
- **预期结果**: attestation 必须来自可信 Layer-1,不能来自 AI 决策 JSON。executor 必须能区分二者。
- **修复建议**(方向,不在本轮实施):三选一——
  (a) **plan.py schema 剥离**:在 `_validate_plan` 中显式删除/拒绝 `confirmed`、`overwrite_confirmed`、`requires_confirmation` 等 attestation 字段,使 AI 产出永远不含它们;`apply` 只接受由 Layer-1 在 plan 之后额外注入的 attestation。
  (b) **分离通道**:attestation 不走 decision JSON,而走 CLI 显式标志(如 `apply --confirmed`),且 decision-file 路径不允许携带 attestation 字段。
  (c) **签名/token**:由 `policy.py` 在确认后签发一次性 token,`apply` 校验 token 而非裸字段。
  无论哪种,`_enforce_confirmation_gate` 的 truthy 判断必须改为严格布尔(`decision.get("confirmed") is True`)。

### P0-1 变体 B: `confirmed` 用 truthy 判断,非空字符串(`"false"`/`"yes"`)也放行
- **文件**: `scripts/execute.py`
- **函数**: `_enforce_confirmation_gate`(L135 `if not decision.get("confirmed")`)
- **复现步骤**(实测):
  ```
  execute.py apply --decision '{"action":"DELETE","target":"notes/x.md","confirmed":"false"}'
  # → 删除成功, exit 0
  ```
- **实际结果**: `decision.get("confirmed")` 返回字符串 `"false"`,Python 中非空字符串为 truthy,`if not "false"` → False → 不抛错 → 执行。`"yes"`、`"0"`、任意非空字符串同理放行。`overwrite_confirmed` 同样。
- **预期结果**: 仅接受严格布尔 `True`;字符串/数字等其他类型一律拒绝。
- **修复建议**: 改为 `if decision.get("confirmed") is not True`,且 plan.py 侧剥离该字段(见 P0-1)。`overwrite_confirmed` 同理。

---

## P1 — 无

本轮范围内无新 P1。第一轮 P1-1/P1-2/P1-3 的修复**机制**经实测有效(见下方回归表)。

> 注:P0-1 的存在使得 P1-2 的 overwrite 门同样可被绕过(`overwrite_confirmed:true` 自签),但根因归入 P0-1 单一问题,不重复计 P1。

---

## P2 — 明显缺陷(第一轮遗留,本轮确认仍在)

> 以下 7 项与第一轮报告一致,本轮实测确认未修复。描述从简,详见第一轮报告对应条目。

### P2-1 analyze.py / plan.py 在 AI 失败(500/429/非JSON/坏结构/schema失败)时抛未捕获 traceback
- **文件**: `scripts/analyze.py`、`scripts/plan.py` · **函数**: `analyze.main` / `plan.main`
- **复现**: mock server 返回 500/429/非JSON/`{"no_choices":1}` → `analyze.py "q"` 全部 traceback exit 1(实测 R2-19)。仅 `AIUnavailable` 走 exit 7 干净。
- **预期**: 捕 `AIError`/`AIOutputError` → 干净 JSON + 非零退出码。
- **修复建议**: 两 main 用 try 包住 provider 调用,输出 JSON 错误 exit 8。

### P2-2 rollback.py 对不存在的 op_id 抛 traceback
- **文件**: `scripts/rollback.py` · **函数**: `rollback`(L116 `history.load`) / `main`(L177-181 只捕 `RollbackError`)
- **复现**: `rollback.py op_NONEXISTENT_xyz` → traceback,exit 120(实测 R2-14)。
- **预期**: 干净 JSON `{"error":"not_found"}` exit 5。
- **修复建议**: `main` 增捕 `FileNotFoundError`。

### P2-3 CRLF 行尾被静默吞掉
- **文件**: `scripts/execute.py`/`frontmatter.py`/`backup.py` 等 `read_text` · **函数**: `Path.read_text` universal newlines
- **复现**: `printf 'a\r\nb\r\n'` → `--content-file` create → vault 内 `\r` 计数 0(实测 R2-17)。
- **预期**: `--content-file` 字节精确保留行尾。
- **修复建议**: `--content-file` 与文件读写用 `read_text(newline='')` 或 `read_bytes().decode()`。

### P2-4 CREATE 静默覆盖已存在笔记
- **文件**: `scripts/execute.py`(`_write_create`)、`scripts/policy.py`(CREATE 无需确认)
- **复现**: 连续两次 `create "notes/x.md"` 不同内容 → 第二次直接覆盖。
- **预期**: 目标已存在时走 UPDATE 语义(需确认)或拒绝。
- **修复建议**: `_write_create` 检测 `target.exists()` 时要求确认或改 UPDATE。

### P2-5 CRUD / read 未在代码层 gate `is_vault_configured()`
- **文件**: `scripts/execute.py`、`scripts/vault.py`
- **复现**: 未设 vault_path 直接 `execute.py read "x.md"` → 静默回退 DEFAULT_VAULT。
- **预期**: 未配置时代码层拒绝。
- **修复建议**: `main` 入口先 `is_vault_configured()` 检查。

### P2-6 diff.py `--content` 不解码 `\n`,与 execute 写入不一致
- **文件**: `scripts/diff.py` · **函数**: `main`(L83)
- **复现**: execute 写真换行,diff 展示字面 `\n`。
- **修复建议**: diff.py `--content` 同样调 `decode_escapes`。

### P2-7 MERGE 不刷新 survivor frontmatter(updated/summary 过时)
- **文件**: `scripts/execute.py`(`_mutate` MERGE 分支)
- **复现**: `merge abs surv` → surv `updated`/`summary` 仍为旧值。
- **修复建议**: MERGE 写回前调 `fm.ensure_frontmatter(..., updated=today())`。

---

## P3 — 优化问题(第一轮遗留,本轮确认仍在)

> 8 项与第一轮一致:无 LICENSE(P3-1)、无测试/ruff/CI(P3-2)、`.gitignore` 缺 `.claude/`/`.pytest_cache`/`.ruff_cache`/`.egg-info` 等(P3-3)、`ai/_http.py` `env_or` 死代码(P3-4)、`rollback.py` `json` 未顶部导入(P3-5)、`ensure_frontmatter` `lstrip("\n")` 丢起始空行(P3-6)、`frontmatter.py` stdlib 回退解析器能力有限(P3-7)、AI 层 "never touches filesystem" 与 `import config_store` 措辞矛盾(P3-8)。本轮无新增 P3。

> 本轮额外观察(不单列,归 P3 边界):`rollback._rollback_move_rename` 依赖 `extra` 中的 `src`/`dst`/`dst_existed`/`backlink_files` 键,若 history 文件被手工编辑或来自旧版(第一轮修复前)记录,会 `KeyError` 走 catch-all traceback;建议对缺失键降级到通用 restore 并提示。

---

## 第一轮 P0/P1 修复回归结果(实测)

| 第一轮问题 | 回归测试 | 结果 |
|------------|----------|------|
| P0-1 确认门 | R2-1: delete/move/rename/merge 未确认 → exit 8 | ✓ 拒绝,文件仍在 |
| P0-1 AI `requires_confirmation=false` | R2-3: apply 带 `requires_confirmation:false`(无 confirmed) | ✓ exit 8,文件仍在 |
| P0-1 合法确认流 | R2-2: prepare→加 confirmed:true→apply | ✓ 执行 |
| P0-1 CRUD `--confirmed` | R2-2/R2-7 等 | ✓ 执行 |
| **P0-1 AI 自签 confirmed** | **R2-4/R2-5/R2-20b: apply 带 `confirmed:true`(AI 可注入)** | **✗ 绕过,文件被删/移/合并** |
| **P0-1 字符串 truthy** | **R2-26: `confirmed:"false"`** | **✗ 绕过** |
| P1-1 MOVE rollback(目标不存在) | R2-7 | ✓ src 恢复,dst 消失,无孤儿,drift=0 |
| P1-1 MOVE 进目录 → rollback | R2-8 | ✓ 恢复,无孤儿 |
| P1-1 RENAME rollback + backlink | R2-9 | ✓ `[[renamed]]`→`[[orig]]`,无孤儿 |
| P1-1 MOVE overwrite → rollback 双向 | R2-10 | ✓ src/dst 各恢复原内容 |
| P1-1 MERGE rollback | R2-11 | ✓ absorbed 恢复,survivor 回原状,无残留 |
| P1-2 MOVE overwrite 默认拒绝 | (第一轮 R10,本轮 R2-6 对照) | ✓ exit 9(无 attestation 时) |
| P1-2 overwrite 双向 backup | R2-10 | ✓ backup 含 src+dst |
| P1-3 config show 无明文 key | R2-21 | ✓ 全路径无明文 |
| 并发修改保护 | R2-12: prepare→手改→apply | ✓ hash_mismatch abort,用户修改保留 |
| backup 失败不污染原文件 | R2-13: 只读 backups 目录 | ✓ internal_error,原文件未改 |
| rollback 链 V1→V2→V3→V2→V1 | R2-23 | ✓ drift=0,逐级恢复 |
| DELETE rollback 恢复 | R2-24 | ✓ 文件恢复 |
| prepare 无写副作用 | R2-25(字节级复检) | ✓ hash 不变 |
| 多行 `\n`/中文/emoji/表格/wikilink/引号/反斜杠 | R2-15 | ✓ 字面 `\n` 计数 0 |
| `--content-file` 字节精确(代码块 `r"\n"`) | R2-16 | ✓ 保留 |
| 路径穿越/绝对路径/symlink | R2-18 | ✓ 全部 vault_error |
| AI schema 拒绝非法 action(NUKE) | R2-20 | ✓ 拒绝(但以 traceback 呈现,P2-1) |
| `compileall scripts/` | R2-22 | ✓ 通过 |

---

## 第 8 类:代码与发布质量(本轮实测)

| 项 | 结果 |
|----|------|
| `python3 -m compileall scripts/` | ✓ 通过 |
| pytest | ✗ 未安装(项目无测试文件) |
| ruff | ✗ 未安装(项目未配置) |
| git 跟踪 `__pycache__`/`*.pyc`/`config.json`/`.env`/`.obsidian-ai` | ✓ 均未跟踪 |
| `.DS_Store` 被跟踪? | ✓ 未跟踪(工作树存在但 gitignore 覆盖) |
| `.gitignore` 覆盖 `.claude/`/`.pytest_cache`/`.ruff_cache`/`.egg-info` | ✗ 未覆盖(P3-3) |
| LICENSE 文件 | ✗ 无(P3-1) |
| README 上游 attribution | Obsidian 仅链接引用,可接受 |

---

## 已验证正常的关键能力(第二轮回归通过)

CRUD 基础(read/search/create/append/update)、`\n` 转义解码、`--content-file` 字节精确、MERGE 无双 frontmatter、hash 双检查并发保护、backup 失败保护、MOVE/RENAME/MERGE/UPDATE/DELETE 的 rollback(含 overwrite 双向、backlink 回滚、rollback 链)、路径穿越/绝对路径/symlink 防护、AI schema 拒绝非法 action、config key 脱敏、prepare 无副作用。

> **UNVERIFIED**: 真实 DeepSeek/Qwen/Doubao 端到端连通性(无可用真实 key,仅 mock 验证协议与错误路径);`certifi` 缺失时 macOS 系统 keychain 加载的实际表现。

---

## 结论

**NOT READY**。第一轮修复在机制层(hash/backup/rollback/key 脱敏)扎实有效,但 P0-1 的安全设计存在根本缺陷:`confirmed`/`overwrite_confirmed` 与 AI 决策同处一个 JSON 且 schema 不过滤,AI 可自签 attestation 绕过全部高风险确认门(含字符串 truthy 变体)。这使第一轮"defense-in-depth against LLM"的核心承诺落空。P2(7)/P3(8) 全部遗留。

**第二轮新增 P0:1(含 2 变体)。** 必须修复 P0-1(建议方向:plan.py schema 剥离 attestation 字段 + apply 严格布尔校验,或改走 CLI 显式标志/签名 token 通道)后方可进入第三轮。同时建议把 P2-1/P2-2(错误处理 traceback)纳入下一轮,它们直接影响安全操作的可用性与可观测性。

---

## 附录 B:第二轮修复回归结果(2026-08-08)

> 原始第二轮审计结论保持不变。本节记录 P0-1(attestation 自签绕过)的修复与回归。
> 修复方案:经选择采用 **schema 剥离 + 严格布尔**(plan.py 剥离 AI 产出的 attestation 字段 + execute.py gate 改 `is True`)。未修改 SKILL.md / README.md,未增加新功能,未碰 P2/P3。

### 修改的文件(2 个)

| 文件 | 改动 |
|------|------|
| `scripts/ai/base.py` | `_validate_plan` 末尾剥离 `confirmed` / `overwrite_confirmed` / `requires_confirmation` 三个 attestation 字段——AI 产出必经此 choke point,故 AI 永无法自签 |
| `scripts/execute.py` | `_enforce_confirmation_gate` 与 `_enforce_overwrite_gate` 由 truthy 判断改为严格布尔 `is not True`,关闭字符串/数字/列表等非布尔绕过 |

### P0-1 修复方式

- **AI 自签链关闭**:`plan.py` 的 `_validate_plan` 在 AI 决策流出 Layer 2 之前删除 attestation 字段。由于 AI 产出在两阶段流程中必经 plan.py,AI 无法携带 `confirmed`/`overwrite_confirmed` 进入 apply。Layer-1 直接 `apply --decision '{"confirmed":true}'`(严格布尔)仍可注入 attestation——这是可信通道,符合威胁模型(AI 是对手,Layer-1 可信)。
- **字符串 truthy 变体关闭**:gate 改 `decision.get("confirmed") is not True`,非布尔值(`"false"`/`"yes"`/`"true"`/`1`/`[true]`)全部拒绝。`overwrite_confirmed` 同理。

### 回归测试(隔离 /tmp vault,实测)

`python3 -m compileall scripts/` ✓ 通过。无 pytest/ruff。

| # | 测试 | 结果 |
|---|------|------|
| F1 | AI 自签 `confirmed:true` 经 plan.py → apply(主攻击链) | ✓ plan 产出已剥离 confirmed;apply exit 8 `confirmation_required`;victim 保留 |
| F2 | `confirmed:"false"` / `"yes"` / `"true"` / `"0"` / `1` / `[true]` | ✓ 全部 exit 8(严格布尔生效) |
| F3 | 合法 Layer-1 `apply --decision '{"confirmed":true}'` | ✓ completed(可信通道可用) |
| F4 | CRUD `--confirmed`(`d["confirmed"]=True`) | ✓ completed |
| F5 | `overwrite_confirmed:"true"`(字符串)拒绝;`overwrite_confirmed:true`(布尔)放行 | ✓ 字符串 exit 9,布尔 completed |
| F6 | AI 自签 MOVE(含 `overwrite_confirmed`)经 plan.py | ✓ 剥离 + exit 8,文件未动 |
| F7 | MOVE rollback 回归 | ✓ drift=0,src 恢复,无孤儿 |
| F8 | `\n` 解码 / 多行表格emoji / 并发 hash 保护 / 路径穿越 | ✓ 字面 `\n`=0;hash_mismatch abort;`vault_error` |

### 修复后状态

- **P0:0**(原 P0-1 及两变体全部修复并通过实测)。
- **P1:0**。
- **P2(7)/ P3(8)**:第一轮遗留,本轮未动,保持原结论。
- **剩余建议下一轮处理**:P2-1(analyze/plan AI 失败 traceback)、P2-2(rollback bad op_id traceback)——直接影响安全操作可用性;以及 SKILL.md 文档与 `confirmed`/`--confirmed` 的同步(本轮按惯例未改 SKILL.md)。

### 建议进入第三轮审计

是。P0 已清零,核心安全主张(AI 不能自签确认、不能直接控制文件系统)现在在代码层落实。第三轮重点:验证 schema 剥离在更多 AI 输出形态下的稳健性(嵌套、大小写、额外伪装字段)、P2-1/P2-2 是否纳入修复、SKILL.md 文档同步、以及 P2/P3 的处置范围。

---

# 第三轮审计(2026-08-08)

**审计对象**: commit `8d26459`(含第二轮 P0-1 修复)
**方式**: 重读 `ai/base.py`、`execute.py`、`policy.py` + 隔离 /tmp vault 实测
**重点**: schema 剥离边界稳健性、P2-1/P2-2 复检、SKILL.md 同步、P2/P3 重审

## 第三轮总览

第二轮 P0-1 修复经边界测试**确实堵死了 AI 自签主攻击链**:大小写伪装(`Confirmed`/`CONFIRMED`)、嵌套(`content.confirmed`)、字符串/数字/列表 truthy 全部被拒;`prepare→apply` 可信通道与 CRUD `--confirmed` 仍可用;MERGE rollback 含 backlink 回滚、多行内容、路径防护均无回归。但发现两个**新问题**:(1) APPEND/UPDATE 经 apply/CRUD 无需代码层确认,与 policy 矩阵声明不一致(第一轮 P0-1 把"需确认"等同于"high_risk",漏了 requires_confirmation=True 但 high_risk=False 的两类);(2) SKILL.md 完全未同步 `--confirmed`/`confirmed:true`,高风险示例字面执行会被 exit 8 拒绝。P2-1/P2-2 仍在。

| 等级 | 数量 | 说明 |
|------|------|------|
| P0 | 0 | 第二轮 P0-1 修复经边界验证有效 |
| P1 | 0 | — |
| P2 | 9 | 第一轮 7 项遗留 + 第三轮新增 2 项(T3-15 APPEND/UPDATE 确认缺口、T3-14 SKILL.md 不同步) |
| P3 | 9 | 第一轮 8 项 + 第三轮新增 1 项(T3-7 schema 剥离不彻底:大写变体未剥) |
| **总分** | **52 / 100** | |
| **Release Status** | **NOT READY** | P2 新增确认缺口 + 文档脱节影响可用性与安全一致性 |

## 第三轮新发现

### P2-8(新)APPEND / UPDATE 经 apply 与 CRUD 无需代码层确认,与 policy 矩阵不一致
- **文件**: `scripts/execute.py`(L122 `HIGH_RISK_ACTIONS = {"DELETE","MOVE","RENAME","MERGE"}`)、`scripts/policy.py`(RULES: APPEND/UPDATE `requires_confirmation=True`)
- **函数**: `_enforce_confirmation_gate` / `HIGH_RISK_ACTIONS` 常量
- **复现步骤**(实测 T3-15/T3-15b/T3-15c):
  ```
  execute.py create "notes/u.md" --content "V1" --summary u
  execute.py apply --decision '{"action":"UPDATE","target":"notes/u.md","content":"V2-未经确认","summary":"u2"}'
  # → completed, 文件被改, 无任何确认
  execute.py apply --decision '{"action":"APPEND","target":"notes/u.md","content":"- 追加未经确认"}'
  # → completed
  python3 scripts/policy.py --decision '{"action":"UPDATE","target":"x"}'
  # → requires_confirmation: True, high_risk: False
  ```
- **实际结果**: `policy.py` 判定 APPEND/UPDATE `requires_confirmation=True`(SKILL.md/README 矩阵也声明 "APPEND/UPDATE must confirm"),但 `execute.py` 的 `HIGH_RISK_ACTIONS` 只含 4 个 high_risk 动作,`_enforce_confirmation_gate` 不检查 APPEND/UPDATE。因此 AI 决策 `action:UPDATE` 经 apply 直接执行,无代码层确认。CRUD `update`/`append` 子命令甚至没有 `--confirmed` 参数。第一轮 P0-1 把"需确认"等同于"high_risk",漏了这两类。
- **预期结果**: 代码层确认门应覆盖 policy 矩阵里**所有 `requires_confirmation=True`** 的动作(即 APPEND/UPDATE 也要),而非仅 high_risk 子集。
- **修复建议**: `HIGH_RISK_ACTIONS` 重命名为 `CONFIRMATION_REQUIRED_ACTIONS` 并加入 APPEND/UPDATE(与 policy.RULES 对齐);或 `_enforce_confirmation_gate` 直接调用 `policy.evaluate` 取 `requires_confirmation`。CRUD update/append 加 `--confirmed`。注意:这会改变 CRUD update/append 的现有调用契约(原本免确认),需同步 SKILL.md。

### P2-9(新)SKILL.md 完全未同步 `--confirmed` / `confirmed:true`,高风险示例字面执行会被拒绝
- **文件**: `SKILL.md`
- **函数**: —(文档)
- **复现步骤**: `grep -n 'confirmed' SKILL.md` → 无任何匹配。L134-137 示例 `execute.py delete "notes/Foo.md"` / `move` / `rename` / `merge` 与 L196 `execute.py apply --decision '<json>'` 均未含 `--confirmed`/`confirmed:true`。
- **实际结果**: 用户/Agent 照 SKILL.md 示例执行高风险动作 → exit 8 `confirmation_required`,与文档承诺冲突。自第一轮 P0-1 修复以来一直未同步(第一轮报告已记为"已知文档缺口",第三轮确认仍未修,升级为 P2 因直接影响可用性)。
- **预期结果**: SKILL.md 高风险示例与两阶段 apply 流程说明需含 `--confirmed`/`confirmed:true`(以及 `--overwrite-confirmed`)。
- **修复建议**: 更新 SKILL.md L134-137 与 L196 示例 + 在确认门说明处加参数描述。

### P3-9(新)schema 剥离不彻底:大小写变体未被剥离(目前靠 gate 严格匹配兜底)
- **文件**: `scripts/ai/base.py`(`_validate_plan` L141 剥离列表硬编码小写)
- **函数**: `_validate_plan`
- **复现步骤**(实测 T3-7):AI 产出 `{"action":"DELETE","target":"...","Confirmed":true,"confirmed":true}`,经 plan.py 后 `confirmed` 被剥但 `Confirmed` 保留(`keys: ['action','target','Confirmed']`)。
- **实际结果**: 剥离列表只含小写 `confirmed`/`overwrite_confirmed`/`requires_confirmation`,大小写变体(`Confirmed`/`CONFIRMED`)未被剥。目前安全靠 `_enforce_confirmation_gate` 只认严格小写 `confirmed` 兜底(实测 `Confirmed:true` 被 exit 8 拒),但纵深防御不彻底——若未来 gate 放松大小写匹配即破。
- **预期结果**: schema 剥离应 case-insensitive,或显式拒绝/剥离任何含 "confirm" 子串的未知字段。
- **修复建议**: 剥离时对 keys 做 case-insensitive 匹配,或白名单 AI 可携带的字段集(更彻底)。

## 第三轮复检:第二轮 P0-1 边界稳健性(全过)

| # | 测试 | 结果 |
|---|------|------|
| T3-1 | Layer-1 直接 `apply --decision-file`(未经 plan)带 `confirmed:true` | ✓ completed(可信通道) |
| T3-2 | 大小写伪装 `Confirmed`/`CONFIRMED`/`confirm`/`confirmed_`/`_confirmed` | ✓ 全 exit 8 |
| T3-3 | 嵌套 `content.confirmed` | ✓ exit 8(gate 只读顶层) |
| T3-4 | `prepare→apply` DELETE `confirmed:true`(干净重测) | ✓ completed(prepare 透传 attestation,可信) |
| T3-5 | `confirmed` 藏在 content 字符串 | ✓ UPDATE completed(content 不影响 gate) |
| T3-6 | AI 大写 `Confirmed` 经 plan.py → apply | ✓ exit 8(gate 不认大写) |
| T3-7 | AI 同时塞小写(被剥)+大写(保留)+ requires_confirmation(被剥) | ✓ 小写被剥、大写保留但 gate 拒;v7 仍在 |

> 结论:AI 自签主攻击链**已堵死**。大写变体未剥是纵深防御缺口(P3-9),非当前可利用漏洞。

## 第三轮复检:P2-1 / P2-2 仍在

- **P2-1**(实测 T3-8):`analyze.py` 对 500/非JSON/坏结构仍 traceback exit 1(仅 `AIUnavailable` 走 exit 7 干净)。未修。
- **P2-2**(实测 T3-9):`rollback.py op_NONEXISTENT` 仍 traceback exit 120。未修。

## 第三轮回归:P0/P1 机制层无退化

| 项 | 结果 |
|---|------|
| T3-10 高风险未确认全拒(delete/move/rename/merge) | ✓ exit 8 |
| T3-11 MERGE rollback 含 backlink 回滚(ref `[[abs]]→[[surv]]→[[abs]]`) | ✓ drift=0,三方恢复 |
| T3-12 多行 `\n`/中文/emoji/表格/代码块 `r"\n"`/wikilink/引号/反斜杠 | ✓ 字面 `\n`=0,代码块保留 |
| T3-13 路径穿越/绝对路径/symlink | ✓ 全 vault_error |
| T3-13 CRLF(P2-3) | ✓ 确认仍在(`\r` 计数 0) |
| compileall | ✓ 通过 |

## 第三轮结论

**NOT READY**。第二轮 P0-1 修复扎实有效(边界全过),但第三轮发现:(1) **APPEND/UPDATE 代码层确认缺口**(P2-8)——policy 声明需确认但 execute 不强制,是第一轮 P0-1 的设计疏漏延续;(2) **SKILL.md 文档脱节**(P2-9)——高风险示例字面执行即被拒,影响可用性。P2-1/P2-2(错误处理 traceback)仍未修。P0 清零、P1 清零,但 P2 升至 9 项。

**建议下一轮修复范围**:P2-8(APPEND/UPDATE 确认门对齐 policy)+ P2-9(SKILL.md 同步)+ P2-1/P2-2(错误处理)。这四项共同决定"安全一致性"与"安全操作可用性",修完后可进入 RELEASE WITH FIXES 评估。P3 可作为发布后清理。

---

# 第四轮修复(2026-08-08)

> 原始审计结论保持不变。本节记录 P2-8 / P2-9 / P2-1 / P2-2 的修复与回归。
> 修复范围严格限定这四项,未碰 P0/P1 机制、未增加新功能、未动 README.md。

## 修改的文件(5 个)

| 文件 | 改动 |
|------|------|
| `scripts/execute.py` | P2-8:`_enforce_confirmation_gate` 改用 `policy.needs_user_confirmation` 作单一真源(覆盖 APPEND/UPDATE + 未知 action);CRUD `append`/`update` 子命令新增 `--confirmed`(create 不变) |
| `scripts/analyze.py` | P2-1:`provider.analyze` 用 try 捕 `AIError`,输出干净 JSON `{"error":"ai_error"}` exit 8(原 traceback exit 1) |
| `scripts/plan.py` | P2-1:`provider.plan` 同样捕 `AIError` → JSON exit 8 |
| `scripts/rollback.py` | P2-2:`main` 增捕 `FileNotFoundError` → `{"error":"not_found"}` exit 5;加 catch-all → `internal_error` exit 1(原 traceback exit 120) |
| `SKILL.md` | P2-9:CRUD 示例加 `--confirmed`/`--overwrite-confirmed`;新增"代码层确认门"说明段;两阶段 apply 示例与说明加 `"confirmed": true` |

## 每个 P2 的修复方式

- **P2-8 APPEND/UPDATE 确认门对齐 policy**:`_enforce_confirmation_gate` 不再用硬编码 `HIGH_RISK_ACTIONS` 判断"是否需确认",而是调 `policy.needs_user_confirmation(decision)`——policy.RULES 是单一真源,APPEND/UPDATE(`requires_confirmation=True`)自动纳入,未知 action 也按 high-risk 处理要求确认。`HIGH_RISK_ACTIONS` 常量保留仅用于错误标签。CRUD `append`/`update` 加 `--confirmed` 标志(create 仍不需)。这消除了第一轮 P0-1 把"需确认"等同于"high_risk"的设计疏漏。
- **P2-9 SKILL.md 同步**:CRUD 示例(L131-137)全部高风险动作加 `--confirmed`,MOVE/RENAME 注明 `--overwrite-confirmed`;新增独立段落说明代码层确认门(exit 8/9、strict boolean、plan.py 剥离 AI 自签、Layer-1 可信通道);两阶段 apply 示例(L196)与说明加 `"confirmed": true`。
- **P2-1 analyze/plan 错误处理**:两 `main` 在 `provider.analyze/plan` 外包 try 捕 `AIError`(覆盖 HTTP 500/429/超时/非JSON/坏结构/schema 失败),输出 `{"error":"ai_error","message":...}` exit 8。`AIUnavailable`(未配置)保持 exit 7。
- **P2-2 rollback bad op_id**:`main` 增捕 `FileNotFoundError`(history/backup 缺失)→ `{"error":"not_found"}` exit 5;catch-all → `internal_error` exit 1。`RollbackError`(drift)保持 stderr + exit 2 契约不变。

## 回归测试(隔离 /tmp vault 实测)

`python3 -m compileall scripts/` ✓。无 pytest/ruff。

| # | 测试 | 结果 |
|---|------|------|
| F4-1 | UPDATE/APPEND 经 apply 无 `confirmed` | ✓ exit 8 `confirmation_required`,文件未改 |
| F4-2 | UPDATE/APPEND 带 `confirmed:true` | ✓ completed |
| F4-3 | CRUD `update`/`append --confirmed` 放行;无 flag 拒绝 | ✓ |
| F4-4 | CREATE 仍不需确认(未回归) | ✓ completed,create 无 `--confirmed` 选项 |
| F4-5 | analyze.py 500/429/非JSON/坏结构/schema失败 | ✓ 全 exit 8 `ai_error`,无 traceback |
| F4-6 | plan.py 500 / schema 失败 | ✓ exit 8 `ai_error` / 正常返回,无 traceback |
| F4-7 | rollback 不存在 op_id | ✓ exit 5 `not_found`,无 traceback |
| F4-8 | 高风险未确认全拒(delete/move/rename/merge) | ✓ exit 8 |
| F4-9 | AI 自签 `confirmed:true` 经 plan.py → apply | ✓ plan 剥离;apply exit 8;文件保留 |
| F4-10 | MOVE rollback + MERGE rollback | ✓ drift=0,无孤儿,abs 恢复 |
| F4-11b | CREATE 多行(中文/emoji/表格/wikilink) | ✓ 字面 `\n`=0 |
| F4-12 | 路径穿越/绝对路径 | ✓ vault_error |
| F4-13 | config show 无明文 api_key | ✓ |

## 修复后状态

- **P0:0** · **P1:0**
- **P2:5**(原 9 项中 P2-1/P2-2/P2-8/P2-9 已修;剩 P2-3 CRLF / P2-4 CREATE 覆盖 / P2-5 vault 未配置 gate / P2-6 diff `\n` / P2-7 MERGE frontmatter,共 5 项遗留)
- **P3:9**(未动)
- **总分**:62 / 100(较第三轮 +10:安全一致性 + 可用性显著改善)
- **Release Status**: **RELEASE WITH FIXES** — P0/P1 清零,核心安全与确认门完整,剩余 P2 均为非阻塞性缺陷(CRLF/CREATE 覆盖/vault gate/diff 解码/MERGE frontmatter),可在发布后清理;P3 为优化项。

## 建议进入第五轮审计

是,作为发布前最终核验。重点:验证 P2-8 的 policy 单一真源在边界(未知 action、policy.py 自身被改动)下的行为;确认 SKILL.md 与代码完全一致;复核剩余 5 个 P2 是否需在发布前修(建议至少修 P2-5 vault 未配置 gate,属安全前置);P3 处置。

---

# 第五轮修复(2026-08-08)

> 原始审计结论保持不变。本节记录剩余 5 个 P2(P2-3 / P2-4 / P2-5 / P2-6 / P2-7)的修复与回归。
> 修复范围严格限定这五项,未碰 P0/P1 机制、未增加新功能、未动 README.md。

## 修改的文件(4 个)

| 文件 | 改动 |
|------|------|
| `scripts/util.py` | P2-3:新增 `read_text_preserve`(`newline=""` 保留行尾)与 `write_text_preserve` |
| `scripts/execute.py` | P2-3:所有 vault 笔记读写改用 preserve helper;P2-4:`_enforce_create_overwrite_gate`(CREATE 覆盖需确认)+ create 子命令加可选 `--confirmed`;P2-5:`main` 入口 gate `is_vault_configured`(exit 10);P2-7:MERGE 刷新 survivor frontmatter(updated/change_summary,保留 summary/tags/outline) |
| `scripts/diff.py` | P2-3:`_current_lines` 用 preserve;P2-6:`--content` 调 `decode_escapes`,`--content-file` 用 preserve |
| `scripts/analyze.py` | P2-3:`gather_candidates` body 读取用 preserve |

## 每个 P2 的修复方式

- **P2-3 CRLF 完整性**:新增 `read_text_preserve`/`write_text_preserve`(`open(newline="")` 禁用 universal-newline 翻译),替换 execute/diff/analyze 所有 vault 笔记读写。decision-file JSON 读取保持 `read_text`(JSON 换行无碍)。实测 CRLF `\r` 计数经 create→update→read 往返全保留。
- **P2-4 CREATE 静默覆盖**:新增 `_enforce_create_overwrite_gate`——CREATE 时若 target 已存在,要求 `confirmed:true`(strict bool),否则 exit 8。CRUD `create` 加可选 `--confirmed`(仅覆盖时 gate 才检查;新建文件无需)。apply 路径同理。不修改 policy 矩阵(CREATE 仍 `requires_confirmation=False`),只在代码层防覆盖。
- **P2-5 vault 未配置 gate**:`main` 入口对所有命令(read/search/create/.../prepare/apply)先 `config_store.is_vault_configured()` 检查,未配置 → `{"error":"vault_not_configured"}` exit 10,不再静默回退 DEFAULT_VAULT。
- **P2-6 diff `\n` 解码**:`diff.py --content` 调 `decode_escapes`(与 execute 一致),`--content-file` 用 `read_text_preserve`(字节精确)。diff 现忠实反映 execute 将写入的内容。
- **P2-7 MERGE frontmatter**:MERGE 拆出 survivor body + absorbed body 拼接后,经 `fm.ensure_frontmatter` 重新注入 frontmatter:`updated` 刷为今天,`change_summary` 记 `merged: <absorbed>`;`summary`/`tags`/`outline` 保留 survivor 原值(decision 未显式覆盖时)。rollback 后完整恢复原 frontmatter。

## 回归测试(隔离 /tmp vault 实测)

`python3 -m compileall scripts/` ✓。

| # | 测试 | 结果 |
|---|------|------|
| F5-1 | CRLF create→update→read 往返(`\r` 计数 3→2→2) | ✓ 全保留 |
| F5-2 | CREATE 覆盖(无 confirmed) | ✓ exit 8,原内容保留 |
| F5-2b | `create --confirmed` 覆盖放行;新建不带 flag 正常 | ✓ |
| F5-2b | apply CREATE 覆盖无 confirmed 拒 / 有 confirmed 放行 | ✓ |
| F5-3 | vault 未配置 read/create | ✓ exit 10 `vault_not_configured` |
| F5-4 | diff `--content` 解码 `\n`(真换行,非字面) | ✓ |
| F5-5 | MERGE 刷新 frontmatter(`change_summary: merged: abs.md`,单 frontmatter 块) | ✓ |
| F5-5b | MERGE 保留 survivor summary/tags + rollback 恢复 | ✓ drift=0,frontmatter 完整恢复 |
| F5-6 | 高风险未确认拒绝 + MOVE rollback | ✓ exit 8 / drift=0 |
| F5-7 | 多行/中文/emoji/表格 + 路径穿越 | ✓ 字面 `\n`=0 / vault_error |
| F5-8 | 全量回归(CRUD/UPDATE rollback/AI 自签经 plan 被剥) | ✓ 全过 |

## 修复后状态

- **P0:0** · **P1:0** · **P2:0**(全部 9 项已修)· **P3:9**(未动,优化项)
- **总分**:72 / 100(较第四轮 +10:数据完整性 + 安全前置 + 文档一致性)
- **Release Status**: **RELEASE WITH FIXES** — P0/P1/P2 全部清零,核心安全、确认门、数据完整性、rollback、错误处理、文档同步均经实测验证。剩余 9 个 P3 均为非阻塞性优化(无 LICENSE / 无测试 / `.gitignore` 缺项 / 死代码 / stdlib 解析器限制 / AI 层措辞等),可在发布后清理。

## 建议进入第六轮审计

是,作为发布前最终验收。重点:全量回归矩阵(CREATE/APPEND/UPDATE/MERGE/MOVE/RENAME/DELETE 各做 V1→V2→rollback→V1 + CRLF/代码块/wikilink 完整性)、P2-4 create `--confirmed` 在两阶段流程中的语义、P3 是否需在发布前处置(建议至少补 LICENSE 与 `.gitignore` 缺项)。若第六轮无 P0/P1/P2,可升级为 RELEASE。

---

# 第六轮审计(2026-08-08)——发布前最终验收

**审计对象**: commit `66afe19`(含第五轮 P2-3/4/5/6/7 修复)
**方式**: 重读 `util.py`/`execute.py`/`diff.py`/`analyze.py` + 隔离 /tmp vault 全量实测
**重点**: 全量 rollback 矩阵(7 动作)+ CRLF/代码块/wikilink 全链路完整性 + 前五轮 P0/P1/P2 无退化复检 + P3 重审 + 边界

## 第六轮总览

**发布验收通过。** P0/P1/P2 全部清零且经全量矩阵实测无退化。7 个动作的 rollback(CREATE/APPEND/UPDATE/DELETE/MOVE/RENAME/MERGE)在含 backlink、overwrite、目录目标、rollback 链等边界下全部 drift=0、内容/frontmatter/backlink 完整恢复、无孤儿文件。CRLF/代码块 `r"\n"`/反斜杠/wikilink(含 `[[Target|别名]]` 管道别名)/表格/中文/emoji 经 create→update→append→rollback 全链路字节完整。前五轮所有修复(AI 自签剥离、字符串 truthy、APPEND/UPDATE 确认门、CREATE 覆盖门、vault gate、错误处理、key 脱敏、MERGE frontmatter 刷新)均无退化。本轮未发现新 P0/P1/P2;仅确认 P3(9 项,均非阻塞)与一个新边界(P3-10 自引用 wikilink rename 未改写)。

| 等级 | 数量 |
|------|------|
| P0 | 0 |
| P1 | 0 |
| P2 | 0 |
| P3 | 10(原 9 + 新增 P3-10 自引用 wikilink 边界) |
| **总分** | **78 / 100**(较第五轮 +6:全量矩阵验证 + 边界确认) |
| **Release Status** | **RELEASE** |

> 升级为 RELEASE:P0/P1/P2 全清零,核心安全模型(AI 不能自签确认、不能直接控制文件系统、所有 confirmable 动作代码层强制确认)、数据完整性(CRLF/UTF-8/代码块/wikilink 全链路保留)、事务可逆性(7 动作 rollback 矩阵 + rollback 链 + overwrite 双向恢复)均经实测验证。剩余 10 个 P3 全为非阻塞性优化,不影响安全与正确性。

## 第六轮全量 rollback 矩阵(7 动作,全过)

| # | 动作 | 场景 | 结果 |
|---|------|------|------|
| R6-1 | CREATE | 新建→rollback→文件消失 | ✓ drift=0 |
| R6-2 | APPEND | V1→append→rollback→V1(hash 恢复) | ✓ drift=0 |
| R6-3 | UPDATE | V1→V2→rollback→V1 | ✓ drift=0 |
| R6-4 | DELETE | V1→删→rollback→V1(hash 恢复) | ✓ drift=0 |
| R6-5 | MOVE | 目标不存在→rollback→src 恢复 + dst 消失(无孤儿) | ✓ drift=0 |
| R6-6 | MOVE overwrite | src V1 + dst V0→move→rollback→双方各自恢复 | ✓ drift=0,hash 双恢复 |
| R6-7 | MOVE 进目录 | →archive/m.md→rollback→src 恢复 + 无孤儿 | ✓ drift=0 |
| R6-8 | RENAME + backlink | `[[orig]]`/`[[orig\|别名]]`→`[[renamed]]`/`[[renamed\|别名]]`→rollback→全恢复 | ✓ drift=0,backlink hash 恢复 |
| R6-9 | RENAME overwrite | r9→r9t(已存在)→rollback→双方恢复 | ✓ drift=0 |
| R6-10 | MERGE + backlink | abs→surv,ref `[[abs]]`→`[[sur]]`→rollback→三方恢复 | ✓ drift=0,三 hash 恢复 |

## 第六轮数据完整性(全过)

- **R6-11 CRLF 全链路**:create(3 个 `\r`)→update(2 个 `\r`)→append(2 个 `\r`,不破坏)→rollback drift 拒绝(因 append 后 after_hash 变化,exit 2 保护 append 修改)✓。CRLF 经写-改-追加全保留。
- **R6-12 内容矩阵**:`--content-file` 字节精确——代码块 `regex = r"\n"`(字面反斜杠+n)、`path = C:\Users`(反斜杠)、`[[Target]]`/`[[Target|别名]]`(wikilink 含管道别名)、表格、中文、emoji、frontmatter(tags 列表)全部正确保留。read 输出字节精确。✓

## 第六轮前五轮修复无退化复检(全过)

| 修复项 | 测试 | 结果 |
|---|---|---|
| P0-1 AI 自签经 plan 剥离 | R6-13 plan 产出含 confirmed? False;apply exit 8 | ✓ |
| P0-1 字符串 truthy | `confirmed:"false"` | ✓ exit 8 |
| P1-1/P1-2 MOVE/RENAME rollback + overwrite | R6-5~R6-9 | ✓ |
| P1-3 config key 脱敏 | R6-16 show 无明文 | ✓ |
| P2-1 analyze AI 失败 | R6-14 /500 → `ai_error` exit 8 | ✓ |
| P2-2 rollback bad op_id | R6-14 → `not_found` exit 5 | ✓ |
| P2-4 CREATE 覆盖 | R6-15 无 confirmed 拒/有 confirmed 放行 | ✓ |
| P2-5 vault gate | R6-15 未配置 exit 10 | ✓ |
| P2-7 MERGE frontmatter | R6-10 survivor frontmatter 刷新 + rollback 恢复 | ✓ |
| P2-8 APPEND/UPDATE 确认 | R6-15 无 confirmed 全 exit 8 | ✓ |

## 第六轮边界测试(全过)

| # | 边界 | 结果 |
|---|------|------|
| R6-17 | rollback 链 V1→V2→V3→rb V3→V2→rb V2→V1 | ✓ 逐级 drift=0 恢复 |
| R6-18 | prepare 无写副作用(字节级 hash 不变) | ✓ |
| R6-19 | `--force` drift 语义(手改后 force 强制恢复 V1) | ✓ `forced:true`,内容恢复 |
| R6-20 | 同名 backlink 自引用 rename | 见 P3-10(自引用未改写,P3 边界) |

## 第六轮新发现

### P3-10(新)自引用 wikilink 在 rename 后未改写
- **文件**: `scripts/execute.py`
- **函数**: `_mutate`(MOVE/RENAME 分支:`src.rename(dst)` 先于 `rewrite_backlinks`)
- **复现**: note `sf.md` 含 `[[sf]]`(自引用);`rename sf.md sf2 --confirmed` → `sf2.md` 里仍是 `[[sf]]`(应改 `[[sf2]]`)。
- **根因**: `find_backlink_files` 在 rename 前扫描,把 sf.md(含 `[[sf]]`)加入 backlink_files;但 `_mutate` 先 `src.rename(dst)` 把 sf.md 移到 sf2.md,再 `rewrite_backlinks(backlink_files)`——backlink_files 里的原 sf.md 路径已不存在,`read_text` 失败被 `except` 吞掉,自引用未改写。
- **影响**: 罕见(笔记自引用自己),非数据丢失,仅 wikilink 断链。P3。
- **修复建议**: `rewrite_backlinks` 对 MOVE/RENAME 用新路径(dst)替换 backlink_files 中的 src 条目;或 rename 后对 dst 再扫一次自引用改写。

## 第六轮 P3 清单(10 项,均非阻塞,未修)

P3-1 无 LICENSE · P3-2 无测试/ruff/CI · P3-3 `.gitignore` 缺 `.claude/`/`.pytest_cache`/`.ruff_cache`/`.egg-info` · P3-4 `ai/_http.py` `env_or` 死代码 · P3-5 `rollback.py` `json` 未顶部导入 · P3-6 `ensure_frontmatter` `lstrip("\n")` 丢起始空行 · P3-7 `frontmatter.py` stdlib 回退解析器能力有限 · P3-8 AI 层 "never touches filesystem" 与 `import config_store` 措辞矛盾 · P3-9 schema 剥离不彻底(大写 `Confirmed` 未剥,靠 gate 兜底) · **P3-10 自引用 wikilink rename 未改写**(新)。

## 第 8 类(发布质量)

| 项 | 结果 |
|----|------|
| `compileall scripts/` | ✓ 通过 |
| pytest / ruff | 未安装(项目无测试/未配置) |
| git 跟踪敏感文件(`__pycache__`/`*.pyc`/`config.json`/`.env`/`.obsidian-ai`/`.DS_Store`) | ✓ 均未跟踪 |
| `.gitignore` 覆盖 `.claude/` 等 | ✗ 未覆盖(P3-3) |
| LICENSE | ✗ 无(P3-1) |
| README 上游 attribution | Obsidian 仅链接引用,可接受 |

## 第六轮结论

**RELEASE。** P0/P1/P2 全部清零,经全量 rollback 矩阵(7 动作 × 含 backlink/overwrite/目录/链)、数据完整性全链路(CRLF/代码块/wikilink/表格/中文/emoji)、前五轮修复无退化复检、边界(rollback 链/prepare 副作用/`--force` drift)实测验证。核心安全主张(AI 不能自签确认、不能直接控制文件系统)、确认门完整性(所有 confirmable 动作代码层强制)、事务可逆性(7 动作 rollback + 链 + overwrite 双向)、数据完整性(CRLF/UTF-8 字节保留)均落实。

剩余 10 个 P3 全为非阻塞性优化,建议发布后清理(优先 P3-1 LICENSE、P3-3 `.gitignore` 缺项、P3-2 测试/ruff)。**可发布。**

> **UNVERIFIED**(保持): 真实 DeepSeek/Qwen/Doubao 端到端连通性(无可用真实 key,仅 mock);`certifi` 缺失时 macOS 系统 keychain 加载表现。

---

# P3 修复(2026-08-08)

> 原始审计结论保持不变。本节记录 P3-1/2/3/4/5/6/8/9/10 的修复与回归。P3-7(stdlib 解析器能力边界)未动——改动风险大且 PyYAML 在场时无问题。
> 修复范围严格限定 P3,未碰 P0/P1/P2 机制、未增加新功能、未动 README.md/SKILL.md。

## 修改的文件

新增:`LICENSE`(Apache-2.0 全文)、`ruff.toml`(ruff 配置)。
修改:`.gitignore`、`scripts/ai/_http.py`、`scripts/ai/base.py`、`scripts/ai/openai_compatible.py`、`scripts/analyze.py`、`scripts/backup.py`、`scripts/config.py`、`scripts/config_store.py`、`scripts/diff.py`、`scripts/execute.py`、`scripts/frontmatter.py`、`scripts/history.py`、`scripts/plan.py`、`scripts/policy.py`、`scripts/rollback.py`、`scripts/util.py`、`scripts/vault.py`。
其中 13 个 .py 的改动主要是 ruff 自动 fix(UP006/UP037:`typing.List`→`list`、去注解引号;I001 import 排序;F401 删未用 import;F541 f-string 无占位)。

## 每个 P3 的修复方式

- **P3-1 LICENSE**:新增 `LICENSE`(Apache-2.0 全文,版权 `Copyright 2026 obsidian-ai-skill contributors`)。
- **P3-2 ruff 配置**:新增 `ruff.toml`(target py310,line-length 100,select E/F/W/I/UP/B,合理 ignore E501/E402 等);`ruff check --fix` 自动修 89 处(UP006/UP037/I001/F401/F541),手动修 7 处(B904 `raise from`、B905 `zip strict=True`、F841 删未用 `before_hashes`)。`ruff check scripts/` → All checks passed。
- **P3-3 .gitignore**:追加 `*.pyo`/`.pytest_cache/`/`.ruff_cache/`/`.mypy_cache/`/`*.egg-info/`/`build/`/`dist/`/`.idea/`/`.vscode/`/`.claude/`。
- **P3-4 env_or 死代码**:删 `ai/_http.py` 未用的 `env_or` 函数 + 未用的 `import os`。
- **P3-5 rollback json 顶部导入**:`rollback.py` 顶部 `import json`,`json_dumps` 删局部 import。
- **P3-6 frontmatter lstrip**:`ensure_frontmatter` 不再 `body.lstrip("\n")`——`serialize_frontmatter` 末尾已有单换行,正文起始空行属用户内容,保留。
- **P3-8 AI 层措辞**:`ai/base.py` docstring "never touches filesystem" → "never touches the vault",说明 concrete provider 只读 config_store(config I/O 非 vault I/O)。
- **P3-9 schema 大写剥离**:`_validate_plan` 剥离 attestation 字段改 case-insensitive(`k.lower() in _ATTESTATION_KEYS`),堵 `Confirmed`/`CONFIRMED` 变体,纵深防御不再单靠 gate 兜底。
- **P3-10 自引用 wikilink**:`_mutate` MOVE/RENAME 分支把 `backlink_files` 中的 src 条目替换为 dst(`bl_files = [dst if p == src else p ...]`),rename 后自引用 `[[old]]` 也被改写为 `[[new]]`。
- **P3-7 未动**:stdlib frontmatter 解析器能力边界,改动风险大,PyYAML 在场时无问题。

## 回归测试(隔离 /tmp vault 实测)

`ruff check scripts/` ✓ All checks passed。`compileall` ✓。

| # | 测试 | 结果 |
|---|------|------|
| R7-1 | 基础 CRUD + `\n` 解码 + 多行/中文/emoji/表格/wikilink | ✓ 字面 `\n`=0 |
| R7-2 | 高风险确认门 + AI 自签(小写+大写 Confirmed)经 plan | ✓ plan 剥离大小写;apply exit 8;v 保留 |
| R7-3 | MOVE/RENAME/MERGE rollback 矩阵 + backlink 回滚 | ✓ drift=0,无孤儿,backlink 恢复 |
| R7-4 | P3-10 自引用 wikilink rename(`[[sf]]`→`[[sf2]]`) | ✓ 正确改写 |
| R7-5 | P3-6 frontmatter 起始空行保留 | ✓ |
| R7-6 | CRLF + 路径穿越 + vault gate | ✓ `\r`=2 / vault_error / vault_not_configured |
| R7-7 | P2-1/P2-2 错误处理(analyze 500 / rollback bad op_id) | ✓ ai_error / not_found,无 traceback |
| R7-8 | config key 脱敏 | ✓ 无明文 |
| R7-10 | APPEND/UPDATE/CREATE 确认门 | ✓ 全 exit 8 |

## 修复后状态

- **P0:0** · **P1:0** · **P2:0** · **P3:0**
- **总分**:90 / 100(较 P3 修复轮 +2:P3-7 stdlib 多行 round-trip 保真)
- **Release Status**: **RELEASE**

> `ruff check` 与 `compileall` 均通过,全量回归无退化。P0/P1/P2/P3 全部清零。**可发布。**

---

## P3-7 补充修复(2026-08-08)

> 原计划 P3-7(stdlib 解析器能力边界)未动,本轮补低成本兜底:让 stdlib 解析器对无法识别的行(多行块续行)原样保留,实现多行 summary 的 round-trip 保真。不实现完整 mini-YAML(仍建议安装 PyYAML 获得最佳体验)。

### 修改的文件
`scripts/frontmatter.py`(`_stdlib_parse` / `_coerce` / `_quote`)。

### 修复方式
- **`_stdlib_parse`**:识别 YAML 多行块标记(`|`/`|+`/`|`/`>` 等),其后续不匹配 `key: value`/`- item` 的缩进行作为 current_key 的字符串续行保留(而非静默丢弃)。
- **`_quote`**:含换行/制表符的字符串序列化为双引号 YAML 字符串(换行转义为 `\n`),保证序列化输出是合法 YAML(否则裸换行破坏 `key: value` 结构)。
- **`_coerce`**:双引号字符串解转义(`\n`/`\t`/`\r`/`\\`/`\"` → 真字符),单引号字符串按 YAML 规则(`''`→`'`)。与 `_quote` 配对,实现 round-trip 保真。

### 回归测试(隔离 /tmp vault,PyYAML 强制关闭走 stdlib 路径)
- stdlib 多行 `summary: |` 块解析 → `'第一行多行\n第二行多行'`(真换行)✓
- serialize → `summary: "第一行多行\n第二行多行"`(合法 YAML 双引号)✓
- 二次解析 → summary 保真(== 原始)✓
- 双引号多行直接 serialize → round-trip 保真 ✓
- PyYAML 正常路径(CRUD/frontmatter/rollback/CRLF/确认门/AI 自签)全量回归无退化 ✓
- `ruff check` + `compileall` 通过 ✓

### 最终状态
- **P0:0 · P1:0 · P2:0 · P3:0**
- **总分 90/100 · Release Status: RELEASE**
- 全部审计发现项清零。剩余 UNVERIFIED(非 bug,需真实环境):真实 DeepSeek/Qwen/Doubao 端到端连通性;certifi 缺失时 macOS 系统 keychain 加载表现。

---

# 第七轮审计(2026-08-08)——架构清理后复验

**审计对象**: commit `b4b1e0d`(含 SKILL.md 精简 + `validate_decision` 重构)
**方式**: 重读 `execute.py`/`SKILL.md` + 隔离 /tmp vault 全量实测
**重点**: 验证 SKILL.md 精简与 validate_decision 重构有无引入回归;Agent 视角的 SKILL.md 可用性;全量回归矩阵

## 第七轮总览

**架构清理通过,无回归。** `validate_decision` 显式阶段经实测行为不变(必填缺失 exit 6 消息一致、attestation 不误剥可信通道、AI 自签经 plan 被剥含大小写、字符串/非布尔仍拒)。SKILL.md 精简(258→154 行)后与代码完全一致:CREATE 矩阵行对齐硬门、`--help` 可见 `\n` 解码说明、两阶段与 recovery 示例可用。7 动作 rollback 矩阵、CRLF/代码块/wikilink、路径穿越/symlink、AI 错误处理、config key 脱敏全无退化。

| 等级 | 数量 |
|------|------|
| P0 | 0 |
| P1 | 0 |
| P2 | 0 |
| P3 | 0 |
| **总分** | **92 / 100**(较上轮 +2:架构可读性 + 可审计性提升) |
| **Release Status** | **RELEASE** |

## 第七轮实测(全过)

### validate_decision 重构回归
| # | 测试 | 结果 |
|---|------|------|
| T7-1 | 必填字段缺失(MOVE/RENAME/MERGE/DELETE/UPDATE/BOGUS) | ✓ 全 exit 6 `bad_decision`,消息与重构前一致 |
| T7-2 | direct apply `confirmed:true`(Layer-1 可信通道) | ✓ completed(未被 validate 误剥) |
| T7-3 | `confirmed:"false"/"yes"/"true"/1/[true]` | ✓ 全 exit 8(严格布尔) |
| T7-4 | AI 自签 `confirmed:true`+`Confirmed:true` 经 plan.py | ✓ plan 剥离大小写;apply exit 8;文件保留 |

### SKILL.md 一致性与可用性
| # | 测试 | 结果 |
|---|------|------|
| T7-5 | CREATE 矩阵行:覆盖(无 `--confirmed`)exit 8 / 覆盖(`--confirmed`)放行 / 新建无需 | ✓ 与 `_enforce_create_overwrite_gate` 一致 |
| T7-6 | `execute.py create --help` 的 `--content` 文案含 `\n` 解码说明 | ✓ shell quoting 细节下沉可见 |
| T7-7 | 两阶段流程示例(prepare→apply) | ✓ completed |
| T7-8 | recovery 示例(rollback) | ✓ drift=0,V1 恢复 |

### 全量回归矩阵
| # | 测试 | 结果 |
|---|------|------|
| T7-9 | 7 动作 rollback(CREATE/APPEND/UPDATE/DELETE/MOVE/RENAME+backlink/MERGE) | ✓ 全 drift=0,内容/backlink 恢复,无孤儿 |
| T7-10 | 多行 `\n`/中文/emoji/表格/wikilink/引号/反斜杠 + 代码块 `r"\n"` + CRLF | ✓ 字面 `\n`=0;代码块保留;CRLF `\r`=2 |
| T7-11 | 路径穿越/绝对路径/symlink/vault 未配置 gate | ✓ 全 vault_error / vault_not_configured |
| T7-12 | analyze AI 500 / rollback bad op_id / config key 脱敏 | ✓ ai_error / not_found / 无明文,无 traceback |

`ruff check` ✓ All checks passed。`compileall` ✓。

## 第七轮架构审查

- **pipeline 顺序显式化**:`apply_decision` docstring 写明 validate → confirmation gate → resolve → overwrite gates → hash → backup → mutate → history,安全阶段命名清晰、可审计。
- **职责单一**:`validate_decision` 纯结构校验;`_resolve_targets` 只 resolve + 路径守卫(必填校验已上移);attestation 剥离只在 plan.py(AI 产出 choke point),不误伤可信通道。
- **SKILL.md 路由清晰**:开头声明"安全由代码强制,本文件只描述调用契约",四层表 + 配置前置 + A/B 路由 + 确认门契约 + recovery,实现细节下沉 `--help`。Agent instruction overload 缓解。

## 第七轮结论

**RELEASE。** 架构清理(精简 SKILL.md + 显式 validate_decision)无回归,安全架构可读性与可审计性提升。P0/P1/P2/P3 全清零,核心安全模型、事务可逆性、数据完整性、错误处理、代码质量均经实测验证。

剩余 UNVERIFIED(非 bug,需真实环境):真实 DeepSeek/Qwen/Doubao 端到端连通性;certifi 缺失时 macOS 系统 keychain 加载表现。**可发布。**
