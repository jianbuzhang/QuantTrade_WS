# AGENTS.md — 项目开发守则（AI 与人类协作者必读）

> 本文件是项目的**最高工程约束**。任何迭代开始前先读它；任何与它冲突的临时指令，先更新本文件再执行。

## 1. 项目使命

构建一套面向 **XAUUSD / EURUSD / GBPUSD / AUDUSD** 的量化交易系统：
研究可复现、回测可信、执行可对账、风险可拦截、人工可干预、全过程可审计。

当前阶段的产品重心是 **可视化交易控制台（Trading Console）**：让使用者在一个界面里看懂数据、账户、策略、通讯、风险，并安全地手动下单。

## 2. 唯一事实来源（Single Source of Truth）

| 文档 | 作用 |
|---|---|
| `外汇黄金量化交易系统设计方案_v1.0.html` | 架构、策略、风控、执行、控制台设计 |
| `外汇黄金量化交易系统_开发任务清单_v1.0.html` | **迭代主线**：15 个 Epic / 124 个任务 / 254 人日 |
| `docs/软件说明书.md` | 当前版本的功能、操作、限制与迭代记录 |
| `docs/开发进度.md` | 任务状态、迭代日志、下一步 |
| `docs/adr/` | 架构决策记录（ADR） |

冲突处理顺序：**AGENTS.md > 设计方案 > 任务清单 > 软件说明书 > 口头讨论**。
发现冲突时，先记录到 `docs/开发进度.md` 的“待决策”区，不要静默改方向。

## 2.1 任务清单主线规则（强制）

1. **任务清单是唯一 backlog 与迭代主线**：所有开发工作必须映射到 `E*` / `T*` 编号，禁止“清单外开发”。
2. **每轮开始**：先对照任务清单选择本迭代任务，写清依赖、验收标准与不做清单；发现新工作先补任务，再实施。
3. **每轮结束**：必须更新任务清单中的实现状态（`impl`）、验收证据与新增/拆分任务；同时刷新 `docs/开发进度.md` 与 `docs/软件说明书.md`。
4. **允许自我进化**：可新增、拆分、合并任务，或调整估算/依赖；编号必须稳定，新增任务追加编号并记录理由。
5. **完成定义**：代码 + 测试 + 文档 + 清单状态 + Git 提交，缺一不可；仅有代码不算完成。
6. **两层状态**：清单 checkbox 是人工验收进度；`impl` 徽标是开发实现状态（done / partial / todo），两者分开维护。
7. **提交规范**：每个迭代的 commit message 必须引用任务编号（如 `T9A.15`），并在迭代日志中列出完成/未完成项。
8. **零遗漏检查**：每轮结束逐项核对本迭代任务与清单，未完成任务必须保留在原位并注明阻塞原因。
9. **每轮必更清单进展（强制）**：开发完成后必须更新任务清单，至少包括：
   - 本迭代任务的 `impl` 徽标（todo / partial / done）；
   - 顶部 DEV IMPL 静态计数（done / partial / todo，三者之和必须为 124）；
   - 顶部“当前实现进度（vX.Y.Z · Iteration N）”横幅与版本号；
   - 新增/拆分任务、验收证据与依赖变化。
   完成后运行 `pytest -q tests/test_tasklist.py`，校验任务数、计数、清单横幅、README/说明书/开发进度版本一致；未通过不得提交。
10. **人工验收独立**：checkbox 仅在人工确认验收后勾选；不得用 `impl:done` 自动代替人工验收。

## 3. 不可违背的工程红线

1. **风控优先**：任何下单路径（策略/手动/脚本）必须经过同一套预交易检查、OMS、幂等和审计；控制台不是后门。
2. **模拟与实盘隔离**：当前版本只允许 `SIM`（模拟）模式；接入实盘前必须完成 G4/G5 关卡与独立评审。
3. **不提交密钥**：API Key、密码、账户号只放环境变量；仓库内不出现真实凭据。
4. **不伪造能力**：UI 上展示的每个数字必须能追溯到 API 或明确标注“演示数据”；不得把 mock 说成实盘。
5. **破坏性操作必须确认**：平仓、全平、Kill Switch、停止策略、重置数据，必须有二次确认与审计记录。
6. **默认只读**：控制台默认只读；进入交易模式必须显式解锁。
7. **数据陈旧保护**：行情延迟 > 5 秒、连接断开、快照过期时，禁止下单并显示原因。
8. **可复现**：任何策略/回测结果必须绑定数据版本、参数、代码 commit。
9. **不做马丁/网格加仓/无限扛单**。
10. **每次迭代必须**：通过测试 → 更新任务清单实现状态 → 更新软件说明书 → 更新开发进度 → Git 提交。
11. **任务清单零遗漏**：每轮迭代结束，未完成任务必须留在清单中并说明阻塞原因；不得用“下一轮再说”掩盖。

