# QT Console BFF API（v0.43.0）

Base URL：`http://127.0.0.1:8000/api/v1`  
交互式文档：<http://127.0.0.1:8000/docs>

> 当前为 SIM 模拟环境。所有数据、订单、持仓与盈亏均为模拟，不连接真实经纪商。

## 1. 约定

- 请求/响应：`application/json; charset=utf-8`
- 时间：ISO 8601 UTC（如 `2026-12-05T14:05:00+00:00`）
- 金额：USD 数字；百分比：0–100 的数值
- 写操作返回 `audit_id`
- 下单幂等：`client_order_id`；重复提交返回原订单并带 `duplicate: true`
- 错误：4xx + `{ "detail": { "message": "...", "preview": {...} } }`

### 1.1 认证与权限（演示）

读接口公开；写接口需要：

```http
Authorization: Bearer <token>
```

角色：

| 角色 | 权限 |
|---|---|
| `trader` | 下单、撤单、平仓、全平、策略启停/平仓 |
| `risk` | 交易权限 + 申请/复核 Kill Switch、一键全平 + 重置演示 |
| `approver` | 复核/驳回 Kill Switch、一键全平申请；不可交易 |
| `viewer` | 只读（可确认告警） |

演示账号密码均为 `demo1234`。登录为两步：

1. `POST /auth/login` 验证密码，返回短时 `pre_token`（TOTP 挑战）；
2. `POST /auth/totp` 提交 6 位 TOTP，返回 HS256 JWT；
3. `POST /auth/unlock` 再次提交 TOTP，解锁交易。

演示环境可调用 `GET /auth/totp-preview?username=trader` 获取当前 TOTP（生产必须关闭）。  
密码使用 PBKDF2-HMAC-SHA256（260k 迭代 + 随机盐）；连续失败 5 次锁定 5 分钟；JWT 默认 8 小时过期。

### 1.2 持久化

状态、持仓、订单、策略、告警与审计保存在 SQLite 单文档快照中：

- 默认路径：`data/qt_console.sqlite3`
- 可用 `QT_DB_PATH` 环境变量覆盖（测试/多环境隔离）
- 每次写操作后自动保存；启动时恢复
- `GET /snapshot` 的 `system.storage` 返回模式、路径、大小、最后写入时间
- 审计写入独立的 `audit_events` 追加表，含请求上下文（actor/IP/request_id）、before/after 与 HMAC-SHA256 哈希链

生产环境应改为规范化表 + 外部 WORM/时间戳 + 归档/备份。

### 1.3 实时通道

控制台优先使用 WebSocket，失败后降级 SSE，再失败降级轮询。

- WebSocket：`ws://127.0.0.1:8000/ws`（HTTPS 下为 `wss://`）
- SSE：`GET /api/v1/stream`
- 可观测：`GET /api/v1/realtime`

连接后先收到全量 `snapshot`，之后收到 `delta`：

```json
{ "type": "snapshot", "seq": 41, "revision": 0, "ts": 1765000000.1, "data": { "meta": {}, "account": {} } }
{ "type": "delta", "seq": 42, "revision": 0, "ts": 1765000000.6,
  "changed": ["account", "quotes", "positions"],
  "data": { "account": {}, "quotes": {}, "positions": [], "meta": { "server_time": "..." } } }
```

- `seq`：帧序号，单调递增；客户端发现缺口应请求补帧；
- `revision`：交易状态版本，每次写操作/审计事件递增；
- 断线重连：SSE 使用 `Last-Event-ID`（或 `?since=`），WS 使用 `?since=`；
- 服务端保留最近 600 帧（约 5 分钟）；超出历史则返回全量快照；
- 慢客户端触发背压：丢弃旧 delta 并以最新快照重新同步；
- 交易写操作禁止通过实时通道提交，必须走鉴权 REST。

WebSocket 客户端可发送：

```json
{ "action": "ping", "ts": 1765000000 }
{ "action": "snapshot" }
{ "action": "resync", "since": 42 }
```

服务端响应 `pong`（含 `echo`）、`snapshot` 或补齐的 `delta`。

### 1.4 认证接口

#### POST `/auth/login`

```json
{ "username": "trader", "password": "demo1234" }
```

响应（不返回 access token）：

```json
{
  "stage": "totp",
  "pre_token": "…",
  "expires_in": 300,
  "username": "trader",
  "name": "Demo Trader"
}
```

#### POST `/auth/totp`

```json
{ "pre_token": "…", "code": "123456" }
```

响应：

```json
{
  "token": "…",
  "username": "trader",
  "name": "Demo Trader",
  "role": "trader",
  "trading_unlocked": false,
  "expires_at": 1765000000
}
```

#### GET `/auth/totp-preview?username=trader`

