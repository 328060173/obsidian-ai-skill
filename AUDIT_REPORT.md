# AUDIT_REPORT — obsidian-ai-skill

**审计角色**: Release QA / Security Reviewer(严格模式)
**审计日期**: 2026-08-08
**审计对象**: commit `9cf2694`(master)
**审计方式**: 完整阅读 SKILL.md / scripts/\*.py / scripts/ai/\*.py / config.example.json / .gitignore + 真实 CLI 端到端测试(隔离 /tmp vault,env var 指向,未污染真实 vault 与 config.json)
**约束**: 未修改任何生产代码 / SKILL.md / README.md。所有复现均为实测。

测试覆盖的命令:`create / append / update / read / search / delete / move / rename / merge / prepare / apply / rollback / config show|set|test / analyze / plan`。
测试覆盖的内容形态:真换行、字面 `\n`、中文、Emoji、YAML frontmatter、Markdown 表格、代码块、Wikilink、单引号/双引号、反斜杠、CRLF。

---

## 总览

核心机制(CRUD、hash 双检查、backup-before-mutate、路径穿越/symlink 防护、AI 输出 schema 校验、`\n` 转义解码修复)工作良好且经实测验证。但项目对外宣称的"安全第一、human-in-the-loop 强制确认"在代码层未落实,且 rollback 对 move/rename 存在功能性失效、存在 API key 明文泄露与 MOVE 覆盖致数据丢失。**不建议作为 safety-first 产品发布。**

| 等级 | 数量 |
|------|------|
| P0 | 1 |
| P1 | 3 |
| P2 | 7 |
| P3 | 8 |
| **总分** | **56 / 100** |
| **Release Status** | **NOT READY** |

---

## P0 — 数据丢失 / 严重安全漏洞 / 可绕过确认

### P0-1 代码层无强制确认门;DELETE/MOVE/RENAME/MERGE 可无条件执行
- **文件**: `scripts/execute.py`
- **函数**: `apply_decision()` / `main()`(CRUD 子命令路径)
- **复现步骤**:
  ```
  export OBSIDIAN_AI_SKILL_VAULT_PATH=/tmp/v
  python3 scripts/execute.py create "notes/x.md" --content "数据" --summary d
  python3 scripts/execute.py delete "notes/x.md"        # 直接删除,无任何确认询问
  ```
  或经 AI 决策路径跳过 policy:
  ```
  python3 scripts/execute.py apply --decision '{"action":"DELETE","target":"notes/x.md","requires_confirmation":false}'
  ```
- **实际结果**: `delete` / `apply DELETE` 均返回 `status: completed`,文件被删除。`policy.py` 从未被 `apply` 调用;CRUD 子命令路径完全不经过 policy。AI 返回 `requires_confirmation:false` 被忽略——但删除照常执行,因为代码层根本不强制确认。
- **预期结果**: 项目核心安全主张(SKILL.md L12-13、README L87-89)声明 "AI never owns the final modification authority"、"human-in-the-loop consent required"。对 `DELETE/MOVE/RENAME/MERGE` 这类高风险动作,executor 应在代码层强制要求一个已确认凭据(如 `--confirmed` 标志或 policy verdict 注入),否则拒绝执行。当前完全依赖 Agent 遵守 SKILL.md 约定,无 defense-in-depth;一个不守规矩的 agent 或直接 CLI 调用即可绕过。
- **修复建议**: 在 `apply_decision` 入口对 `DELETE/MOVE/RENAME/MERGE` 要求显式确认凭据(例如 `--i-confirm-high-risk` 或决策 JSON 中携带经 `policy.py` 签发的一次性 token);无凭据则 `exit 8` 拒绝。policy.py 的 verdict 应成为 apply 的必要输入而非可选建议。

---

## P1 — 核心功能错误