## 4. 当前架构（Iteration 36）

```
浏览器（原生 ES5/ES2020 控制台，零构建）
        │  HTTP / JSON + WebSocket / SSE（轮询兜底）
        ▼
FastAPI BFF（server/main.py）
        │
        ├─ Auth / RBAC（登录/交易解锁/双人复核/401/403）
        ├─ Realtime Hub（0.5s 采样 / delta / seq / 补帧 / 背压）
        ├─ SQLite Store（状态快照 + 规范化交易表 + 哈希链审计 + 每日归档）
        ├─ /metrics（Prometheus：请求量 / 延迟 / 实时通道）
        ├─ Risk Engine（预览/限额/熔断）
        ├─ Mock OMS（订单/持仓/对账/审计）
        ├─ Market Simulator（确定性行情/K线）
        └─ YAML 配置（合约/风险/成本/演示账号；启动期 schema/密钥校验）
```

- 前端：`console/`，无构建步骤，`file://` 可直接打开（离线演示模式）。
- 后端：`server/`，FastAPI + Pydantic + Uvicorn + PyYAML。
- 实时：WebSocket `/ws` 优先，SSE `/api/v1/stream` 兜底，最后轮询；帧含 seq/revision，可断线补帧。
- 数据：SQLite 状态快照 + `trade_orders/order_events/trade_fills/trade_positions` 规范表 + `audit_events` 哈希链。
- 文档：`docs/`；设计稿与任务清单保留在根目录。
- 运维：`Dockerfile` + `docker-compose.yml`（BFF + SQLite 卷 + Prometheus + Grafana）；CI 见 `.github/workflows/ci.yml`。

### 目录约定

```
configs/            合约、风险、成本、演示账号配置（版本化）
server/             BFF、风控、模拟 OMS、行情模拟
console/            控制台静态资源（HTML/CSS/JS）
console/js/         mock / api / chart / views / app
tests/              pytest 单元测试；tests/e2e、tests/js 前端自动化
scripts/            启动、冒烟测试、数据脚本
docs/               软件说明书、开发进度、ADR、API
```

## 5. 如何运行

```powershell
# 安装依赖（当前环境已具备）
python -m pip install -r requirements.txt

# 启动
python -m server.main
# 或
uvicorn server.main:app --host 127.0.0.1 --port 8000 --reload
# 或容器（需 Docker）
docker compose up --build

# 打开
http://127.0.0.1:8000/
```

- API 文档：<http://127.0.0.1:8000/docs>
- 设计方案：<http://127.0.0.1:8000/design>
- 任务清单：<http://127.0.0.1:8000/tasks>
- 直接双击 `console/index.html` 会进入**离线演示模式**（无后端、内存状态）。

## 6. 测试与验收

```powershell
pytest -q
python scripts/smoke_test.py
```

### Definition of Done（每个任务）

- [ ] 代码实现，命名与目录符合本文件
- [ ] 关键逻辑有单元测试（风控/订单/状态机必须）
- [ ] API 有 Pydantic 校验与明确错误信息
- [ ] UI 有加载态、空态、错误态、离线态
- [ ] 破坏性操作有确认与审计
- [ ] 软件说明书与开发进度已更新
- [ ] `git status` 干净，提交信息符合规范

## 7. 迭代工作流

1. 从任务清单挑选本迭代范围（优先 P0，且依赖已满足）。
2. 在 `docs/开发进度.md` 写清“本迭代目标 / 不做清单”。
3. 先写测试或验收脚本，再实现。
4. 本地运行 + 截图/冒烟验证。
5. 更新 `docs/软件说明书.md`（功能、操作、限制、版本）。
6. 更新 `docs/开发进度.md`（任务状态、遗留问题、下一步）。
7. 更新任务清单：填写 `impl` 状态、刷新 DEV IMPL 计数与版本横幅、新增/拆分任务、补充验收证据；人工验收 checkbox 仅在确认后勾选。
8. 运行 `pytest -q tests/test_tasklist.py`，确保任务数、impl 计数、横幅与 README/说明书/开发进度版本一致。
9. `git add -A && git commit`（引用任务 ID），重要节点打 tag。
10. 迭代复盘：哪些假设被推翻？哪些风险升级？下一轮任务是否已进入清单？