仅 `demo_mode=true` 且 `allow_totp_preview=true` 时可用；返回当前演示码与 otpauth URI。生产环境必须关闭。

#### GET `/auth/me`

Header 带 token，返回当前会话。

#### POST `/auth/unlock`

需要 JWT。提交 6 位 TOTP：

```json
{ "code": "123456" }
```

成功后 `trading_unlocked: true`；viewer 角色拒绝。

#### POST `/auth/logout`

注销当前 token。

---

## 2. 读取接口

### GET `/health`

```json
{
  "status": "ok",
  "app": "QT Console BFF",
  "version": "0.28.0",
  "mode": "SIM",
  "uptime_s": 120,
  "kill_switch": false
}
```

### GET `/snapshot`

返回控制台全量快照，主要字段：

```json
{
  "meta": { "server_time": "...", "mode": "SIM", "version": "0.21.0", "revision": 12, "seq": 42, "source": "simulator" },
  "account": {
    "id": "1029384", "broker": "IC Markets", "currency": "USD", "mode": "SIM",
    "balance": 100000, "equity": 100493.9, "floating_pnl": 493.9,
    "margin_used": 9294.67, "free_margin": 91199.23, "margin_level": 1081.2,
    "leverage": 30, "effective_leverage": 2.77,
    "day_pnl": 993.9, "day_pnl_pct": 1.0, "drawdown_pct": 1.28
  },
  "quotes": { "XAUUSD": { "bid": 2648.24, "ask": 2648.46, "spread": 0.22, "change_pct": 0.42 } },
  "positions": [
    { "id": "POS-1001", "symbol": "XAUUSD", "side": "buy", "qty": 0.5, "entry": 2641.2,
      "current": 2648.24, "sl": 2632.0, "tp": 2665.0, "pnl": 352.0, "pips": 704.0,
      "margin": 4402.0, "risk_amount": 460.0, "strategy": "S1" }
  ],
  "orders": [],
  "strategies": [],
  "risk": {
    "limits": { "per_trade_risk_pct": 0.5, "max_daily_loss_pct": 2.0, "max_open_positions": 6 },
    "usage": { "risk_used_pct": 46, "risk_bucket_pct": 0.97, "open_positions": 3 },
    "buckets": [],
    "kill_switch": false
  },
  "connectivity": { "gateway": "online", "heartbeat_ms": 12, "tick_age_s": 0.3 },
  "alerts": [],
  "audit": [],
  "system": { "modules": [], "features": [], "endpoints": [] },
  "equity_curve": []
}
```

### GET `/stream`

SSE 实时通道（只读）。连接先收到全量快照，之后收到 delta，帧带 `id` 供断线补帧：

```text
retry: 1000
id: 42
data: {"type":"snapshot","seq":42,"revision":12,"data":{"meta":{...},"account":{...}}}

id: 43
data: {"type":"delta","seq":43,"revision":12,"changed":["quotes"],"data":{"quotes":{...}}}
```

- 断线自动重连时浏览器发送 `Last-Event-ID`，服务端补发缺失帧；
- 也可显式 `GET /stream?since=42`；
- 15 秒无帧发送 `: keep-alive` 注释行。

### WS `/ws`

WebSocket 实时通道。查询参数 `since` 可选；连接后先发 `snapshot` + `hello`，随后广播 `delta`。支持 `ping` / `snapshot` / `resync` 三个客户端动作。

### GET `/realtime`

实时通道可观测信息：

```json
{
  "transport": "ws+sse",
  "interval_ms": 500,
  "seq": 42,
  "revision": 12,
  "clients": 2,
  "history": 42,
  "frames": 42,
  "deltas": 42,
  "snapshots": 2,
  "backpressure": 0,
  "uptime_s": 3600
}
```

### POST `/audit/archive?date=YYYY-MM-DD`

需要 risk 角色 + 交易解锁。默认归档昨日。生成：

- `data/archives/audit-<date>.jsonl`：逐行审计事件；
- `data/archives/audit-<date>.json`：`count` / `first_seq` / `last_seq` / `sha256` / `signature`。

### GET `/audit/archives`

需要登录，返回归档 manifest 列表。

### GET `/audit/archives/{date}/verify`

需要登录。校验文件哈希、manifest HMAC 签名、事件数量、首尾哈希与链内 `prev_hash` 连续性。

### GET `/audit/archives/{date}/download`

需要登录，下载 JSONL 归档。

### GET `/execution/summary?date=YYYY-MM-DD`

执行质量每日汇总：

```json
{
  "date": "2026-12-07",
  "orders_submitted": 4,
  "orders_filled": 3,
  "orders_rejected": 1,
  "fills": 5,
  "filled_qty": 1.2,
  "avg_slippage_pips": 0.12,
  "p50_latency_ms": 45,
  "p95_latency_ms": 120,
  "reject_rate_pct": 20.0,
  "fill_rate_pct": 85.7,
  "alerts": 0
}
```