### P1-1 MOVE / RENAME 的 rollback 失效(永远被 drift 拒绝,--force 留孤儿副本)
- **文件**: `scripts/execute.py`(`_resolve_targets` MOVE/RENAME 分支)、`scripts/rollback.py`(`rollback` drift 检查 + `backup.restore`)
- **函数**: `execute._resolve_targets` / `rollback.rollback`
- **复现步骤**:
  ```
  python3 scripts/execute.py create "notes/r.md" --content "v" --summary r
  OP=$(python3 scripts/execute.py rename "notes/r.md" "rnew" | python3 -c 'import sys,json;print(json.load(sys.stdin)["operation_id"])')
  python3 scripts/rollback.py "$OP"
  python3 scripts/rollback.py "$OP" --force
  ls notes/   # r.md 与 rnew.md 同时存在
  ```
- **实际结果**: 普通 rollback 报 `ROLLBACK REFUSED: Vault has drifted`(原因:history 的 `target_files[0]` 是源路径 `r.md`,移动后源消失 → `current_hash=None` ≠ `after_hash=sha256(rnew.md)`)。加 `--force` 后:源 `r.md` 被恢复,但目标 `rnew.md` 仍残留 → 文件同时存在于两处。MOVE 同理(实测 T14:`notes/mv14.md` 与 `moved/mv14.md` 并存)。
- **预期结果**: rollback 应精确逆转 MOVE/RENAME——把文件从目标位置移回源位置(并删除目标副本),backlink 回滚。当前 backup 快照只含源 + backlink,不含目标,故无法清理目标。
- **修复建议**: (1) history 的 `target_files` 对 MOVE/RENAME 记录 `[dst]`(最终位置)而非 `[src]`,或在 `extra` 中记录 src↔dst 映射;(2) `backup.snapshot` 同时快照目标(若已存在);(3) `rollback` 对 MOVE/RENAME 走"反向移动"逻辑:删除目标、把源备份还原到源位置、回滚 backlink;(4) drift 检查用目标路径而非源路径。

### P1-2 MOVE 到已存在文件路径:静默覆盖目标且无备份,目标内容永久丢失
- **文件**: `scripts/execute.py`
- **函数**: `_resolve_targets`(MOVE 分支) / `_mutate`(MOVE 分支 `src.rename(dst)`)
- **复现步骤**:
  ```
  python3 scripts/execute.py create "notes/src.md" --content "src内容" --summary s
  python3 scripts/execute.py create "notes/dst.md" --content "dst原始-不应丢失" --summary d
  python3 scripts/execute.py move "notes/src.md" "notes/dst.md"
  cat notes/dst.md   # 只剩 "src内容";dst 原内容丢失
  ```
- **实际结果**: `move` 返回 `completed`,`dst.md` 被覆盖为 src 的内容,`src.md` 消失。backup 只快照了 `src`(targets=[src]+backlinks),**dst 的原始内容从未被备份**。rollback 也无法恢复 dst(P1-1 的 rollback 本身还失效)。→ 不可逆数据丢失。
- **预期结果**: MOVE 到已存在文件应要么拒绝、要么先备份 dst;`os.rename` 在 Unix 上静默覆盖文件,在 Windows 上报错——行为不一致且危险。
- **修复建议**: MOVE 前检查 `dst.exists()`;若存在,要么报错要求确认,要么把 dst 纳入 `targets` 一并 backup。建议默认拒绝覆盖。

### P1-3 `config.py show` 在 "Raw config.json on disk" 区段泄露明文 api_key
- **文件**: `scripts/config.py`
- **函数**: `cmd_show`(L43 `cfg = load_raw_config()`;L61-62 打印 `json.dumps(cfg,...)`)
- **复现步骤**:
  ```
  python3 scripts/config.py set ai.api_key "sk-PLAINTEXT-KEY-9999"
  python3 scripts/config.py show | grep -i plaintext
  ```
  (实测:输出同时含 `ai.api_key = sk-P…9999`(掩码)和 `"api_key": "sk-PLAINTEXT-KEY-9999"`(明文))
- **实际结果**: 上一行对 api_key 做了 `mask()`,但紧接着的 "Raw config.json on disk" 把整个 `config.json` 原样打印,api_key 明文泄露。任何能看到 `config.py show` 输出的人(日志、截图、agent 上下文)都拿到完整 key。
- **预期结果**: 全程不输出明文 secret。raw dump 应对 `ai.api_key` 脱敏。
- **修复建议**: 打印 raw config 前对 `cfg["ai"]["api_key"]` 做 `mask()` 替换(深拷贝后脱敏再 dump),或删除 raw dump 区段(掩码行已足够)。

