# 安全审计（T13.3）

> 版本：v0.39.0 · SIM  
> 脚本：`scripts/security_audit.py`  
> 最近执行：2026-12-09 · 结果：PASS

## 1. 审计范围

- `server/`、`configs/`、`console/`、`scripts/` 中的文本文件；
- Git 跟踪文件中的 `.env`、数据库、`data/`、`secrets/`；
- `.gitignore` 对数据、密钥、数据库的忽略规则；
- 生产密钥环境变量要求；
- 演示开关与写接口鉴权守卫。

## 2. 检查项

| ID | 检查 | 通过标准 |
|---|---|---|
| `hardcoded_secrets` | 硬编码密钥 | 无 AWS Key、私钥、字面量 JWT/Audit Key、长 Bearer token |
| `tracked_runtime_files` | 运行时/密钥文件 | Git 未跟踪 `.env`、`*.sqlite3`、`data/`、`secrets/` |
| `gitignore` | 忽略规则 | 包含 `.env`、`data/`、`*.sqlite3` |
| `production_secrets` | 生产密钥 | `QT_JWT_SECRET`、`QT_AUDIT_KEY` 只从环境变量读取 |
| `demo_flags` | 演示开关 | 显式 `demo_mode: true` 与 `demo_only: true` |
| `auth_guards` | 鉴权守卫 | `require_unlocked` / `require_risk` / `require_approver` 存在 |

## 3. 执行

```powershell
python scripts/security_audit.py
python scripts/security_audit.py --json
pytest -q tests/test_security_audit.py
```

## 4. 当前结果

```text
[OK] 无硬编码密钥: 0 findings
[OK] 未跟踪运行时/密钥文件: none
[OK] 忽略数据/密钥/数据库: .env / data/ / *.sqlite3
[OK] 生产密钥走环境变量: QT_JWT_SECRET + QT_AUDIT_KEY
[OK] 演示开关显式标注: demo_mode=true, demo_only=true
[OK] 写接口鉴权守卫存在: require_unlocked / require_risk / require_approver
RESULT: PASS
```

## 5. 限制

- 离线静态审计，不替代依赖漏洞扫描、SAST/DAST 与渗透测试；
- 不检查操作系统文件权限与密钥管理服务；
- 演示账号 TOTP/密码哈希为 DEMO ONLY，实盘前必须关闭 demo 模式并轮换密钥；
- 外部 Webhook、邮件、MT5 凭据仍需单独审计。