指标由 `trade_orders`、`trade_fills`、`ORDER_REJECTED` 审计计算并写入 `execution_daily`。

### POST `/execution/recompute?date=YYYY-MM-DD`

需要 risk 角色 + 交易解锁，强制重算当日执行质量。

### GET `/oms/audit/summary?limit=200`

OMS 回放覆盖率。按订单返回事件、成交、持仓、审计计数与缺口：

```json
{
  "total": 3,
  "replayable": 3,
  "incomplete": 0,
  "coverage_pct": 100.0,
  "chain": { "ok": true, "checked": 763, "total": 763, "head_seq": 763 },
  "items": [
    {
      "id": "ORD-1001",
      "symbol": "XAUUSD",
      "status": "FILLED",
      "events": 1,
      "audits": 2,
      "fills": 1,
      "positions": 1,
      "complete": true,
      "missing": []
    }
  ]
}
```

### GET `/oms/orders/{order_id}/replay`

单笔订单全链路回放：

- `order`：订单主记录；
- `events`：`order_events` 状态迁移；
- `fills` / `positions`：成交与持仓映射；
- `audits`：关联审计（实体、audit_id、持仓 id）；
- `timeline`：按时间排序的统一时间线（audit / state / fill）；
- `checks`：订单、状态迁移、审计、关联、成交、持仓、哈希链检查；
- `complete` / `missing`：是否完整回放及缺口；
- `chain`：审计哈希链状态。

订单存在但存在缺口时返回 200 与 `complete=false`；订单不存在返回 404。

### GET `/account/sync`

账户/保证金同步状态：

```json
{
  "ok": true,
  "source": "sim-broker",
  "checked_at": "2026-12-07T10:00:00+00:00",
  "interval_s": 5.0,
  "tolerance_pct": 1.0,
  "drift_pct": 0.0,
  "fields": {
    "equity": {"local": 100585.2, "broker": 100585.2, "drift_pct": 0.0}
  },
  "broker": {"open_positions": 3}
}
```

### POST `/account/sync`

需要 trader + 交易解锁；立即同步并写 `ACCOUNT_SYNC_MANUAL` 审计。

### GET `/logs?level=&event=&q=&limit=&offset=&date=`

结构化 JSONL 日志检索，返回 `items/total/limit/offset/filters`。

### GET `/logs/schema`

字段字典、日志级别、脱敏键、Loki 标签与保留策略。

### GET `/logs/download?date=YYYY-MM-DD`

下载当日 JSONL 日志文件。

### GET `/alerts/dispatch`

告警路由、通道状态、升级策略与最近送达回执：

```json
{
  "total": 4,
  "escalations": 0,
  "by_channel": {"console": 4},
  "recent": [
    {"alert_id": "AL-1101", "level": "P1", "channel": "console", "status": "delivered"}
  ],
  "config": {
    "routes": {"P0": ["console", "webhook"], "P1": ["console", "webhook"]},
    "channels": {"console": {"enabled": true}, "webhook": {"configured": false}},
    "escalation": {"P0": {"after_minutes": 5}, "P1": {"after_minutes": 15}}
  }
}
```

### POST `/alerts/test?level=P1`

需要 risk 角色 + 交易解锁；发送测试告警并返回告警与送达回执。未配置 Webhook 时明确返回 `skipped`。

### GET `/runbooks`

Runbook 列表、P0/P1 覆盖与最近演练：

```json
{
  "items": [
    {"id": "RB-P0-KILL", "title": "Kill Switch 处置", "levels": ["P0"], "owner": "risk-on-call"}
  ],
  "coverage": {
    "ok": true,
    "levels": {"P0": {"covered": 1, "total": 1, "coverage_pct": 100.0}},
    "drills": 2
  }
}
```

### GET `/runbooks/coverage`

仅返回 P0/P1/P2/P3 覆盖、缺口告警与演练统计。

### GET `/alerts/{alert_id}/runbook`

按告警标题/来源匹配具体 Runbook，找不到时返回该级别兜底手册。

### POST `/runbooks/{runbook_id}/drill?notes=...`

需要 risk 角色 + 交易解锁；记录演练并写 `RUNBOOK_DRILL` 审计。

### GET `/idempotency`

幂等键、订单映射与重放次数：

```json
{"total": 3, "hits": 2, "items": [{"key": "CLI-1", "order_id": "ORD-1101", "hits": 1}]}
```

同键同参提交返回原订单（`duplicate=true`、`idempotent_replay=true`）；同键异参返回 409。

### POST `/idempotency/purge?days=7`