---

## P2 — 明显缺陷

### P2-1 analyze.py / plan.py 在 AI 失败(500/429/超时/非JSON/坏结构/schema失败)时抛未捕获 traceback
- **文件**: `scripts/analyze.py`、`scripts/plan.py`
- **函数**: `analyze.main`(L71 `provider.analyze` 未在 try 内)、`plan.main`(L57 `provider.plan` 未在 try 内)
- **复现步骤**: 用本地 mock server 返回 HTTP 500 / 429 / 非 JSON / `{"no_choices":true}`;运行 `python3 scripts/analyze.py "q"`。
- **实际结果**: 全部以 `Traceback ... ai.base.AIError: HTTP 500 ...` 结束,退出码 1,stderr 满屏 traceback。仅 `AIUnavailable`(未配置)走 exit 7 的干净 JSON(已验证正常)。plan.py 同样(实测 500 → traceback)。
- **预期结果**: 所有 `AIError`/`AIOutputError` 捕获为干净 JSON `{"error":"ai_error","message":...}` + 非零退出码,与 `AIUnavailable` 一致。
- **修复建议**: 两个 `main` 用 try 包住 `provider.analyze/plan`,捕 `AIError` 输出 JSON 并 exit(建议 8)。

### P2-2 rollback.py 对不存在的 op_id 抛 traceback
- **文件**: `scripts/rollback.py`
- **函数**: `rollback`(L34 `history.load` 抛 FileNotFoundError) / `main`(L90-92 只捕 `RollbackError`)
- **复现步骤**: `python3 scripts/rollback.py op_NONEXISTENT_xxxxxx`
- **实际结果**: `Traceback (most recent call last): ... FileNotFoundError: No history record ...`,退出码 1。
- **预期结果**: 干净 JSON 错误 `{"error":"not_found",...}`,exit 5。
- **修复建议**: `main` 增捕 `FileNotFoundError`;或用 `_run` 风格统一错误映射。

### P2-3 CRLF 行尾被静默吞掉(read_text universal newlines)
- **文件**: `scripts/execute.py`(`_build_decision_from_args` 读 `--content-file`)、`scripts/frontmatter.py`(`split_frontmatter`/`ensure_frontmatter`)、`scripts/backup.py`/`diff.py` 等所有 `read_text`
- **函数**: `Path.read_text(encoding="utf-8")`(默认 universal newlines,`\r\n`→`\n`)
- **复现步骤**: `printf 'a\r\nb\r\n' > /tmp/crlf.md`;`execute.py create "notes/c.md" --content-file /tmp/crlf.md`;检查 vault 内文件 `\r` 字节数。
- **实际结果**: 原文件 2 个 `\r`,vault 内 0 个。CRLF 在读入时被转成 LF,写出后丢失。Windows Obsidian 笔记经任何 update/merge/create-file 后被静默归一化,可能产生整文件 diff。
- **预期结果**: 保留原始行尾(至少对 `--content-file` 字节精确路径应 `read_bytes` 或 `newline=''`)。
- **修复建议**: `--content-file` 与文件读写改用 `read_text(..., newline='')` 或 `read_bytes().decode()`;frontmatter 正则已兼容 `\r?\n`,写出时保留读入的行尾风格。

### P2-4 CREATE 静默覆盖已存在笔记(policy 声明 CREATE 无需确认)
- **文件**: `scripts/execute.py`(`_write_create`)、`scripts/policy.py`(CREATE `(False, False, ...)`)
- **复现步骤**: 连续两次 `execute.py create "notes/x.md" --content ...` 不同内容。
- **实际结果**: 第二次 `before_hash` 非空(说明文件已存在),但仍直接覆盖,无确认。原内容仅存于 backup,用户未必知晓。
- **预期结果**: CREATE 目标已存在时应改为 UPDATE 语义(需确认)或拒绝,至少提示。
- **修复建议**: `_write_create` 检测 `target.exists()` 时要求确认或改走 UPDATE 路径。