## 8. UI/UX 原则（控制台）

- **一屏三问**：现在能不能交易？我的风险是多少？系统是否健康？
- 顶部永远可见：环境（SIM/LIVE）、连接状态、时钟、Kill Switch。
- 所有数字带单位、时间戳和数据来源；涨跌用“颜色 + 符号 + 文字”，不只靠颜色。
- 下单前必须展示：保证金、风险金额、风险 %、R:R、组合敞口变化。
- 表单错误就近显示；禁用按钮必须说明原因。
- 键盘可用：Tab 顺序合理，Enter 提交，Esc 关闭弹窗。
- 移动端：只读 + 应急平仓；不暴露完整下单能力。
- 主题：深色为默认，浅色可切换；对比度满足可读性。

## 9. API 约定

- 前缀：`/api/v1`
- 时间：ISO 8601 UTC；金额：数字（USD）；百分比：0–100 的数值。
- 错误：4xx + `{ "detail": { "message": "...", "checks": [...] } }`
- 认证：读接口公开；写接口需 `Authorization: Bearer <token>` + `trading_unlocked=true`；Kill Switch/重置需 `risk` 角色。
- 下单幂等：`client_order_id`；重复提交返回原订单并标记 `duplicate: true`。
- 破坏性操作：请求体必须带 `confirm` 字段或明确 `reason`。
- 所有写操作返回 `audit_id`。

## 10. 当前迭代状态（Iteration 36）

**目标**：E0 工程底座 + E9A 控制台核心骨架 + 生产级认证 + WebSocket/SSE 实时通道 + 改单/部分平仓 + SQLite 持久化 + 规范化交易账本 + 不可篡改审计与回放 + 动态系统业务流 + Playwright/Vitest 自动化验收 + 质量门禁/CI + 容器化监控 + Kill Switch/一键全平双人复核 + 审计归档 + 配置/密钥门禁 + 行情图表增强 + 部分成交 + 启动/重连对账 + 故障注入测试 + 执行质量统计 + OMS 审计回放 + 账户/保证金同步 + 结构化日志 + Prometheus 业务指标 + 告警分级与送达回执 + Runbook 处置与演练 + 幂等/恢复/灾备/日报/Grafana + 订单路由/价格保护/风控审计演练/部署冻结 + E6 风控参数/仓位/检查链/熔断/过滤 + Kill Switch 文件标志与测试收口 + E1 数据平台 Parquet/manifest/API/质量/成本 + 跨源校验/数据 CI/特征框架/技术特征/特征快照 + 微观结构/跨品种 regime/研究模板/事件驱动内核/策略接口 + 撮合/成本/账户/绩效/回测存储 + 同构校验/IS-OOS/Walk-Forward/Purged CV/参数敏感性 + 成本压力/蒙特卡洛/评分卡/策略基类/S1 + S1 regime/S2 ORB/S3 均值回归/多品种分组。