需要 risk；清理过期幂等键并写 `IDEMPOTENCY_PURGED` 审计。

### GET `/recovery`

状态快照与恢复检查：`ok`、`restore_seconds`、`target_seconds=300`、`within_target`、检查项与订单/持仓计数。

### POST `/recovery/check`

需要 risk；重新执行恢复检查并写 `RECOVERY_CHECK` 审计。

### GET `/drills`

灾备演练场景与最近记录（process_restart / network_partition / disk_full / mt5_crash）。

### POST `/drills/{scenario}?notes=...`

需要 risk；执行非破坏性自动检查，记录结果并写 `DISASTER_DRILL` 审计。

### GET `/reports/daily?date=YYYY-MM-DD`

每日 PnL、订单/成交、开平仓、成本、执行质量与四方对账检查。

### POST `/reports/daily/send?date=YYYY-MM-DD`

需要 risk；生成日报并通过告警通道发送，写 `REPORT_SENT` 审计。

### GET `/risk/decisions?limit=&offset=&ok=`

风控决策审计列表：输入、规则、结果、actor、request_id、audit_id。

### GET `/risk/decisions/{id}`

单次风控决策详情，可直接用于拒单复盘。

### POST `/risk/decisions/{id}/replay`

需要 risk；用原始输入重新执行预检，返回 `original` / `replay` / `same_result` / `diffs`。

### GET `/risk/drills`

风控演练场景与最近记录：`extreme_move`、`disconnect`、`duplicate_signal`。

### POST `/risk/drills/{scenario}`

需要 risk；执行风控演练并写 `RISK_DRILL` 审计。

### GET `/deployment/freeze`

模拟盘冻结预览：版本、git commit、配置 SHA-256、策略参数、检查清单、`ready`。

### POST `/deployment/freeze`

需要 risk；全部检查通过后生成 `freeze-*.json` 并写 `DEPLOYMENT_FROZEN` 审计。

### GET `/risk/parameters`

风控参数版本、limits 与规则目录：

```json
{
  "source": "configs/risk.yaml",
  "version": "v1.0",
  "limits": {"per_trade_risk_pct": 0.5, "max_daily_loss_pct": 2.0, "spread_z_limit": 3.0},
  "rule_count": 24
}
```

### GET `/risk/rules`

预交易规则清单（rule id、标签、fail/warn 级别）。

### POST `/risk/position-size`

```json
{"symbol": "EURUSD", "entry": 1.0850, "stop": 1.0800, "risk_pct": 0.5}
```

返回 `suggested_lots`、`pip_distance`、`actual_risk`、`actual_risk_pct`、`capped_by_max_lot`。

### GET `/risk/breakers`

账户级熔断状态：`active`、`reasons`、日/周/月亏损、回撤、连续亏损与检查结果。

### POST `/risk/breakers/reset?reason=...`

需要 risk；人工复位熔断并写 `RISK_BREAKER_RESET` 审计。

### GET `/data/overview`

数据平台概览：manifest 版本、数据集数、总行数、质量结果、成本表。

### GET `/data/manifest`

manifest 全量内容（数据集路径、SHA-256、行数、版本）。

### GET `/data/bars?symbol=&timeframe=&start=&end=&limit=&columns=`

统一 bars 读取，支持列裁剪与 limit；返回 `data`、`columns`、`manifest_version`。

### POST `/data/generate?symbol=&timeframe=&start=&end=`

需要 risk；生成确定性 SIM bars（周一至周五）并写入 curated Parquet + manifest。

### GET `/data/quality?symbol=&timeframe=`

数据质量审计：重复、OHLC 非法、负点差、零点差（warn）、缺口、跳变（warn）。

### GET `/data/calendar?start=&end=`

UTC 交易日历，周一至周五开市。

### GET `/data/costs`

成本表：commission、swap long/short、pip、合约、典型点差。

### POST `/data/costs/rebuild`

需要 risk；从 `configs/costs.yaml` 重建成本 Parquet。

### GET `/data/cross-source?symbol=&timeframe=`

跨源校验：价格偏差 max <0.1%、点差误差 max <20%、缺失时间戳。

### GET `/data/ci` / POST `/data/ci/run`

数据 CI：manifest 哈希、数据集质量、成本表、UTC 日历；POST 需要 risk 并归档报告。

### GET `/features/spec`

特征规范、参数与无前视约束。

### GET `/features/overview`

特征快照概览：manifest 版本、数据集数、行数、参数哈希。

### GET `/features/snapshot?symbol=&timeframe=&limit=`

读取特征 Parquet 快照。

### POST `/features/build?symbol=&timeframe=&start=&end=`

需要 risk；生成特征快照并写入 feature manifest，绑定输入数据 manifest 版本。