### P2-5 CRUD / read 未在代码层 gate `is_vault_configured()`
- **文件**: `scripts/execute.py`、`scripts/vault.py`
- **函数**: `cmd_read`/`cmd_search`/`_build_decision_from_args`(均直接用 `vault.resolve` → `get_vault_path` → DEFAULT_VAULT 回退)
- **复现步骤**: 未设 vault_path 直接 `execute.py read "x.md"`。
- **实际结果**: 静默回退到 `~/Documents/Obsidian Vault`(DEFAULT_VAULT)操作,违反 SKILL.md L91-94 "unset means stop and ask"。
- **预期结果**: vault 未配置时代码层拒绝执行并提示配置。
- **修复建议**: `main` 入口对所有写/读操作先 `config_store.is_vault_configured()` 检查,未配置 exit 非零并报错。

### P2-6 diff.py `--content` 不解码 `\n`,与 execute.py 写入不一致(差异不可信)
- **文件**: `scripts/diff.py`
- **函数**: `main`(L83 `proposed = args.content or ""` 未调 `decode_escapes`)
- **复现步骤**: `execute.py create "notes/x.md" --content "a\nb"`;`diff.py "notes/x.md" --content "a\nb"`。
- **实际结果**: execute 写入真换行,但 diff 展示字面 `\n`,用户审核的差异与实际写入不符。(两阶段流程经 `--decision` 时因 plan.py 已解码而掩盖此问题。)
- **预期结果**: diff 必须忠实反映 execute 将写入的内容。
- **修复建议**: diff.py `--content` 路径同样调 `decode_escapes`。

### P2-7 MERGE 不刷新 survivor frontmatter(updated/summary/outline 过时)
- **文件**: `scripts/execute.py`(`_mutate` MERGE 分支)
- **复现步骤**: `execute.py merge "notes/abs.md" "notes/surv.md"`;查看 surv.md frontmatter。
- **实际结果**: `updated` 保留 survivor 旧值(本次测试因同日未暴露),`summary` 仍为旧 summary,未反映合并。
- **预期结果**: 合并后 `updated` 刷为当天,并可合并 change_summary。
- **修复建议**: MERGE 写回前调 `fm.ensure_frontmatter(merged, fm.build_frontmatter(updated=today(), ...))`。

---

## P3 — 优化问题

### P3-1 无 LICENSE 文件;README 无 license / attribution 区段
- **文件**: 仓库根(无 LICENSE)、`README.md`
- **修复建议**: 添加 LICENSE 文件并明确上游 Obsidian 仅作链接引用(当前已链接 obsidian.md,可接受)。

### P3-2 无测试 / 无 ruff / 无 CI 静态检查
- **文件**: 无 `tests/`、无 `pyproject.toml`/`ruff.toml`/`pytest.ini`
- **修复建议**: 至少为 hash 检查、rollback、policy、frontmatter、`\n` 解码加单元测试;配置 ruff + CI。

### P3-3 `.gitignore` 缺项
- **文件**: `.gitignore`
- **实际结果**: 已覆盖 `config.json`/`.env`/`__pycache__/`/`*.pyc`/`.DS_Store`。缺 `.pytest_cache/`、`.ruff_cache/`、`*.pyo`、`*.egg-info/`、`.vscode/`、`.idea/`、`.claude/`(本地有 `.claude/settings.local.json`)。
- **修复建议**: 补齐上述条目。

### P3-4 `ai/_http.py` `env_or()` 死代码
- **文件**: `scripts/ai/_http.py`(L117)
- **修复建议**: 删除未使用函数。

### P3-5 `rollback.py` `json` 未顶部导入,`json_dumps` 定义在使用之后
- **文件**: `scripts/rollback.py`(L80 定义,L49/L95 使用)
- **实际结果**: 运行时正常(模块级函数),但风格脆弱。
- **修复建议**: 顶部 `import json`,删除局部 import。