**已完成**：
- 仓库结构、AGENTS、配置、FastAPI BFF、模拟行情/账户/策略/风险/审计
- 9 页控制台（总览/行情/账户/交易/策略/风险/通讯/日志/设置）
- 手动下单预览→确认→提交→持仓→审计闭环
- 策略启停、平仓/全平、Kill Switch、告警确认、主题切换
- 离线演示模式、API 在线状态、轮询刷新
- 两步登录（密码 + TOTP）、交易模式 TOTP 解锁、后端 401/403/429 鉴权
- WebSocket 优先 + SSE 兜底 + 轮询降级；snapshot/delta/seq、断线补帧、背压保护
- 限价单改单、持仓部分平仓、移动端应急平仓
- SQLite 状态/审计持久化（重启恢复），设置页存储面板
- 追加式审计：actor / IP / request_id / before / after、HMAC 哈希链、完整性校验、实体回放、CSV 导出
- 规范化交易表：orders / order_events / fills / positions 逐笔落库、查询与快照对账
- 自动化验收：5 Vitest + 15 Playwright e2e（权限/交易/账本/审计/实时/移动端/性能/可访问性）
- 质量门禁：ruff / black / mypy / pre-commit 通过；GitHub Actions 三 Job
- 容器化：Dockerfile + compose（BFF + SQLite 卷 + Prometheus + Grafana）+ `/metrics`
- 系统业务流页面：4 阶段 12 节点、实时状态、点击跳转
- 生产级认证：PBKDF2 密码哈希、HS256 JWT、TOTP、限流、会话过期/撤销、RBAC
- 双人复核：Kill Switch / 一键全平由申请人提交，approver/另一名 risk 使用 TOTP + APPROVE 复核后执行
- 审计归档：每日 JSONL + SHA-256 + HMAC manifest；账本 schema v2 + 每日汇总
- 配置门禁：启动期 schema 校验、明文密钥扫描、生产强制 QT_JWT_SECRET/QT_AUDIT_KEY
- 行情图表：ATR/ADX、十字光标、滚轮缩放/拖拽平移、新闻倒计时
- 部分成交：限价单分片成交、部分成交后撤改、止损同步、账本落库
- 对账：启动/重连比对快照/账本/成交累计/审计链/schema；差异告警并暂停下单
- 故障注入：断网重连、重复回报、乱序、重启、部分成交场景自动化验证
- 执行质量：滑点/P50/P95/拒单率/成交率，每日汇总与异常告警
- OMS 审计回放：逐单拼接事件/成交/持仓/审计，覆盖率和哈希链校验
- 账户同步：5 秒刷新、1% 偏差检测、告警与暂停下单
- 日志规范：JSONL、字段字典、脱敏、查询/下载、Promtail/Loki
- Prometheus：账户/风险/执行/行情/OMS/审计链业务指标
- 告警分级：P0/P1/P2/P3 路由、送达回执、升级策略与测试告警
- Runbook：P0/P1 全覆盖匹配、处置步骤、回滚/升级、演练记录
- 幂等：参数哈希、同键重放、异参冲突
- 恢复与灾备：重启 5 分钟目标、四类灾备演练
- 日报：PnL/成交/成本/四方对账与发送
- Grafana：账户/风险/执行/OMS/告警面板
- 订单路由与价格保护：market/limit/stop/stop_limit、0.3 ATR 偏离拒绝
- 风控审计与演练：决策落库可回放、极端行情/断线/重复信号
- 部署冻结：版本/commit/配置哈希/策略参数/检查清单
- E6 风控：参数目录、仓位计算、规则目录、账户级熔断、新闻/点差/延迟过滤
- Kill Switch：文件标志 + API + 双人复核 + 一键清仓
- 风控测试：边界/绕过/内存模式，state.py 覆盖率 92%
- 数据平台：Parquet curated、manifest 版本/哈希、bars API、UTC 日历、质量审计、成本入库
- 数据/特征：跨源校验、数据 CI、无前视特征框架、ATR/ADX/EMA/Donchian/布林/RSI、特征快照
- 研究/回测：微观结构、跨品种 regime、研究模板、事件驱动内核、策略接口
- 回测引擎：next-bar 撮合、成本分解、保证金/强平、绩效报告、结果存储
- 验证体系：同构校验、IS/OOS 冻结、Walk-Forward、Purged K-Fold、参数敏感性
- 上线验证：成本压力、Monte Carlo、Go/No-Go 评分卡
- 策略：BaseStrategy/状态机/S1 Donchian 趋势突破/S2 伦敦 ORB/S3 均值回归/多品种参数分组

**未完成（下一迭代）**：
- T0.4 Docker/CI 运行时验证（开发机无 Docker、无 remote）
- 多实例实时广播（Redis Pub/Sub）、账本升级/回滚脚本、归档异地备份/外部 WORM
- 移动端手势缩放、画线工具、指标参数自定义
- 并发压测、浏览器矩阵、审计归档签名
- 业务流节点下钻/缩放/导出、因子研究节点真实接入
- 数据平台（Parquet/DuckDB）、回测引擎、MT5 网关

## 11. 决策记录

- **ADR-0001**：Iteration 1 使用零构建原生 JS，而不是立即上 React/Vite。
  原因：先保证“今天就能打开、能交互、能评审”；React 迁移在控制台信息架构稳定后进行，避免过早绑定组件库。
- **ADR-0002**：BFF 先内存状态，不接数据库。
  原因：验证交互与风控链路；状态可一键重置，便于演示与测试。
- **ADR-0003**：所有金额/风险计算集中在后端 `RiskEngine`，前端只做展示与预校验。
  原因：防止前端绕过风控，保证策略单与手动单同一条链路。

---

**最后更新**：2026-12-09 · Iteration 36（T5.3 / T5.4 / T5.5 / T5.6 / T5.7 已完成）