### GET `/research/summary?symbol=&timeframe=&limit=`

研究摘要：行数、收益/波动/ATR/RSI、regime 分布、特征规范。

### POST `/research/export?symbol=&timeframe=&limit=`

需要 risk；导出信号 CSV（ts/close/signal/reason/ema/atr/adx/rsi）到 `data/market/research/`。

### POST `/backtest/run?symbol=&timeframe=&strategy=ema_cross&fast=&slow=&qty=&limit=`

需要 risk；运行回测、计算绩效、落盘结果并写 `BACKTEST_RUN` 审计。

### GET `/backtest/runs`

回测结果索引（run_id、时间、品种/周期、策略、指标、数据版本、commit）。

### GET `/backtest/runs/{run_id}`

回测结果详情：指标、成本、账户、订单、成交、权益曲线。

### 验证接口

- `GET /validation/frozen`：冻结数据集 manifest；
- `POST /validation/split?symbol=&timeframe=&oos_months=&is_months=`：IS/OOS 划分边界；
- `POST /validation/freeze?name=&symbol=&timeframe=`（risk）：冻结 Parquet + manifest；
- `POST /validation/oos-access?name=&reason=`（risk）：记录 OOS 访问并审计；
- `GET /validation/oos-access`：OOS 访问日志；
- `GET /validation/cv?n_samples=&n_splits=&purge=&embargo=`：Purged K-Fold 与朴素 CV 对比；
- `GET /validation/sensitivity?symbol=&timeframe=&fast=&slow=`：±20% 参数矩阵与平台区。

### GET `/validation/cost-stress?symbol=&timeframe=&fast=&slow=`

成本压力：点差×2、佣金×1.5、滑点可配；返回 baseline/stressed 指标与 `ok`。

### GET `/validation/monte-carlo/{run_id}?simulations=&seed=`

Monte Carlo：trade bootstrap 与 block bootstrap 的终值/回撤分位与盈利概率。

### GET `/validation/scorecard/{run_id}?simulations=&seed=`

上线评分卡：收益/Sharpe/回撤/PF/样本/压力/MC，输出 `go`、`score` 与逐项结果。

### GET `/research/s1-analysis?symbol=&timeframe=`

S1 按 regime/年份拆分绩效，Donchian/ADX/ATR 参数网格与 best。

### GET `/research/parameter-groups?symbols=&timeframe=`

黄金/外汇参数分组、组内共识参数与理由。

### GET `/research/portfolio?symbol=&timeframe=`

组合初测：权重归一、相关性矩阵、组合权益曲线、最佳单策略与分散化判断。

### GET `/strategies/freeze`

策略冻结 v1.0 清单：代码 SHA-256、参数与 schema、数据 manifest、回测 run、4 项检查。

### POST `/strategies/freeze`

冻结策略 v1.0（risk），写入 `data/freeze/strategy-v1.0.json` 并返回 `audit_id`。

### GET `/simulation/status`

模拟盘运行状态、进度、剩余天数与 7 项巡检结果。

### POST `/simulation/start?days=28`

启动模拟盘运行（risk，1–120 天），返回 `run_id` 与计划结束时间。

### POST `/simulation/checkpoint?notes=`

写入每日检查点（risk），追加 `data/simulation/checkpoints.jsonl`。

### GET `/validation/execution-compare?run_id=&date=`

理论/实际滑点、成交率、延迟对比；滑点 ≤1.5 倍、成交率 ≥80%、延迟 ≤3 倍为通过。

### GET `/alerts/reviews`

告警复盘覆盖率、MTTA、Runbook SLA；至少 3 条且 P0/P1 全部复盘才通过。

### POST `/alerts/{alert_id}/review`

提交复盘（risk）：`disposition`、`actions[]`、`notes`、`resolved_at`；无匹配 Runbook 或空动作返回 400。

### GET `/validation/cost-calibration?symbol=&date=`

成本校准：点差取 SIM 点差历史、滑点取执行汇总；佣金/swap 无观测时标记 `config_fallback`；偏差 ≤20%。

### POST `/validation/cost-calibration/apply`

生成校准提案（risk，`confirm=CALIBRATE`），写入 `data/market/costs/`，不自动热加载配置。

### GET `/simulation/acceptance`

验收报告：模拟进度、成交质量、成本偏差、告警复盘、P0/P1 闭环、策略冻结 6 项门禁 → GO / NO-GO。

### POST `/simulation/acceptance/sign`

验收签字（risk/approver，`confirm=SIGN`，`decision=APPROVED|REJECTED`），签名追加落盘并写审计。

### GET `/risk/register`

周度风险登记：评分、critical/high、责任人、复核日期、逾期提醒。

### POST `/risk/register`

