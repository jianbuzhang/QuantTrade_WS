# QuantTrade WS — 外汇与黄金量化交易系统

面向 XAUUSD / EURUSD / GBPUSD / AUDUSD 的量化交易系统。当前迭代交付**可视化交易控制台**与**模拟交易 BFF**：
可看行情、账户、持仓、策略、风险、通讯、日志，并可完成“预览 → 确认 → 下单 → 持仓 → 审计”的闭环。

> ⚠️ 当前仅支持 **SIM 模拟模式**，不连接实盘、不构成投资建议。

![总览驾驶舱](docs/screenshots/overview.png)

## 当前版本（v0.44.0 · Iteration 44）

- 11 页可视化控制台（含治理看板）：总览 / 系统业务流 / 行情 / 账户 / 交易 / 策略 / 风险 / 通讯 / 日志 / 设置
- FastAPI BFF + 模拟行情 / 账户 / OMS / 风控 / 审计
- 手动下单：预览 → 风控检查 → 二次确认 → 幂等提交 → 持仓 → 审计
- 策略启停、平仓、一键全平（双人复核）、Kill Switch（双人复核）、告警确认
- 深色/浅色主题、离线演示、CSV 审计导出
- 两步登录（密码 + TOTP）与 TOTP 交易解锁；演示账号 trader/risk/approver/viewer，默认只读
- SSE 1.5s 实时快照 + 轮询兜底；改单、部分平仓、移动端应急平仓
- SQLite 状态/审计持久化，重启恢复；设置页查看存储状态
- 审计生产化：actor/IP/before/after、HMAC 哈希链、完整性校验、实体回放、CSV 导出
- 审计归档：每日 JSONL + SHA-256 + HMAC 校验/下载；账本 schema v2 + 每日汇总
- 配置门禁：启动期 schema 校验、明文密钥扫描、生产强制外部 JWT/AUDIT 密钥
- 行情图表：ATR/ADX、十字光标、滚轮缩放/拖拽平移、新闻倒计时
- 部分成交：限价单分片成交、部分成交后撤改、账本与持仓同步
- 启动/重连对账：快照/账本/审计链/schema 差异告警，差异时暂停下单
- 故障注入：断网重连、重复回报、乱序、重启、部分成交自动化测试
- 执行质量：滑点/P50/P95/拒单率/成交率，每日汇总与异常告警
- OMS 审计回放：逐单时间线、回放覆盖率、事件-审计关联与哈希链校验
- 账户/保证金同步：5 秒刷新、1% 偏差告警与暂停下单
- 结构化日志：JSONL、字段字典、密钥脱敏、Loki 采集配置
- Prometheus 业务指标：账户、风险、执行质量、行情、OMS、审计链
- 告警分级：P0/P1/P2/P3 路由、送达回执、升级策略与测试告警
- Runbook：P0/P1 全覆盖、处置步骤、回滚/升级与演练记录
- 幂等/恢复/灾备：参数哈希、重启检查、四类灾备演练
- 日报与 Grafana：PnL/成交/成本/对账、交易/风险/执行/OMS 看板
- 订单路由与价格保护：stop/stop_limit、0.3 ATR 偏离拒绝
- 风控审计与演练：决策回放、极端行情/断线/重复信号
- 部署冻结：版本/commit/配置哈希/检查清单
- E6 风控：参数目录、仓位计算、账户级熔断、新闻/点差/延迟过滤
- Kill Switch 文件标志与风控测试收口（state.py 覆盖率 92%）
- 数据平台：Parquet/manifest、bars API、UTC 日历、质量审计、成本入库
- 数据/特征：跨源校验、数据 CI、无前视特征框架、技术特征、特征快照
- 研究/回测：微观结构、跨品种 regime、研究模板、事件驱动内核、策略接口
- 回测引擎：next-bar 撮合、成本分解、保证金/强平、绩效报告与结果存储
- 验证体系：同构校验、IS/OOS 冻结、Walk-Forward、Purged K-Fold、参数敏感性
- 上线验证：成本压力、Monte Carlo、Go/No-Go 评分卡、S1/S2/S3 策略族与多品种参数分组
- 组合初测：相关性矩阵、组合曲线与分散化判断
- 策略冻结 v1.0：代码 hash/参数/数据 manifest/回测 run/风险检查
- 模拟盘巡检：运行进度、7 项每日检查与检查点
- 成交对比：理论/实际滑点、成交率、延迟阈值
- 告警复盘：处置动作、MTTA、Runbook SLA 与 P0/P1 闭环
- 成本校准：20% 偏差门禁、配置回退标记与校准提案
- 验收报告：6 项门禁 GO/NO-GO、阻断项与双角色签字
- 工程治理：ADR 索引、80% 覆盖率门禁、安全审计、周度风险登记、发布一致性检查
- 研究扩展：参数网格扫描/Top-N/热力图、S4 黄金 regime、S5 EUR/GBP 协整配对
- ML 元标签：Purged CV、泄漏检查、LightGBM 可选与逻辑回归回退
- 治理看板：任务/风险/ADR/发布/阻断聚合，任务清单单一事实来源
- 模拟盘自动巡检与 CSV 历史数据导入（环境/参数清单见 docs/需要你提供的环境与参数.md）
- 真实数据验证：ECB EUR/USD、GBP/USD 日线协整与 S5 配对回测
- 规范化交易表：订单/订单事件/成交/持仓逐笔落库，支持查询与快照对账
- 自动化验收：5 个 Vitest + 36 个 Playwright e2e；后端 267 个 pytest
- 质量门禁：ruff / black / mypy / pre-commit + GitHub Actions CI
- 容器化：Docker Compose（BFF + SQLite 卷 + Prometheus + Grafana）+ `/metrics`
- 系统业务流：4 阶段 12 节点、实时状态、点击节点跳转
- 生产级认证：PBKDF2 密码哈希、JWT、TOTP、限流、会话过期、RBAC
- 实时通道：WebSocket 优先 + SSE 兜底，snapshot/delta/seq、断线补帧、背压保护

## 快速开始

```powershell
python -m pip install -r requirements.txt
python -m server.main
# 或 Windows 双击 start.bat
```

打开：

- 控制台：<http://127.0.0.1:8000/>
- API 文档：<http://127.0.0.1:8000/docs>
- 设计方案：<http://127.0.0.1:8000/design>
- 任务清单：<http://127.0.0.1:8000/tasks>

也可以直接双击 `console/index.html` 进入**离线演示模式**（无后端，使用内置模拟数据）。

## 目录

```
AGENTS.md                 工程守则（必读）
configs/                  合约、风险、成本配置
server/                   FastAPI BFF、风控、模拟 OMS、行情模拟
console/                  零构建控制台（HTML/CSS/JS）
tests/                    pytest、tests/js（Vitest）、tests/e2e（Playwright）
scripts/                  启动、冒烟与 e2e 服务器脚本
docs/                     软件说明书、开发进度、ADR、API
```

## 测试

```powershell
# 后端
pytest -q
python scripts/smoke_test.py

# 质量门禁
scripts/quality.ps1

# 前端 + UI（需 Node.js 20+）
npm install
npm run test:all   # Vitest 5 + Playwright 15
```

## 文档

- [软件说明书](docs/软件说明书.md)
- [开发进度](docs/开发进度.md)
- [API 约定](docs/api.md)
- [设计方案](外汇黄金量化交易系统设计方案_v1.0.html)
- [开发任务清单](外汇黄金量化交易系统_开发任务清单_v1.0.html)