### P3-6 `ensure_frontmatter` 的 `body.lstrip("\n")` 丢掉正文起始的空行
- **文件**: `scripts/frontmatter.py`(L191)
- **修复建议**: 仅 strip frontmatter 与 body 之间的分隔换行,不剥离用户有意保留的起始空行。

### P3-7 `frontmatter.py` stdlib 回退解析器能力有限
- **文件**: `scripts/frontmatter.py`(`_stdlib_parse`/`_stdlib_dump`)
- **实际结果**: 不支持多行字符串、嵌套、复杂引号;PyYAML 在场时无问题,缺失时边界笔记可能解析异常。
- **修复建议**: 文档明确"建议安装 PyYAML";或在 stdlib 路径对无法解析的行原样保留。

### P3-8 AI 层"never touches filesystem"声明与 `openai_compatible.py → config_store` 矛盾
- **文件**: `scripts/ai/openai_compatible.py`(L21 `import config_store`)、`README.md` L11
- **实际结果**: AI 包通过 config_store 读取 config.json(文件 I/O),与 README "pure LLM compute; never touches your files" 严格矛盾(虽只读 config、非 vault 笔记)。
- **修复建议**: 修正措辞为"never touches the vault";或由调用方注入 config 值,使 AI 包不直接 import config_store。

> 另注(未单列):`find_backlink_files` 按 basename 匹配,同名不同目录的笔记会互相影响(边界);`iter_vault_notes` 标注 `Iterable[Path]` 但返回 `list`(类型小不符);`plan._validate_plan` 未按 action 校验必填字段(后续在 execute 兜底);rollback 对半失败 mutation(after_hash=None)的 drift 检查会误拒(需 --force)。均属 P3 边界。

---

## 已验证正常的关键能力(回归通过)

| 能力 | 结果 |
|------|------|
| read / search / create / append / update | ✓ 正常 |
| `\n` 转义解码(单/双引号 `--content`) | ✓ 真换行写入,中文/Emoji/表格/wikilink 正确 |
| `--content-file` 字节精确(代码块 `r"\n"` 保留) | ✓ |
| rename backlink `[[old]]→[[new]]` 重写 | ✓ |
| MERGE 不再产生双 frontmatter(此前已修) | ✓ 单 frontmatter 块 |
| hash 双检查:prepare→用户手改→apply ABORT | ✓ 用户修改保留(T16) |
| CREATE 竞态(prepare 后文件被创建)→ ABORT | ✓ (T31) |
| backup 失败(只读目录)→ 原文件未被修改 | ✓ 干净 `internal_error` JSON(T30) |
| V1→V2→rollback→V1(UPDATE) | ✓ (T12) |
| 路径穿越 `../` / 绝对路径 / symlink→vault 外 | ✓ 全部被 `vault.resolve` 拦截(T20-T23),`/etc/passwd` 未被改 |
| AI schema 拒绝非法 action(如 `NUKE`) | ✓ `AIOutputError`(T24/plan) |
| AI 未配置 → exit 7 干净降级 | ✓ |
| SSL 验证未关闭(系统 keychain + certifi) | ✓ 代码审查 |
| `compileall scripts/` | ✓ 通过 |
| git 未跟踪 `__pycache__`/`config.json`/`.env` | ✓ |

> **UNVERIFIED**: 真实 DeepSeek/Qwen/Doubao 端到端连通性(无可用真实 key,仅用 mock 验证协议与错误路径);`certifi` 缺失时 macOS 系统 keychain 加载的实际表现(环境已装 certifi)。

---

## 结论

**NOT READY**。核心读写与 hash/backup/穿越防护机制扎实,但存在 1 个 P0(确认门未在代码层强制,直接违背产品核心安全主张)与 3 个 P1(move/rename rollback 失效、MOVE 覆盖致不可逆数据丢失、api_key 明文泄露)。修复 P0 + P1 后建议再走一轮回归(重点覆盖 P1-1 的 rollback 矩阵:CREATE/UPDATE/MOVE/RENAME/MERGE/DELETE 各做 V1→V2→rollback→V1)方可 RELEASE。

---

## 附录:第一轮修复回归结果(2026-08-08)