新增风险条目（risk）：`week`、`title`、`owner`、`likelihood`、`impact`、`mitigation`、`review_date`。

### POST `/risk/register/{entry_id}/status`

更新风险状态（risk）：`status=open|monitoring|closed`；关闭必须填写 `reason`。

### POST `/backtest/scan?symbol=&timeframe=&limit=`

参数网格扫描（risk）：body `{strategy, grid, top_n}`；返回 Top-N、二维热力图与 best 重跑一致性。组合上限 200。

### GET `/research/cointegration?symbol_a=&symbol_b=&timeframe=&window=`

EUR/GBP 价差诊断：滚动 beta、spread、z-score、收益率相关性、半衰期。

### POST `/backtest/pair?symbol_a=&symbol_b=&timeframe=&window=&entry_z=&exit_z=`

协整配对回测（risk）；价差相关性不足时返回 `ok=false`，`trades=0`，禁止交易。

### POST `/research/meta-label?symbol=&timeframe=&limit=`

ML 元标签（risk）：body `{strategy, horizon, folds, threshold, embargo}`。返回 Purged CV 每折指标、OOS、泄漏检查与特征权重；LightGBM 缺失时使用逻辑回归并返回 `backend=logistic_fallback`。

### GET `/governance/board`

迭代治理看板：任务 done/partial/todo、优先级分布、部分完成原因、P0 待开发、风险登记、ADR、发布与阻断项。只读聚合，任务状态直接解析任务清单。

### GET `/simulation/auto`

自动巡检状态：是否启用、今日是否已写、漏检天数、连续天数、轮询秒数。

### POST `/simulation/auto/checkpoint`

手动触发自动检查点（risk）；同一 UTC 日重复调用返回 `recorded=false`。

### GET `/simulation/checkpoints?limit=`

检查点历史与每日进度。

### GET `/data/import/files`

列出 `data/import` 下的 CSV 文件。

### POST `/data/import/validate?path=&symbol=&timeframe=`

校验 CSV：UTC、OHLC、重复时间戳、正价格、路径限制。

### POST `/data/import/csv?path=&symbol=&timeframe=`

导入 CSV（risk），写入 Parquet + manifest，来源 `csv_import`。

### GET `/reconcile`

返回最近一次启动/重连对账结果：

```json
{
  "ok": true,
  "source": "startup",
  "checked_at": "2026-12-07T08:00:00+00:00",
  "orders_checked": 4,
  "positions_checked": 4,
  "audit_ok": true,
  "schema_version": 2,
  "diffs": []
}
```

差异类型：`order_missing` / `order_mismatch` / `order_extra` / `fill_qty_mismatch` / `position_missing` / `position_mismatch` / `position_extra_open` / `audit_chain` / `schema_version`。对账不自动修复；差异存在时新订单会被拒绝。

### POST `/reconcile/run`

需要 risk 角色 + 交易解锁，手动重新对账。

### GET `/ledger/schema`

返回账本 schema 版本（当前 2）。

### GET `/ledger/daily?date=YYYY-MM-DD`

需要登录。返回当日订单、成交、开平仓与已实现盈亏汇总：

```json
{
  "date": "2026-12-06",
  "schema_version": 2,
  "orders_created": 4,
  "orders_filled": 3,
  "fills": 3,
  "closed_qty": 0,
  "realized": 0,
  "positions_opened": 4,
  "positions_closed": 0
}
```

### GET `/metrics`

Prometheus 文本指标（无需认证，供监控栈抓取）：

- `qt_http_requests_total{method,route,status}`
- `qt_http_request_seconds{method,route}`
- `qt_realtime_seq`
- `qt_realtime_clients`
- `qt_realtime_backpressure_total`

### GET `/audit?limit=25&offset=0&action=ORDER&q=`

审计分页查询（只读）：

```json
{
  "items": [
    {
      "seq": 49,
      "id": "AUD-DEB5661E2E6C",
      "ts": "2026-12-06T06:13:29+00:00",
      "actor": "trader",
      "ip": "127.0.0.1",
      "action": "ORDER_FILLED",
      "entity": "ORD-1101",
      "detail": "XAUUSD BUY 0.1 @ 2648.46 · FILLED",
      "request_id": "REQ-EB8F7BF2D",
      "before": null,
      "after": { "order": { "id": "ORD-1101", "status": "FILLED" }, "position_id": "POS-1102" },
      "prev_hash": "…64 hex…",
      "hash": "…64 hex…"
    }
  ],
  "total": 36,
  "limit": 25,
  "offset": 0,
  "filters": { "action": "ORDER", "q": "" }
}
```

`action` 按前缀匹配（如 `ORDER` 匹配 `ORDER_FILLED`）；`q` 搜索 id/actor/ip/action/entity/detail/request_id。

