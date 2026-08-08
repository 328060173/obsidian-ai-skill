# AUDIT_REPORT — obsidian-ai-skill

**当前审计**: 2026-08-08 第七轮(决策树改写 + CREATE 永不覆盖后)
**对象**: commit `62d6974`(master)
**方式**: 源码审查 + 隔离 /tmp vault 全量实测 + ruff/compileall
**约束**: 未修改任何生产代码/SKILL.md/README.md

---

## 总览

决策树版 SKILL.md 与 CREATE 永不覆盖改动经全量实测**无回归,一致性良好**。CREATE 现在彻底无 overwrite 能力(即使 `--confirmed`/`confirmed:true` 也 exit 9),动作-目标状态对称(CREATE↔不存在,UPDATE/APPEND↔存在)。前六轮所有安全修复(确认门/路径穿越/AI 自签剥离/rollback 矩阵/数据完整性/错误处理/key 脱敏)全无退化。发现 1 个 P2(`SKILL.md.bak` 误入库)。

| 等级 | 数量 |
|------|------|
| P0 | 0 |
| P1 | 0 |
| P2 | 1(`SKILL.md.bak` 误入库) |
| P3 | 0 |
| **总分** | **93 / 100** |
| **Release Status** | **RELEASE WITH FIXES**(删 .bak 即可 RELEASE) |

---

## P0 — 无

## P1 — 无

## P2 — 1 项

### P2-1 `SKILL.md.bak` 被误提交入 git
- **文件**: `SKILL.md.bak`(仓库根)
- **问题**: 决策树改写时 `cp SKILL.md SKILL.md.bak` 做本地备份,随后 `git add` 把它一起入库了。`.bak` 是本地备份文件,不该进版本库——增加克隆体积、混淆读者、`.gitignore` 未覆盖 `*.bak`。
- **复现**: `git ls-files | grep '\.bak$'` → `SKILL.md.bak`
- **预期**: `.bak` 不在 git;若要保留本地备份,加 `*.bak` 到 `.gitignore` 并 `git rm --cached SKILL.md.bak`。
- **修复建议**: `git rm --cached SKILL.md.bak` + `.gitignore` 加 `*.bak`。本地 .bak 文件可保留或删。

---

## 已验证正常(全过)

### CREATE 永不覆盖(新行为,T1)
| 测试 | 结果 |
|---|---|
| CREATE 覆盖(无 `--confirmed`) | ✓ exit 9 `overwrite_refused`,文件不变 |
| CREATE 覆盖(带 `--confirmed`) | ✓ exit 9,文件不变 |
| apply `CREATE + confirmed:true` | ✓ exit 9,文件不变 |
| CREATE 新文件(目标不存在) | ✓ completed |
| UPDATE 覆盖既有(`--confirmed`) | ✓ completed(覆盖走 UPDATE) |

### 动作-目标状态对称(T2)
| 动作 | 目标状态 | 结果 |
|---|---|---|
| CREATE | 必须不存在 | ✓ 永不覆盖 |
| UPDATE | 必须存在 | ✓ 不存在 → exit 5 `target_not_found` |
| APPEND | 必须存在 | ✓ 不存在 → exit 5 |

### 安全矩阵全检(T3)
| 检查 | 结果 |
|---|---|
| DELETE 无确认 | ✓ exit 8 `confirmation_required` |
| `confirmed:"false"`(非布尔) | ✓ exit 8 |
| 路径穿越 `../../etc/` | ✓ exit 4 `vault_error` |
| 非法 action `BOGUS` | ✓ exit 6 `bad_decision` |
| vault 未配置 | ✓ exit 10 `vault_not_configured` |

### AI 自签剥离(T4)
AI 产出 `confirmed:true`+`Confirmed:true`+`requires_confirmation:false` 经 `plan.py` → 全剥离(case-insensitive)→ apply exit 8,文件保留 ✓

### rollback 矩阵 7 动作(T5)
CREATE/UPDATE/DELETE/MOVE/RENAME(+backlink)/MERGE 全 drift=0,内容/backlink 完整恢复,无孤儿 ✓

### 数据完整性(T6)
多行 `\n` 解码(字面 `\n`=0)、代码块 `r"\n"` 字节保留、CRLF `\r`=2 保留、中文/emoji/表格/wikilink/引号/反斜杠全正确 ✓

### 错误处理(T7)
- analyze AI 500 → `ai_error` exit 8,无 traceback ✓
- rollback bad op_id → `not_found` exit 5,无 traceback ✓

### config key 脱敏(T8)
`config.py show` 全路径无明文 api_key ✓

### SKILL.md 一致性(T9)
决策树版 SKILL.md 的 CREATE 行(路由表 + 安全矩阵)与代码 `_enforce_create_overwrite_gate`(直接 `raise OverwriteError`)完全对齐 ✓

### 工程质量
`compileall` ✓ · `ruff check` All checks passed ✓

---

## 第七轮结论

**RELEASE WITH FIXES**。唯一待修是 `SKILL.md.bak` 误入库(P2,删之即 RELEASE)。核心安全模型、动作-目标对称、决策树版 SKILL.md 与代码一致性、全量回归矩阵均通过。建议:

1. `git rm --cached SKILL.md.bak` + `.gitignore` 加 `*.bak`(修 P2-1)
2. 修完后升级为 **RELEASE**(94/100)

> **UNVERIFIED**(保持):真实 DeepSeek/Qwen/Doubao 端到端连通性;真实 Windows 跨盘 `shutil.move`、traversal guard 在 Windows Python 的 `resolve()`;Microsoft Store `python3` shim。