> 原始审计结论保持不变。本节仅记录 P0-1 / P1-1 / P1-2 / P1-3 的修复与回归。
> 未修改 SKILL.md / README.md,未增加新功能,未顺便修 P2/P3。

### 修改的文件(3 个)

| 文件 | 改动 |
|------|------|
| `scripts/execute.py` | P0-1 确认门(`_enforce_confirmation_gate` + `ConfirmationRequiredError`,exit 8);P1-2 overwrite 门(`_enforce_overwrite_gate` + `OverwriteError`,exit 9);P1-1 `_resolve_targets` 返回 `dst_existed` 并把已存在的 dst 纳入 backup/hash 目标;`apply_decision` 重构 history 记录(新增 `_history_record`,MOVE/RENAME 记 `target_files=[dst]+backlinks` + `extra={src,dst,dst_existed,backlink_files}`);CRUD 子命令新增 `--confirmed` / `--overwrite-confirmed` |
| `scripts/rollback.py` | P1-1 新增 `_rollback_move_rename`:精确反向移动(从 backup 还原 src、按 `dst_existed` 还原/删除 dst、还原 backlink 文件),`rollback()` 对 MOVE/RENAME 分流到该路径 |
| `scripts/config.py` | P1-3 `cmd_show` 的 "Raw config.json on disk" 区段经 `_mask_secrets` 脱敏后再输出 |

### 每个 P0/P1 的修复方式

- **P0-1 强制确认门**:高风险 action(DELETE/MOVE/RENAME/MERGE)在 `apply_decision` 最开头(路径解析之前)过 `_enforce_confirmation_gate`;仅认 `decision["confirmed"]`(Layer-1 在获得用户真实同意后写入的 attestation),**完全不读** AI 的 `requires_confirmation`。缺失则抛 `ConfirmationRequiredError` → exit 8,不执行任何路径解析/hash/backup/写操作。CRUD 子命令对应 `--confirmed`;`apply --decision` 对应 `confirmed:true`。
- **P1-1 MOVE/RENAME rollback**:`_resolve_targets` 把已存在的 dst 纳入 backup 目标;`_history_record` 让 history 记录 post-op 位置 `target_files=[dst]+backlinks` + `extra={src,dst,dst_existed,backlink_files,old_name,new_name}`,drift 检查因此对齐 dst(不再因 src 消失误判 drift)。`rollback._rollback_move_rename` 从 backup 还原 src、按 `dst_existed` 还原 dst 原内容或删除 dst、还原 backlink 文件(逆转 `[[new]]→[[old]]`)。不依赖 `--force`。
- **P1-2 MOVE 覆盖**:`_enforce_overwrite_gate` 在 dst 已存在且未带 `overwrite_confirmed` 时抛 `OverwriteError` → exit 9,默认拒绝覆盖。带 `overwrite_confirmed` 时:dst 纳入 backup + hash 检查,history 同时记录 src+dst,rollback 双向恢复。
- **P1-3 API Key 泄露**:`cmd_show` 末尾 raw dump 经 `_mask_secrets`(深拷贝 + `config_store.mask`)脱敏;`get`/`set`/`test` 原本已掩码;实测 `show`/`get`/`test` 错误信息/history/vault 全路径无明文 key。

### 跑的测试与结果

隔离 `/tmp` vault(env `OBSIDIAN_AI_SKILL_VAULT_PATH`),未污染真实 vault/config.json。`python3 -m compileall scripts/` ✓ 通过。无 pytest/ruff 配置(项目无测试文件)。

**P0/P1 必测项(全部通过):**