### GET `/audit/{audit_id}`

返回单条审计详情（字段同上）。不存在返回 `404`。

### GET `/audit/verify`

逐条重算 HMAC-SHA256 哈希链：

```json
{
  "ok": true,
  "checked": 49,
  "total": 49,
  "broken_at": null,
  "reason": null,
  "head_seq": 49,
  "head_hash": "…64 hex…",
  "key_source": "store"
}
```

若任一字段被静默修改，`ok=false`，`broken_at` 指向断点事件 ID，`reason` 为 `hash mismatch` / `previous hash mismatch` / `sequence gap`。

### GET `/audit/replay?entity=ORD-1101&action=ORDER&limit=200`

按实体（精确）或动作（前缀）返回**链顺序**的 before → after 时间线：

```json
{
  "entity": "ORD-1101",
  "action": "all",
  "total": 2,
  "items": [ { "seq": 49, "action": "ORDER_FILLED", "before": null, "after": { } } ]
}
```

### GET `/audit/export?action=&q=&limit=5000`

CSV 导出（UTF-8 BOM），列：`seq,id,ts,actor,ip,action,entity,detail,request_id,before,after,prev_hash,hash`，最多 10000 条。

### GET `/ledger/summary`

规范化交易账本汇总：

```json
{
  "mode": "sqlite",
  "orders": { "total": 4, "by_status": { "FILLED": 3, "NEW": 1 } },
  "fills": { "total": 3, "by_kind": { "OPEN": 3 }, "realized": 0, "closed_qty": 0 },
  "positions": { "total": 4, "open": 4, "closed": 0, "by_status": { "OPEN": 4 } },
  "counts": { "orders": 4, "fills": 3, "positions": 4, "order_events": 4 }
}
```

### GET `/ledger/orders?status=&symbol=&limit=50&offset=0`

订单表查询（`trade_orders`），包含 `client_order_id`、状态、价格、SL/TP、审计 ID 等。

### GET `/ledger/fills?symbol=&kind=&limit=50&offset=0`

成交流水（`trade_fills`）：`kind` 为 `OPEN | CLOSE | PARTIAL_CLOSE | OPEN_BACKFILL`。

### GET `/ledger/positions?status=OPEN|CLOSED&symbol=&limit=50&offset=0`

持仓账本（`trade_positions`），包含剩余手数、开平时间与已实现盈亏。

### GET `/ledger/verify`

将规范表与内存快照逐项对账：

```json
{
  "ok": true,
  "orders_checked": 4,
  "positions_checked": 4,
  "diffs": [],
  "counts": { "orders": 4, "fills": 3, "positions": 4, "order_events": 4 }
}
```

差异类型：`order_missing`、`order_mismatch`、`order_extra`、`position_missing`、`position_mismatch`、`position_extra_open`。

### GET `/candles?symbol=XAUUSD&tf=H1&limit=90`

`tf`：`M15 | H1 | H4 | D1`；`limit`：30–240。

```json
{
  "symbol": "XAUUSD",
  "tf": "H1",
  "candles": [{ "t": "12-05 14:00", "o": 2648.1, "h": 2649.2, "l": 2647.3, "c": 2648.4, "v": 820 }],
  "indicators": {
    "ema20": [], "ema50": [],
    "bb_upper": [], "bb_lower": [],
    "atr14": [], "atr14_last": 4.26,
    "adx14": [], "adx14_last": 47.3
  },
  "meta": { "source": "simulator", "digits": 2 }
}
```

### GET `/config`

返回 `mode`、`account`、`limits`、`instruments`、`costs`，以及启动期校验状态：

```json
{
  "validation": {
    "environment": "development",
    "instruments": 4,
    "users": 4,
    "production_checks": []
  }
}
```

`QT_ENV=production` 且缺少 `QT_JWT_SECRET` / `QT_AUDIT_KEY` 时服务拒绝启动。

---

## 3. 交易接口

### POST `/orders/preview`

请求：

```json
{
  "symbol": "XAUUSD",
  "side": "buy",
  "qty": 0.5,
  "type": "market",
  "price": null,
  "sl": 2638.0,
  "tp": 2665.0,
  "deviation": 0.3
}
```

响应（节选）：

```json
{
  "ok": true,
  "entry": 2648.46,
  "risk_amount": 523.0,
  "risk_pct": 0.52,
  "margin": 4414.1,
  "rr": 1.78,
  "checks": [
    { "rule": "stop_loss", "ok": true, "level": "pass", "message": "必须设置止损" },
    { "rule": "risk_pct", "ok": true, "level": "pass", "message": "单笔风险 0.52%（硬上限 1.0%）" },
    { "rule": "news_window", "ok": true, "level": "pass", "message": "距高影响事件 15 分钟内" }
  ]
}
```