| # | 测试 | 结果 |
|---|------|------|
| R1 | `delete` 未确认 | ✓ exit 8 `confirmation_required`,文件仍在 |
| R2 | `move` 未确认 | ✓ exit 8,源仍在 |
| R3 | `rename` 未确认 | ✓ exit 8,源仍在 |
| R4 | `merge` 未确认 | ✓ exit 8,absorbed 仍在 |
| R5 | `apply --decision '{"action":"DELETE","requires_confirmation":false}'` | ✓ exit 8,文件仍在 —— AI 的 `requires_confirmation` 未能绕过 |
| R6 | `delete --confirmed`(合法流) | ✓ completed |
| R7 | `apply --decision '{"action":"DELETE","confirmed":true}'` | ✓ completed |
| R8 | MOVE → rollback(目标不存在) | ✓ src 恢复 V1,dst 消失,无孤儿,drift=0 |
| R9 | RENAME → rollback + backlink 回滚 | ✓ `[[renamed]]`→`[[orig]]`,src 恢复,renamed.md 消失,drift=0 |
| R10 | MOVE → 已存在目标(无 overwrite-confirmed) | ✓ exit 9 `overwrite_refused`,dst 原内容未动,src 未移动 |
| R11 | MOVE → 已存在目标 → `--overwrite-confirmed` → rollback | ✓ backup 同时含 src+dst;rollback 后 src=src内容、dst=dst原始内容,双方恢复,drift=0 |
| R12-R14 | `config.py show` / `get` / `test` 错误信息 / history / vault | ✓ 全路径无明文 api_key |

**回归项(确保未破坏既有功能,全部通过):**

| # | 测试 | 结果 |
|---|------|------|
| RG1 | create/append/update/read/search + `\n` 解码 + 中文/emoji/表格/wikilink | ✓ 字面 `\n` 计数 0 |
| RG2 | MERGE 无双 frontmatter | ✓ 单 frontmatter 块 |
| RG3 | MERGE rollback | ✓ absorbed 恢复,survivor 回到原内容,drift=0 |
| RG4b | UPDATE rollback(V1→V2→V1) | ✓ drift=0,内容恢复 V1 |
| RG5 | 并发修改:prepare→用户手改→apply | ✓ `hash_mismatch` abort,用户手改保留 |
| RG6 | 路径穿越 `../` / 绝对路径 / symlink→vault 外 | ✓ 全部 `vault_error` |
| RG7 | backup 失败(只读目录)→原文件 | ✓ `internal_error`,原文件未改 |
| RG8 | 非高风险 action(CREATE/APPEND)经 apply 不需 confirmed | ✓ 未被误拦 |
| RG9 | AI schema 拒绝非法 action `NUKE` | ✓ `action 'NUKE' not in allowed`(注:plan.py 仍以 traceback 呈现,属既有 P2-1,本轮未修) |
| RG10 | 两阶段 CREATE 全流程(prepare→apply) | ✓ completed |

### 是否还有 P0/P1

**无。** 本轮范围内的 P0-1 / P1-1 / P1-2 / P1-3 全部修复并通过实测。P2(7 项)/ P3(8 项)未动,保持原结论。

### 设计层面的说明(未扩大范围)

- `confirmed` / `overwrite_confirmed` 是 Layer-1(可信 Agent)在获得用户真实同意后写入决策的 attestation,而非来自 LLM(plan.py 产出决策时不带此字段)。这提供了对 LLM 的 defense-in-depth:AI 的 `requires_confirmation` 被完全忽略,一个仅含 AI 决策的 `apply --decision` 无法执行高风险动作。它不(也无法)防御恶意 Agent 本身——Agent 是可信编排层,这是既有设计前提。
- **文档缺口(已知的、本轮指令禁止修改)**:SKILL.md 当前记录的高风险调用示例(如 `execute.py delete "notes/Foo.md"`、`execute.py apply --decision '<json>'`)未含 `--confirmed` / `confirmed:true`。修复后这些示例字面执行会被 exit 8 拒绝。SKILL.md 需在后续轮次补上确认参数说明(本轮按指令未改 SKILL.md)。这不影响代码层安全,仅影响文档与代码的同步。

### 是否建议进入第二轮审计

**建议。** 重点关注:(1) MOVE/RENAME rollback 在更多边界下的表现(同名 backlink 自引用、MOVE 进目录后回滚、`--force` 下 drift 语义);(2) `confirmed` attestation 在完整两阶段流程中的注入点是否需要由 `policy.py` 签发以进一步收紧;(3) P2/P3 是否纳入第二轮修复范围;(4) SKILL.md 文档与新增 `--confirmed`/`--overwrite-confirmed` 的同步。