校验项包括：`symbol`、`limit_price`、`qty`、`kill_switch`、`stale_tick`、`spread`、`open_positions`、`stop_loss`、`sl_side`、`tp_side`、`news_window`、`market_open`、`environment`、`risk_pct`、`margin`。

### POST `/orders`

需要 `Authorization` 且 `trading_unlocked=true`。请求在预览字段基础上增加：

```json
{
  "client_order_id": "WEB-1733400000-ABCDEF",
  "reason": "console manual order"
}
```

- 市价单：立即 `FILLED` 并生成持仓；
- 限价单：状态 `NEW`；价格穿越后按剩余量 40% 分片成交，状态 `PARTIALLY_FILLED` → `FILLED`；
- 订单字段 `filled_qty` / `avg_fill_price` 表示已成交数量与均价；
- 相同 `client_order_id`：返回原订单，`duplicate: true`；
- 风控拒绝：`422`。

### POST `/orders/{order_id}/modify`

需要登录 + 交易解锁。`NEW` 或 `PARTIALLY_FILLED` 可改单；总手数不得小于 `filled_qty`。SL/TP 会同步到该订单对应持仓。

```json
{
  "price": 2637.0,
  "sl": 2628.0,
  "tp": 2658.0,
  "qty": 0.25,
  "reason": "console modify order"
}
```

### POST `/orders/{order_id}/cancel`

需要登录 + 交易解锁。`NEW` 或 `PARTIALLY_FILLED` 可撤单，仅撤销剩余数量，已成交持仓保留；其他状态返回 `409`。

### POST `/positions/{position_id}/close`

需要登录 + 交易解锁。Body 可选：

```json
{ "reason": "manual close", "qty": 0.2 }
```

`qty` 为空或等于持仓手数时全平；小于持仓手数时部分平仓，剩余仓位继续持有。

### POST `/positions/flatten-all`

需要登录 + 交易解锁。**不会直接执行**，而是创建一键全平复核申请（202）。

```json
{ "confirm": "FLATTEN", "reason": "flatten all" }
```

响应：

```json
{
  "approval": { "id": "APR-…", "action": "FLATTEN_ALL", "status": "PENDING" },
  "message": "已创建一键全平复核申请，等待第二人批准"
}
```

执行需调用 `POST /approvals/{id}/approve`，由第二人输入 `APPROVE` + TOTP。

---

## 4. 策略与风控

### POST `/strategies/{strategy_id}/action`

需要登录 + 交易解锁。

```json
{ "action": "start" }
```

`action`：`start | pause | stop | flatten`。  
`flatten` 会以市价平掉该策略名下全部持仓。

### POST `/risk/kill-switch`

需要登录 + 交易解锁 + `risk` 角色。**不会直接执行**，而是创建双人复核申请（202）。

```json
{ "confirm": "KILL", "reason": "manual risk review" }
```

响应：

```json
{
  "approval": { "id": "APR-…", "status": "PENDING", "requested_by": "risk" },
  "message": "已创建复核申请，等待第二人批准"
}
```

### GET `/approvals`

需要登录。查询复核记录：

```json
{ "items": [ { "id": "APR-…", "action": "KILL_SWITCH", "status": "PENDING", "requested_by": "risk" } ] }
```

### POST `/approvals/{id}/approve`

需要 `approver` 角色，或已解锁的 `risk` 角色；申请人不能复核自己的请求。

```json
{ "confirm": "APPROVE", "code": "123456", "reason": "second-person review" }
```

- `code` 为复核人当前 TOTP；
- 成功后执行对应操作（KILL_SWITCH / FLATTEN_ALL），返回 `status: EXECUTED` 与执行结果；
- 过期/重复/自查返回 `409`。

### POST `/approvals/{id}/reject`

```json
{ "reason": "insufficient reason" }
```

驳回后状态为 `REJECTED`，不会执行 Kill Switch。

### POST `/alerts/{alert_id}/ack`

需要登录（viewer 也可）。确认告警。

### POST `/demo/reset`

需要登录 + 交易解锁 + `risk` 角色。重置演示数据（订单、持仓、告警、审计、Kill Switch）。

---

## 5. 静态与文档入口

| 路径 | 说明 |
|---|---|
| `/` | 控制台 |
| `/docs` | Swagger UI |
| `/design` | 设计方案 HTML |
| `/tasks` | 任务清单 HTML |

---

## 6. 错误示例

```json
{
  "detail": {
    "message": "单笔风险 1.20%（硬上限 1.0%）",
    "preview": {
      "ok": false,
      "checks": [
        { "rule": "risk_pct", "ok": false, "level": "fail", "message": "单笔风险 1.20%（硬上限 1.0%）" }
      ]
    }
  }
}
```
