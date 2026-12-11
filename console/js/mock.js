/* Offline demo engine. Mirrors the shape of the FastAPI snapshot so the UI can
   run from file:// or when the BFF is unavailable. Simulation only. */
(function () {
  "use strict";

  const INST = {
    XAUUSD: { name: "Gold Spot", desc: "现货黄金 / 美元", base: 2648.35, vol: 0.0011, spread: 0.22, typ: 0.22, digits: 2, pip: 0.01, contract: 100, pipValue: 1, session: "London / New York", maxLot: 20 },
    EURUSD: { name: "Euro / US Dollar", desc: "欧元 / 美元", base: 1.0842, vol: 0.00006, spread: 0.00012, typ: 0.00012, digits: 5, pip: 0.0001, contract: 100000, pipValue: 10, session: "London / New York", maxLot: 50 },
    GBPUSD: { name: "British Pound / US Dollar", desc: "英镑 / 美元", base: 1.2695, vol: 0.00007, spread: 0.00018, typ: 0.00018, digits: 5, pip: 0.0001, contract: 100000, pipValue: 10, session: "London / New York", maxLot: 50 },
    AUDUSD: { name: "Australian Dollar / US Dollar", desc: "澳元 / 美元", base: 0.6584, vol: 0.00008, spread: 0.00014, typ: 0.00014, digits: 5, pip: 0.0001, contract: 100000, pipValue: 10, session: "Sydney / Tokyo", maxLot: 50 }
  };
  const SYMBOLS = Object.keys(INST);
  const LIMITS = {
    perTrade: 0.5, hardTrade: 1.0, daily: 2.0, weekly: 5.0, monthly: 8.0,
    drawdown: 15.0, maxPositions: 6, maxLeverage: 5.0, bucket: 1.5, stale: 5
  };

  function round(v, d) { const p = Math.pow(10, d); return Math.round(v * p) / p; }
  function nowIso() { return new Date().toISOString().slice(0, 19) + "Z"; }
  function deep(v) { return JSON.parse(JSON.stringify(v)); }
  function todayAt(h, m) {
    const d = new Date();
    d.setUTCHours(h, m, 0, 0);
    return d;
  }

  function quote(symbol) {
    const inst = INST[symbol];
    const idx = SYMBOLS.indexOf(symbol);
    const t = Date.now() / 1000;
    const phase = t / 53 + idx * 1.7;
    const drift = (Math.sin(phase) * 0.55 + Math.sin(phase * 2.3 + 1.1) * 0.20) * inst.vol * inst.base;
    const slow = Math.sin(t / 900 + idx) * 0.25 * inst.vol * inst.base;
    const noise = Math.sin(t * 5 + idx * 991) * 0.18 * inst.vol * inst.base;
    const mid = inst.base + drift + slow + noise;
    const spread = inst.spread * (1 + 0.30 * Math.max(0, Math.sin(t / 31 + idx)));
    return {
      symbol, name: inst.name, bid: round(mid - spread / 2, inst.digits), ask: round(mid + spread / 2, inst.digits),
      mid: round(mid, inst.digits), spread: round(spread, inst.digits),
      change_pct: round((mid / inst.base - 1) * 100, 2),
      day_high: round(Math.max(mid, inst.base) + inst.vol * inst.base * 0.8, inst.digits),
      day_low: round(Math.min(mid, inst.base) - inst.vol * inst.base * 0.8, inst.digits),
      session: inst.session, pip_size: inst.pip, digits: inst.digits,
      contract_size: inst.contract, pip_value: inst.pipValue, ts: nowIso()
    };
  }

  const state = {
    balance: 100000, dayStart: 99500, weekStart: 100100, monthStart: 98700,
    peak: 101800, kill: false, seq: 1200, auditSeq: 1,
    positions: [], orders: [], strategies: [], alerts: [], audit: [], riskEvents: [],
    connectivityEvents: [], quotes: {}
  };

  function reset() {
    state.balance = 100000; state.dayStart = 99500; state.weekStart = 100100; state.monthStart = 98700;
    state.peak = 101800; state.kill = false; state.seq = 1200; state.auditSeq = 1;
    state.positions = [
      { id: "POS-1001", order_id: "ORD-1001", symbol: "XAUUSD", side: "buy", qty: 0.5, entry: 2641.20, sl: 2632.00, tp: 2665.00, strategy: "S1", opened_at: nowIso() },
      { id: "POS-1002", order_id: "ORD-1002", symbol: "EURUSD", side: "sell", qty: 1.0, entry: 1.08650, sl: 1.09050, tp: 1.07850, strategy: "S2", opened_at: nowIso() },
      { id: "POS-1003", symbol: "GBPUSD", side: "buy", qty: 0.3, entry: 1.27100, sl: 1.26700, tp: 1.27900, strategy: "S3", opened_at: nowIso() }
    ];
    state.orders = [
      { id: "ORD-1001", client_order_id: "SEED-1001", symbol: "XAUUSD", side: "buy", qty: 0.5, type: "market", price: 2641.20, sl: 2632.00, tp: 2665.00, status: "FILLED", source: "STRATEGY", strategy: "S1", reason: "donchian breakout", created_at: nowIso(), filled_at: nowIso() },
      { id: "ORD-1002", client_order_id: "SEED-1002", symbol: "EURUSD", side: "sell", qty: 1.0, type: "market", price: 1.08650, sl: 1.09050, tp: 1.07850, status: "FILLED", source: "STRATEGY", strategy: "S2", reason: "london orb", created_at: nowIso(), filled_at: nowIso() },
      { id: "ORD-1003", client_order_id: "SEED-1003", symbol: "XAUUSD", side: "buy", qty: 0.2, type: "limit", price: 2635.00, sl: 2626.00, tp: 2658.00, status: "NEW", source: "MANUAL", strategy: "MANUAL", reason: "waiting for pullback", created_at: nowIso(), filled_at: null }
    ];
    state.strategies = [
      { id: "S1", name: "趋势突破", status: "running", pnl: 820, positions: 1, last_signal: "15:38 XAUUSD LONG", params_version: "v1.0.3", win_rate: 42.4, trades: 118, correlation: 0.36, note: "Donchian 55 + ADX 20 + 1.5 ATR" },
      { id: "S2", name: "伦敦 ORB", status: "waiting", pnl: 0, positions: 1, last_signal: "14:05 EURUSD SHORT", params_version: "v1.0.1", win_rate: 47.1, trades: 64, correlation: 0.21, note: "30 分钟开盘区间 + 0.2 ATR 缓冲" },
      { id: "S3", name: "均值回归", status: "paused", pnl: -120, positions: 1, last_signal: "11:20 GBPUSD LONG", params_version: "v0.9.8", win_rate: 58.3, trades: 92, correlation: 0.08, note: "亚盘区间 / 布林 + RSI，低波动 regime" }
    ];
    state.alerts = [
      { id: "AL-1001", level: "P1", title: "NFP 事件窗口", detail: "15:30 UTC 公布，前后 15 分钟禁止开新仓", ts: nowIso(), acknowledged: false },
      { id: "AL-1002", level: "P2", title: "EURUSD 点差扩大", detail: "当前点差约为 20 日均值的 1.4 倍", ts: nowIso(), acknowledged: false },
      { id: "AL-1003", level: "P3", title: "S3 策略进入观察", detail: "连续 3 笔亏损，已自动降权 50%", ts: nowIso(), acknowledged: false }
    ];
    state.audit = []; state.riskEvents = [];
    state.connectivityEvents = [
      { ts: nowIso(), level: "ok", message: "MT5 gateway heartbeat OK (12 ms)" },
      { ts: nowIso(), level: "ok", message: "WebSocket snapshot delivered (8 ms)" },
      { ts: nowIso(), level: "warn", message: "Tick age spiked to 1.2 s for 3 seconds" }
    ];
    audit("SESSION_START", "system", "离线演示会话启动，SIM 模式");
    audit("SNAPSHOT", "system", "初始快照已生成（offline mock）");
    audit("STRATEGY_PAUSE", "S3", "均值回归进入观察，自动降权 50%");
    state.orders.forEach(o => audit("ORDER_IMPORTED", o.id, "启动导入 " + o.symbol + " " + String(o.side).toUpperCase() + " " + o.qty + " · " + o.status));
    state.quotes = {};
    SYMBOLS.forEach(s => { state.quotes[s] = quote(s); });
  }

  function audit(action, entity, detail, actor) {
    const id = "AUD-" + String(state.auditSeq++).padStart(5, "0");
    state.audit.unshift({ id, ts: nowIso(), actor: actor || "demo.trader", action, entity, detail, request_id: "REQ-" + Math.random().toString(16).slice(2, 10).toUpperCase() });
    state.audit = state.audit.slice(0, 250);
    return id;
  }

  function posView(p) {
    const inst = INST[p.symbol]; const q = state.quotes[p.symbol] || quote(p.symbol);
    const current = p.side === "buy" ? q.bid : q.ask;
    const sign = p.side === "buy" ? 1 : -1;
    const pnl = (current - p.entry) * inst.contract * p.qty * sign;
    const notional = p.entry * inst.contract * p.qty;
    const margin = notional / 30;
    const riskAmount = Math.abs(p.entry - p.sl) * inst.contract * p.qty;
    return {
      id: p.id, symbol: p.symbol, side: p.side, qty: p.qty,
      entry: round(p.entry, inst.digits), current: round(current, inst.digits),
      sl: round(p.sl, inst.digits), tp: round(p.tp, inst.digits),
      pnl: round(pnl, 2), pnl_pct: round(notional ? pnl / notional * 100 : 0, 2),
      pips: round((current - p.entry) / inst.pip * sign, 1), margin: round(margin, 2),
      risk_amount: round(riskAmount, 2), strategy: p.strategy, opened_at: p.opened_at
    };
  }

  function accountView(views) {
    const floating = views.reduce((s, p) => s + p.pnl, 0);
    const equity = state.balance + floating;
    const margin = views.reduce((s, p) => s + p.margin, 0);
    const free = equity - margin;
    const level = margin ? equity / margin * 100 : 0;
    state.peak = Math.max(state.peak, equity);
    const dayPnl = equity - state.dayStart;
    const dd = Math.max(0, (state.peak - equity) / state.peak * 100);
    const notional = views.reduce((s, p) => s + p.entry * INST[p.symbol].contract * p.qty, 0);
    return {
      id: "1029384", broker: "IC Markets", currency: "USD", mode: "SIM",
      balance: round(state.balance, 2), equity: round(equity, 2), floating_pnl: round(floating, 2),
      margin_used: round(margin, 2), free_margin: round(free, 2), margin_level: round(level, 1),
      leverage: 30, effective_leverage: round(notional / equity, 2), day_pnl: round(dayPnl, 2),
      day_pnl_pct: round(dayPnl / state.dayStart * 100, 2), drawdown_pct: round(dd, 2), peak_equity: round(state.peak, 2)
    };
  }

  function riskView(acc, views) {
    const eq = acc.equity || 1;
    const riskBucket = views.reduce((s, p) => s + p.risk_amount, 0) / eq * 100;
    const marginPct = acc.margin_used / eq * 100;
    const dailyUsed = Math.max(0, -acc.day_pnl) / (eq * LIMITS.daily / 100) * 100;
    const weeklyUsed = Math.max(0, state.weekStart - eq) / (eq * LIMITS.weekly / 100) * 100;
    const monthlyUsed = Math.max(0, state.monthStart - eq) / (eq * LIMITS.monthly / 100) * 100;
    const ddUsed = acc.drawdown_pct / LIMITS.drawdown * 100;
    const used = Math.min(100, riskBucket / LIMITS.bucket * 60 + marginPct * 0.6 + ddUsed * 0.2);
    const buckets = [
      { name: "USD 空头", instruments: ["XAUUSD", "EURUSD", "GBPUSD"], limit_pct: 1.5 },
      { name: "商品货币", instruments: ["AUDUSD"], limit_pct: 1.0 }
    ].map(b => ({
      ...b,
      used_pct: round(views.filter(p => b.instruments.includes(p.symbol)).reduce((s, p) => s + p.risk_amount, 0) / eq * 100, 2),
      positions: views.filter(p => b.instruments.includes(p.symbol)).map(p => p.symbol)
    }));
    return {
      limits: {
        per_trade_risk_pct: LIMITS.perTrade, hard_trade_risk_pct: LIMITS.hardTrade,
        max_daily_loss_pct: LIMITS.daily, max_weekly_loss_pct: LIMITS.weekly,
        max_monthly_loss_pct: LIMITS.monthly, max_drawdown_pct: LIMITS.drawdown,
        max_open_positions: LIMITS.maxPositions, max_leverage: LIMITS.maxLeverage,
        correlation_bucket_pct: LIMITS.bucket, news_window_minutes: 15, stale_tick_seconds: 5
      },
      usage: {
        daily_loss_used_pct: round(dailyUsed, 1), weekly_loss_used_pct: round(weeklyUsed, 1),
        monthly_loss_used_pct: round(monthlyUsed, 1), drawdown_used_pct: round(ddUsed, 1),
        margin_used_pct: round(marginPct, 1), risk_bucket_pct: round(riskBucket, 2),
        open_positions: views.length, risk_used_pct: round(used, 0), per_trade_risk_pct: LIMITS.perTrade
      },
      buckets, kill_switch: state.kill,
      news: { nfp_utc: "15:30", description: "NFP / 高影响事件窗口" }
    };
  }

  function connectivity() {
    const t = Date.now() / 1000;
    return {
      gateway: state.kill ? "degraded" : "online",
      heartbeat_ms: 10 + Math.round(Math.abs(Math.sin(t / 17)) * 7),
      tick_age_s: round(0.2 + Math.abs(Math.sin(t / 7)) * 0.35, 1),
      ws_latency_ms: 6 + Math.round(Math.abs(Math.sin(t / 11)) * 6),
      order_latency_p50: 38 + Math.round(Math.abs(Math.sin(t / 23)) * 9),
      order_latency_p99: 108 + Math.round(Math.abs(Math.sin(t / 31)) * 22),
      reject_rate_pct: round(0.1 + Math.abs(Math.sin(t / 47)) * 0.2, 2),
      slippage_pips: round(0.12 + Math.abs(Math.sin(t / 13)) * 0.10, 2),
      reconnect_count: 0, last_sync: nowIso(), events: deep(state.connectivityEvents)
    };
  }

  function equityCurve(equity) {
    const out = []; const now = Date.now();
    for (let i = 0; i < 48; i++) {
      const ratio = i / 47;
      const wave = Math.sin(i / 3.2) * 90 + Math.cos(i / 7.5) * 55;
      const d = new Date(now - (47 - i) * 600000);
      out.push({ t: String(d.getUTCHours()).padStart(2, "0") + ":" + String(d.getUTCMinutes()).padStart(2, "0"), v: round(state.dayStart + (equity - state.dayStart) * ratio + wave, 2) });
    }
    return out;
  }

  function system() {
    return {
      app: "QT Console", version: "0.43.0", env: "SIM",
      storage: { mode: "memory", persisted: false, path: "—", size_bytes: 0, updated_at: null },
      modules: [
        { name: "FastAPI", role: "BFF / REST", version: "0.124", status: "online" },
        { name: "Pydantic", role: "请求校验", version: "2.x", status: "online" },
        { name: "Uvicorn", role: "ASGI Server", version: "0.38", status: "online" },
        { name: "PyYAML", role: "配置加载", version: "6.0", status: "online" },
        { name: "Auth / RBAC", role: "登录 / 角色 / 交易解锁", version: "0.2", status: "online" },
        { name: "Mock Market", role: "行情模拟器", version: "1.0", status: "online" },
        { name: "Risk Engine", role: "预交易风控", version: "1.0", status: "online" },
        { name: "Mock OMS", role: "订单 / 持仓 / 审计", version: "1.0", status: "online" },
        { name: "Realtime Hub", role: "WS / SSE 增量推送", version: "0.8", status: "online" },
        { name: "Console UI", role: "可视化交易控制台", version: "0.43.0", status: "online" }
      ],
      features: [
        { name: "登录与角色", status: "ready", detail: "trader / risk / viewer + 交易解锁" },
        { name: "手动下单", status: "ready", detail: "预览 → 确认 → 幂等提交 → 持仓" },
        { name: "策略启停", status: "ready", detail: "运行 / 暂停 / 停止 / 平仓" },
        { name: "一键全平", status: "ready", detail: "二次确认 + 审计" },
        { name: "Kill Switch", status: "ready", detail: "停止策略 + 清仓 + P0 告警" },
        { name: "改单 / 部分平仓", status: "ready", detail: "限价单改价改量 + 持仓部分平仓" },
        { name: "实时通道", status: "ready", detail: "离线模式下无后端，仅展示能力" },
        { name: "审计追踪", status: "ready", detail: "订单 / 策略 / 风控 / 设置" },
        { name: "审计持久化", status: "ready", detail: "SQLite 状态快照，重启保留" },
        { name: "审计回放", status: "ready", detail: "分页 / 搜索 / 详情 / CSV" },
        { name: "系统业务流", status: "ready", detail: "4 阶段 12 节点 / 实时状态 / 点击跳转" },
        { name: "离线演示", status: "ready", detail: "file:// 打开自动降级" },
        { name: "WebSocket 推送", status: "ready", detail: "双向 ping/resync + 增量广播" },
        { name: "实盘接入", status: "locked", detail: "需完成 G4/G5 关卡" }
      ],
      endpoints: [
        { method: "GET", path: "/api/v1/snapshot", desc: "全量快照" },
        { method: "GET", path: "/api/v1/candles", desc: "K 线与指标" },
        { method: "POST", path: "/api/v1/orders/preview", desc: "下单预览 / 风控检查" },
        { method: "POST", path: "/api/v1/orders", desc: "幂等提交订单" },
        { method: "POST", path: "/api/v1/orders/{id}/modify", desc: "修改限价单" },
        { method: "POST", path: "/api/v1/positions/{id}/close", desc: "平仓 / 部分平仓" },
        { method: "GET", path: "/api/v1/stream", desc: "SSE 实时快照 / 增量 + 补帧" },
        { method: "WS", path: "/ws", desc: "WebSocket 实时双向通道" },
        { method: "POST", path: "/api/v1/positions/flatten-all", desc: "一键全平" },
        { method: "POST", path: "/api/v1/risk/kill-switch", desc: "Kill Switch" }
      ]
    };
  }

  function accountSyncView(acc) {
    return {
      ok: true, source: "offline-mock", checked_at: nowIso(), interval_s: 5, tolerance_pct: 1,
      drift_pct: 0,
      fields: {
        balance: { local: acc.balance, broker: acc.balance, drift_pct: 0 },
        equity: { local: acc.equity, broker: acc.equity, drift_pct: 0 },
        margin_used: { local: acc.margin_used, broker: acc.margin_used, drift_pct: 0 },
        free_margin: { local: acc.free_margin, broker: acc.free_margin, drift_pct: 0 }
      },
      broker: { equity: acc.equity, margin_used: acc.margin_used, free_margin: acc.free_margin, open_positions: state.positions.length, ts: nowIso() }
    };
  }

  function snapshot() {
    SYMBOLS.forEach(s => { state.quotes[s] = quote(s); });
    const views = state.positions.map(posView);
    const acc = accountView(views);
    const strategies = state.strategies.map(s => ({ ...s, positions: state.positions.filter(p => p.strategy === s.id).length }));
    return {
      meta: { server_time: nowIso(), mode: "SIM", version: "0.43.0", uptime_s: 3600, revision: 0, source: "offline-mock", disclaimer: "离线演示数据，不构成投资建议" },
      account: acc, account_sync: accountSyncView(acc), quotes: deep(state.quotes), positions: views,
      orders: deep(state.orders.slice(0, 30)), strategies,
      risk: riskView(acc, views), connectivity: connectivity(),
      alerts: deep(state.alerts), audit: deep(state.audit.slice(0, 60)),
      alert_dispatch: alertDispatch(),
      runbook_coverage: runbookCoverage(),
      risk_events: deep(state.riskEvents.slice(0, 30)),
      risk_decisions: { total: (state.riskDecisions || []).length, passed: 0, rejected: 0, recent: [] },
      risk_drills: riskDrills(),
      risk_breakers: state.riskBreakers || { active: false, reasons: [], checks: {}, metrics: {} },
      freeze: state.lastFreeze || null,
      system: system(), equity_curve: equityCurve(acc.equity)
    };
  }

  function accountSync() {
    const acc = accountView(state.positions.map(posView));
    return accountSyncView(acc);
  }

  function accountSyncNow() {
    const result = accountSync();
    audit("ACCOUNT_SYNC_MANUAL", "account", "手动同步账户，最大偏差 " + result.drift_pct.toFixed(2) + "%");
    return result;
  }

  function preview(p) {
    const symbol = String(p.symbol || "").toUpperCase(); const inst = INST[symbol];
    const checks = []; const add = (rule, ok, message, level) => checks.push({ rule, ok, level: ok ? "pass" : (level || "fail"), message });
    if (!inst) { add("symbol", false, "未知品种"); return { ok: false, symbol, checks, message: "未知品种" }; }
    const q = quote(symbol); const side = p.side; const qty = Number(p.qty); const type = p.type || "market";
    const price = p.price === "" || p.price == null ? null : Number(p.price);
    const sl = p.sl === "" || p.sl == null ? null : Number(p.sl);
    const tp = p.tp === "" || p.tp == null ? null : Number(p.tp);
    const entry = type === "limit" && price ? price : (side === "buy" ? q.ask : q.bid);
    add("symbol", true, symbol + " 可交易");
    if (type === "limit") add("limit_price", !!(price && price > 0), "限价单必须填写价格");
    add("qty", qty >= 0.01 && qty <= inst.maxLot, "手数需在 0.01–" + inst.maxLot + " 之间");
    add("kill_switch", !state.kill, "Kill Switch 未触发");
    add("stale_tick", true, "行情年龄 0.3s");
    add("spread", q.spread <= inst.typ * 2.5, "点差正常", "warn");
    add("open_positions", state.positions.length < LIMITS.maxPositions, "持仓数 " + state.positions.length + " / " + LIMITS.maxPositions);
    const slOk = !!sl;
    add("stop_loss", slOk, "必须设置止损");
    let slSide = false;
    if (slOk) { slSide = side === "buy" ? sl < entry : sl > entry; add("sl_side", slSide, "止损方向错误"); }
    let tpSide = true;
    if (tp) { tpSide = side === "buy" ? tp > entry : tp < entry; add("tp_side", tpSide, "止盈方向错误"); }
    const event = todayAt(15, 30);
    const inNews = Math.abs(Date.now() - event.getTime()) <= 15 * 60000;
    add("news_window", !inNews, "距高影响事件 15 分钟内", "warn");
    add("market_open", true, "市场开放（模拟）");
    add("environment", true, "当前为 SIM 模拟环境", "warn");
    const slDist = slOk ? Math.abs(entry - sl) : 0;
    const pips = slDist / inst.pip;
    const risk = pips * inst.pipValue * qty;
    const views = state.positions.map(posView); const eq = accountView(views).equity;
    const riskPct = eq ? risk / eq * 100 : 0;
    const margin = entry * inst.contract * qty / 30;
    const free = eq - views.reduce((s, x) => s + x.margin, 0);
    const rr = tp && slDist ? Math.abs(tp - entry) / slDist : 0;
    add("risk_pct", riskPct <= LIMITS.hardTrade, "单笔风险 " + riskPct.toFixed(2) + "%");
    if (riskPct > LIMITS.perTrade) checks.push({ rule: "risk_budget", ok: false, level: "warn", message: "超过单笔风险预算 " + LIMITS.perTrade + "%" });
    add("margin", margin <= free, "保证金 $" + Math.round(margin).toLocaleString() + " / 可用 $" + Math.round(free).toLocaleString());
    const ok = checks.every(c => c.ok || c.level === "warn");
    const fail = checks.find(c => !c.ok && c.level === "fail");
    return {
      ok, symbol, side, qty, type, entry: round(entry, inst.digits),
      sl: slOk ? round(sl, inst.digits) : null, tp: tp ? round(tp, inst.digits) : null,
      risk_amount: round(risk, 2), risk_pct: round(riskPct, 2), margin: round(margin, 2),
      free_margin: round(free, 2), rr: round(rr, 2), pip_distance: round(pips, 1),
      notional: round(entry * inst.contract * qty, 2), checks, quote: q,
      message: ok ? "风控预检通过" : (fail ? fail.message : "存在警告")
    };
  }

  function place(p) {
    const clientId = p.client_order_id || "WEB-" + Math.random().toString(16).slice(2, 12).toUpperCase();
    const dup = state.orders.find(o => o.client_order_id === clientId);
    if (dup) return { order: deep(dup), position: null, preview: null, duplicate: true, audit_id: null };
    const pv = preview(p);
    if (!pv.ok) { const e = new Error(pv.message); e.detail = { message: pv.message, preview: pv }; throw e; }
    const id = "ORD-" + (++state.seq);
    const filled = (p.type || "market") === "market";
    const order = {
      id, client_order_id: clientId, symbol: pv.symbol, side: p.side, qty: Number(p.qty),
      type: p.type || "market", price: pv.entry, sl: pv.sl, tp: pv.tp,
      status: filled ? "FILLED" : "NEW", source: "MANUAL", strategy: "MANUAL",
      reason: p.reason || "manual order", created_at: nowIso(), filled_at: filled ? nowIso() : null
    };
    state.orders.unshift(order);
    let position = null;
    if (filled) {
      position = { id: "POS-" + (++state.seq), symbol: pv.symbol, side: p.side, qty: Number(p.qty), entry: pv.entry, sl: pv.sl, tp: pv.tp || pv.entry, strategy: "MANUAL", opened_at: nowIso() };
      state.positions.push(position);
    }
    const auditId = audit(filled ? "ORDER_FILLED" : "ORDER_PLACED", id, pv.symbol + " " + p.side.toUpperCase() + " " + p.qty + " @ " + pv.entry + " · " + order.status);
    return { order, position: position ? posView(position) : null, preview: pv, duplicate: false, audit_id: auditId };
  }

  function cancelOrder(id) {
    const o = state.orders.find(x => x.id === id);
    if (!o) throw new Error("order not found");
    if (o.status !== "NEW") throw new Error("只有 NEW 状态可撤单");
    o.status = "CANCELED";
    return { order: deep(o), audit_id: audit("ORDER_CANCELED", id, o.symbol + " 撤单") };
  }

  function modifyOrder(id, payload) {
    const o = state.orders.find(x => x.id === id);
    if (!o) throw new Error("order not found");
    if (o.status !== "NEW") throw new Error("只有 NEW 状态可改单");
    const inst = INST[o.symbol];
    const price = payload.price != null ? Number(payload.price) : Number(o.price);
    const sl = payload.sl != null ? Number(payload.sl) : o.sl;
    const tp = payload.tp != null ? Number(payload.tp) : o.tp;
    const qty = payload.qty != null ? Number(payload.qty) : Number(o.qty);
    if (qty <= 0 || qty > inst.maxLot) throw new Error("手数超出允许范围");
    if (sl != null && ((o.side === "buy" && sl >= price) || (o.side === "sell" && sl <= price))) throw new Error("止损方向错误");
    if (tp != null && ((o.side === "buy" && tp <= price) || (o.side === "sell" && tp >= price))) throw new Error("止盈方向错误");
    o.price = round(price, inst.digits); o.sl = sl == null ? null : round(sl, inst.digits);
    o.tp = tp == null ? null : round(tp, inst.digits); o.qty = qty;
    return { order: deep(o), audit_id: audit("ORDER_MODIFIED", id, o.symbol + " 改单：" + o.price + " / " + qty) };
  }

  function closePosition(id, qty) {
    const idx = state.positions.findIndex(p => p.id === id);
    if (idx < 0) throw new Error("position not found");
    const p = state.positions[idx];
    const v = posView(p);
    if (qty != null) {
      qty = Number(qty);
      if (qty < 0.01) throw new Error("平仓手数必须大于等于 0.01");
      if (qty > p.qty + 1e-9) throw new Error("平仓手数不能超过持仓手数");
      if (qty < p.qty - 1e-9) {
        const ratio = qty / p.qty;
        const realized = v.pnl * ratio;
        state.balance += realized;
        p.qty = round(p.qty - qty, 4);
        const closed = { ...v, qty, pnl: round(realized, 2) };
        return { closed, realized: round(realized, 2), remaining_qty: p.qty, partial: true, audit_id: audit("POSITION_PARTIAL_CLOSE", id, v.symbol + " 部分平仓 " + qty + "，剩余 " + p.qty) };
      }
    }
    state.balance += v.pnl;
    state.positions.splice(idx, 1);
    return { closed: v, realized: v.pnl, remaining_qty: 0, partial: false, audit_id: audit("POSITION_CLOSED", id, v.symbol + " 平仓，实现盈亏 $" + v.pnl.toFixed(2)) };
  }

  function flattenAll() {
    const views = state.positions.map(posView);
    const realized = views.reduce((s, v) => s + v.pnl, 0);
    state.balance += realized; state.positions = [];
    return { closed: views, count: views.length, realized: round(realized, 2), audit_id: audit("FLATTEN_ALL", "portfolio", "一键全平 " + views.length + " 笔") };
  }

  function strategyAction(id, action) {
    const s = state.strategies.find(x => x.id === id);
    if (!s) throw new Error("strategy not found");
    let closed = 0, realized = 0;
    if (action === "flatten") {
      state.positions.filter(p => p.strategy === id).forEach(p => {
        const v = posView(p); realized += v.pnl; state.balance += v.pnl; closed++;
      });
      state.positions = state.positions.filter(p => p.strategy !== id);
    } else {
      s.status = action === "start" ? "running" : action === "pause" ? "paused" : "stopped";
    }
    return { strategy: deep(s), closed, realized: round(realized, 2), audit_id: audit("STRATEGY_" + action.toUpperCase(), id, s.name + " → " + s.status + "，平仓 " + closed + " 笔") };
  }

  function killSwitch(confirm, reason) {
    if (String(confirm).trim().toUpperCase() !== "KILL") throw new Error("确认文本必须为 KILL");
    state.kill = true;
    state.strategies.forEach(s => { s.status = "stopped"; });
    const r = flattenAll();
    state.alerts.unshift({ id: "AL-" + (++state.seq), level: "P0", title: "Kill Switch 已触发", detail: reason || "人工触发：停止策略并清空所有持仓", ts: nowIso(), acknowledged: false });
    state.riskEvents.unshift({ id: "RE-" + (++state.seq), ts: nowIso(), rule: "kill_switch", decision: "block", detail: reason || "manual kill switch" });
    return { kill_switch: true, closed: r.count, realized: r.realized, audit_id: audit("KILL_SWITCH", "portfolio", reason || "manual kill switch"), ts: nowIso() };
  }

  function ackAlert(id) {
    const a = state.alerts.find(x => x.id === id);
    if (!a) throw new Error("alert not found");
    a.acknowledged = true;
    return { alert: deep(a), audit_id: audit("ALERT_ACK", id, a.title) };
  }

  function orderReplay(id) {
    const order = state.orders.find(o => o.id === id);
    if (!order) throw new Error("order not found");
    const positions = state.positions.filter(p => p.order_id === id).map(deep);
    const positionIds = positions.map(p => p.id);
    const audits = state.audit
      .filter(a => a.entity === id || positionIds.indexOf(a.entity) >= 0)
      .slice().reverse()
      .map((a, i) => Object.assign(deep(a), { seq: i + 1, before: null, after: null, prev_hash: null, hash: "OFFLINE-" + (i + 1) }));
    const timeline = audits.map(a => ({
      kind: "audit", ts: a.ts, action: a.action, detail: a.detail, actor: a.actor,
      audit_id: a.id, seq: a.seq, before: a.before, after: a.after
    }));
    const filled = Number(order.filled_qty || 0) > 0 || order.status === "FILLED" || order.status === "PARTIALLY_FILLED";
    const checks = [
      { id: "order", label: "订单主记录", ok: true, detail: order.id },
      { id: "events", label: "状态迁移事件", ok: true, detail: "离线模拟" },
      { id: "audits", label: "决策审计记录", ok: audits.length > 0, detail: audits.length + " 条" },
      { id: "link", label: "事件与审计关联", ok: true, detail: "离线模拟" }
    ];
    if (filled) checks.push({ id: "positions", label: "持仓映射", ok: positions.length > 0, detail: positions.length + " 个持仓" });
    const missing = checks.filter(c => !c.ok).map(c => c.label);
    return {
      order: deep(order), events: [{ id: 1, from: null, to: order.status, ts: order.created_at, detail: "offline", audit_id: audits[0] ? audits[0].id : null }],
      fills: [], positions: positions, audits: audits, timeline: timeline, checks: checks,
      complete: missing.length === 0, missing: missing,
      chain: { ok: true, checked: audits.length, total: audits.length, head_seq: audits.length, key_source: "offline" },
      counts: { events: 1, audits: audits.length, fills: 0, positions: positions.length, timeline: timeline.length },
      generated_at: nowIso()
    };
  }

  function omsAuditSummary() {
    const auditEntities = state.audit.reduce((m, a) => { m[a.entity] = (m[a.entity] || 0) + 1; return m; }, {});
    const items = state.orders.map(o => {
      const positions = state.positions.filter(p => p.order_id === o.id).length;
      const audits = auditEntities[o.id] || 0;
      const filled = Number(o.filled_qty || 0) > 0 || o.status === "FILLED" || o.status === "PARTIALLY_FILLED";
      const missing = [];
      if (!audits) missing.push("决策审计");
      if (filled && !positions) missing.push("持仓映射");
      return {
        id: o.id, client_order_id: o.client_order_id, symbol: o.symbol, side: o.side, status: o.status,
        source: o.source, created_at: o.created_at, events: 1, audits: audits, fills: 0, positions: positions,
        complete: missing.length === 0, missing: missing
      };
    });
    const replayable = items.filter(i => i.complete).length;
    return {
      total: items.length, replayable: replayable, incomplete: items.length - replayable,
      coverage_pct: items.length ? round(replayable / items.length * 100, 2) : 0,
      chain: { ok: true, checked: state.audit.length, total: state.audit.length, head_seq: state.audit.length, key_source: "offline" },
      items: items, generated_at: nowIso()
    };
  }

  function logs(params) {
    const limit = Math.max(1, Math.min(Number(params.limit) || 50, 500));
    const offset = Math.max(0, Number(params.offset) || 0);
    const level = params.level || "all";
    const event = params.event || "all";
    const q = String(params.q || "").toLowerCase();
    const rows = state.audit.map(a => ({
      id: "LOG-" + a.id, ts: a.ts, level: "info", event: "audit", message: a.detail,
      service: "qt-bff", env: "SIM", app: "QT Console", version: "0.43.0",
      actor: a.actor, request_id: a.request_id, action: a.action, entity: a.entity,
      path: "/api/v1/audit", ip: null
    })).filter(item =>
      (level === "all" || item.level === level) &&
      (event === "all" || item.event.indexOf(event) === 0) &&
      (!q || JSON.stringify(item).toLowerCase().indexOf(q) >= 0)
    );
    return { items: deep(rows.slice(offset, offset + limit)), total: rows.length, limit, offset, filters: { level, event, q } };
  }

  function logsSchema() {
    return {
      format: "jsonl", service: "qt-bff", env: "SIM", version: "0.43.0", path: "offline-mock",
      fields: { ts: "时间", level: "级别", event: "事件", message: "消息", request_id: "请求 ID", actor: "操作者" },
      levels: ["debug", "info", "warn", "error"],
      redacted_keys: ["password", "token", "secret", "authorization"],
      retention_days: 7, rotation: "daily", loki: { labels: ["service", "env", "level", "event"] }
    };
  }

  function alertDispatch() {
    return {
      total: state.alertDeliveries ? state.alertDeliveries.length : 0,
      escalations: 0, by_channel: { console: state.alerts.length }, by_level: {},
      recent: state.alertDeliveries || [],
      config: {
        config_path: "configs/alerts.yaml",
        channels: {
          console: { type: "in_app", enabled: true, configured: true },
          webhook: { type: "webhook", enabled: true, configured: false, url_env: "QT_ALERT_WEBHOOK" },
          email: { type: "email", enabled: false, configured: false }
        },
        routes: { P0: ["console", "webhook"], P1: ["console", "webhook"], P2: ["console"], P3: ["console"] },
        escalation: { P0: { after_minutes: 5 }, P1: { after_minutes: 15 }, P2: { after_minutes: 60 }, P3: { after_minutes: 0 } },
        dedupe_minutes: 5
      }
    };
  }

  function testAlert(level) {
    const alert = {
      id: "AL-" + (++state.seq), level: level, title: "测试告警 · " + level,
      detail: "离线演示告警通道测试", source: "test", ts: nowIso(), acknowledged: false, escalated: false,
      delivery: { ok: true, delivered: 1, failed: 0, skipped: 1, channels: ["console"], last_ts: nowIso() }
    };
    state.alerts.unshift(alert);
    state.alertDeliveries = state.alertDeliveries || [];
    state.alertDeliveries.unshift({ id: "DLV-" + state.seq, alert_id: alert.id, level: level, title: alert.title, channel: "console", reason: "initial", status: "delivered", ts: nowIso(), latency_ms: 0 });
    return { alert: deep(alert), deliveries: deep(state.alertDeliveries.slice(0, 1)), audit_id: audit("ALERT_TEST", alert.id, "发送 " + level + " 测试告警") };
  }

  function runbookList() {
    return [
      { id: "RB-P0-KILL", title: "Kill Switch 处置", levels: ["P0"], match: ["kill switch"], owner: "risk-on-call", review_minutes: 10, steps: [{ action: "确认 Kill Switch 生效", verify: "kill_switch=true" }, { action: "核对持仓与账本", verify: "positions=0" }] },
      { id: "RB-P0-GENERIC", title: "P0 通用应急处置", levels: ["P0"], fallback: true, owner: "on-call", review_minutes: 10, steps: [{ action: "停止新增交易", verify: "无新增订单" }] },
      { id: "RB-P1-ACCOUNT", title: "账户同步偏差处置", levels: ["P1"], match: ["账户同步偏差"], owner: "trading-ops", review_minutes: 15, steps: [{ action: "查看偏差字段", verify: "drift 可见" }, { action: "修复后手动同步", verify: "sync_ok=true" }] },
      { id: "RB-P1-GENERIC", title: "P1 通用处置", levels: ["P1"], fallback: true, owner: "on-call", review_minutes: 30, steps: [{ action: "确认告警与影响范围", verify: "告警可见" }] },
      { id: "RB-P2-GENERIC", title: "P2 通用处置", levels: ["P2"], fallback: true, owner: "trading-ops", review_minutes: 60, steps: [{ action: "查看指标并确认告警", verify: "ALERT_ACK" }] },
      { id: "RB-P3-GENERIC", title: "P3 通用处置", levels: ["P3"], fallback: true, owner: "trading-ops", review_minutes: 120, steps: [{ action: "记录观察项", verify: "告警详情" }] }
    ];
  }

  function mockRunbook(alert) {
    const list = runbookList();
    const text = String(alert.title || "").toLowerCase();
    return list.find(r => !r.fallback && r.levels.indexOf(alert.level) >= 0 && (r.match || []).some(k => text.indexOf(k) >= 0)) ||
      list.find(r => r.fallback && r.levels.indexOf(alert.level) >= 0) || null;
  }

  function runbookCoverage() {
    const levels = { P0: { total: 0, covered: 0, coverage_pct: 100 }, P1: { total: 0, covered: 0, coverage_pct: 100 }, P2: { total: 0, covered: 0, coverage_pct: 100 }, P3: { total: 0, covered: 0, coverage_pct: 100 } };
    const details = [];
    state.alerts.forEach(a => {
      const stat = levels[a.level] || levels.P3;
      stat.total += 1;
      const rb = mockRunbook(a);
      if (rb) stat.covered += 1;
      details.push({ alert_id: a.id, level: a.level, title: a.title, runbook_id: rb ? rb.id : null, covered: !!rb });
    });
    Object.keys(levels).forEach(k => { levels[k].coverage_pct = levels[k].total ? round(levels[k].covered / levels[k].total * 100, 2) : 100; });
    return { ok: levels.P0.coverage_pct >= 100 && levels.P1.coverage_pct >= 100, levels, alerts: details, runbooks: runbookList().length, drills: 0, recent_drills: [] };
  }

  function runbooks() {
    return { items: runbookList(), levels: ["P0", "P1", "P2", "P3"], fallbacks: ["RB-P0-GENERIC", "RB-P1-GENERIC", "RB-P2-GENERIC", "RB-P3-GENERIC"], coverage: runbookCoverage(), recent_drills: [] };
  }

  function alertRunbook(id) {
    const alert = state.alerts.find(a => a.id === id);
    if (!alert) throw new Error("alert not found");
    return { alert: deep(alert), runbook: mockRunbook(alert), drills: [] };
  }

  function drillRunbook(id) {
    const rb = runbookList().find(r => r.id === id);
    if (!rb) throw new Error("runbook not found");
    const drill = { id: "DRL-" + (++state.seq), runbook_id: id, title: rb.title, levels: rb.levels, actor: "offline", ts: nowIso(), notes: "离线演练", status: "passed", steps: rb.steps.length };
    state.runbookDrills = state.runbookDrills || [];
    state.runbookDrills.unshift(drill);
    return { runbook: rb, drill: drill, audit_id: audit("RUNBOOK_DRILL", id, "完成 Runbook 演练：" + rb.title) };
  }

  function idempotencySummary() {
    const items = state.orders.filter(o => o.client_order_id).map(o => ({ key: o.client_order_id, order_id: o.id, hits: 0, created_at: o.created_at, last_seen_at: o.created_at }));
    return { total: items.length, hits: 0, items: items.slice(0, 50) };
  }

  function recovery() {
    return {
      ok: true, source: "offline-mock", mode: "memory", checked_at: nowIso(), restore_seconds: 0.1,
      target_seconds: 300, within_target: true, snapshot_age_s: 0,
      counts: { orders: state.orders.length, positions: state.positions.length, audit: state.audit.length, fills: 0 },
      checks: [
        { id: "snapshot", label: "状态快照可读", ok: true, detail: "offline" },
        { id: "orders", label: "订单数量一致", ok: true, detail: "offline" },
        { id: "positions", label: "持仓数量一致", ok: true, detail: "offline" },
        { id: "target", label: "恢复时间 ≤ 5 分钟", ok: true, detail: "0.100s" }
      ],
      missing: []
    };
  }

  function drills() {
    const items = [
      { id: "process_restart", title: "进程重启恢复", runbook: "RB-P1-RECONCILE" },
      { id: "network_partition", title: "网络分区与重连", runbook: "RB-P1-RECONCILE" },
      { id: "disk_full", title: "磁盘写满保护", runbook: "RB-P1-GENERIC" },
      { id: "mt5_crash", title: "MT5 网关崩溃", runbook: "RB-P1-ACCOUNT" }
    ];
    return { items: items, recent: state.disasterDrills || [], total: (state.disasterDrills || []).length, passed: (state.disasterDrills || []).filter(d => d.ok).length };
  }

  function runDrill(scenario) {
    const meta = drills().items.find(x => x.id === scenario);
    if (!meta) throw new Error("scenario not found");
    const record = { id: "DRL-" + (++state.seq), scenario: scenario, title: meta.title, runbook: meta.runbook, actor: "offline", ts: nowIso(), status: "passed", ok: true, duration_ms: 1.0, checks: [{ id: "offline", label: "离线检查", ok: true, detail: "offline" }] };
    state.disasterDrills = state.disasterDrills || [];
    state.disasterDrills.unshift(record);
    return { drill: record, audit_id: audit("DISASTER_DRILL", scenario, "灾备演练：" + meta.title) };
  }

  function dailyReport(date) {
    const day = date || nowIso().slice(0, 10);
    return {
      id: "RPT-" + day, date: day, generated_at: nowIso(), mode: "SIM", ok: true, missing: [],
      pnl: { realized: 0, day_pnl: 0 },
      trading: { orders_created: state.orders.length, orders_filled: state.orders.filter(o => o.status === "FILLED").length, fills: 0, closed_qty: 0, positions_opened: state.positions.length, positions_closed: 0, positions_open: state.positions.length },
      costs: { commission: 0, slippage_pips: 0 },
      execution: { orders_submitted: state.orders.length, fills: 0, reject_rate_pct: 0, fill_rate_pct: 100 },
      checks: [{ id: "ledger", label: "账本每日汇总", ok: true, detail: "offline" }, { id: "execution", label: "执行质量与账本一致", ok: true, detail: "offline" }, { id: "audit", label: "审计哈希链", ok: true, detail: "offline" }, { id: "reconcile", label: "启动/重连对账", ok: true, detail: "offline" }]
    };
  }

  function sendDailyReport(date) {
    const report = dailyReport(date);
    const deliveries = [{ id: "DLV-RPT", alert_id: report.id, level: "P2", title: "每日交易日报 " + report.date, channel: "console", reason: "daily_report", status: "delivered", ts: nowIso(), latency_ms: 0 }];
    state.alertDeliveries = (deliveries || []).concat(state.alertDeliveries || []);
    return { report: report, deliveries: deliveries, audit_id: audit("REPORT_SENT", report.date, "发送每日交易日报 " + report.date) };
  }

  function riskDecisions() {
    const items = (state.riskDecisions || []).slice();
    return { items: deep(items), total: items.length, limit: 50, offset: 0 };
  }

  function replayRiskDecision(id) {
    const original = (state.riskDecisions || []).find(item => item.id === id);
    if (!original) throw new Error("risk decision not found");
    return { original: deep(original), replay: deep(original), same_result: true, diffs: [] };
  }

  function riskDrills() {
    const items = [
      { id: "extreme_move", title: "极端行情风控", runbook: "RB-P0-GENERIC" },
      { id: "disconnect", title: "断线重连风控", runbook: "RB-P1-RECONCILE" },
      { id: "duplicate_signal", title: "重复信号去重", runbook: "RB-P1-RECONCILE" }
    ];
    return { items: items, recent: state.riskDrillRecords || [], total: (state.riskDrillRecords || []).length, passed: (state.riskDrillRecords || []).filter(d => d.ok).length, summary: { total: 0, passed: 0, rejected: 0, recent: [] } };
  }

  function runRiskDrill(scenario) {
    const meta = riskDrills().items.find(item => item.id === scenario);
    if (!meta) throw new Error("risk scenario not found");
    const record = { id: "RDR-" + (++state.seq), scenario: scenario, title: meta.title, runbook: meta.runbook, actor: "offline", ts: nowIso(), status: "passed", ok: true, duration_ms: 1, checks: [{ id: "offline", label: "离线检查", ok: true, detail: "offline" }] };
    state.riskDrillRecords = state.riskDrillRecords || [];
    state.riskDrillRecords.unshift(record);
    return { drill: record, runbook: meta.runbook, audit_id: audit("RISK_DRILL", scenario, "风控演练：" + meta.title) };
  }

  function governanceBoard() {
  return {
    ok: true,
    version: "0.43.0",
    iteration: 41,
    commit: "offline",
    generated_at: nowIso(),
    tasks: {
      total: 124, done: 97, partial: 4, todo: 23,
      done_pct: 78.23, weighted_pct: 79.84, remaining_days: 48,
      by_priority: { P0: { done: 64, partial: 2, todo: 10 }, P1: { done: 24, partial: 2, todo: 5 }, P2: { done: 9, partial: 0, todo: 8 } },
      by_epic: {}
    },
    partials: [
      { id: "T0.4", title: "容器化开发环境", priority: "P0", reason: "Docker 运行时待可用环境" },
      { id: "T9A.1", title: "控制台技术选型与设计系统", priority: "P0", reason: "React 迁移未启动" },
      { id: "T10.2", title: "四周运行与巡检", priority: "P0", reason: "真实 4 周运行待墙钟时间" },
      { id: "T12.3", title: "S5 协整配对", priority: "P2", reason: "真实 EUR/GBP 数据待验证" }
    ],
    todo_p0: [
      { id: "T0.5", title: "MT5 模拟账户与条款确认", estimate: 1 },
      { id: "T1.1", title: "数据源选择与授权", estimate: 1 }
    ],
    risks: { ok: true, total: 3, open: 2, critical_open: 1, overdue_reviews: 0, items: [] },
    adrs: [
      { id: "0001", title: "采用零构建原生 JS", status: "已接受", date: "2026-12-05" },
      { id: "0005", title: "模拟盘验收 GO/NO-GO 与双签", status: "已接受", date: "2026-12-09" }
    ],
    release: { version: "v0.43.0", tag: "v0.43.0", commit: "offline" },
    blockers: [{ id: "E11", title: "小资金实盘", reason: "需 MT5、真实账户与验收 GO" }]
  };
}

function freezeStatus() {
    const checks = [
      { id: "configs", label: "配置文件哈希可计算", ok: true, detail: "offline" },
      { id: "audit", label: "审计哈希链完整", ok: true, detail: "offline" },
      { id: "recovery", label: "恢复检查通过", ok: true, detail: "offline" },
      { id: "runbook", label: "P0/P1 Runbook 全覆盖", ok: true, detail: "offline" }
    ];
    return { kind: "simulation-freeze", version: "0.43.0", git_commit: "offline", env: "SIM", generated_at: nowIso(), data_version: "sim-market-v1", configs: {}, strategies: [], checks: checks, ready: true, last_freeze: state.lastFreeze || null };
  }

  function freezeDeployment() {
    const manifest = freezeStatus();
    state.lastFreeze = { version: manifest.version, git_commit: manifest.git_commit, generated_at: manifest.generated_at, path: "offline", actor: "offline", ready: true, checks: manifest.checks };
    return { manifest: manifest, freeze: state.lastFreeze, audit_id: audit("DEPLOYMENT_FROZEN", manifest.version, "冻结模拟盘部署") };
  }

  function riskParameters() {
    return { source: "configs/risk.yaml", version: "v1.0", limits: LIMITS, rules: [], rule_count: 0 };
  }

  function positionSize(payload) {
    const inst = INST[String(payload.symbol || "").toUpperCase()] || INST.XAUUSD;
    const riskPct = Number(payload.risk_pct || LIMITS.perTrade);
    const equity = Number(payload.equity || 100000);
    const distance = Math.abs(Number(payload.entry) - Number(payload.stop));
    const pipDistance = inst.pip ? distance / inst.pip : 0;
    const lots = Math.min(inst.maxLot, Math.max(0, Math.floor((equity * riskPct / 100) / (pipDistance * inst.pipValue || 1) * 100) / 100));
    return { symbol: payload.symbol, entry: payload.entry, stop: payload.stop, pip_distance: round(pipDistance, 2), risk_pct: riskPct, equity, suggested_lots: lots, actual_risk: round(lots * pipDistance * inst.pipValue, 2), actual_risk_pct: riskPct };
  }

  function resetBreakers() {
    state.riskBreakers = { active: false, reasons: [], checks: {}, metrics: {} };
    return { ok: true, breakers: state.riskBreakers, audit_id: audit("RISK_BREAKER_RESET", "account", "离线复位熔断") };
  }

  function dataOverview() {
    return {
      manifest_version: 1, data_root: "offline-mock", datasets: 0, rows: 0,
      costs: { rows: 4, path: "offline-mock", sha256: "offline" },
      quality: [],
      calendar: { timezone: "UTC", dst: false, days: [], open_days: 5 }
    };
  }

  function generateData() {
    const entry = { id: "SIM-XAUUSD-M1", kind: "bars", symbol: "XAUUSD", timeframe: "M1", rows: 1440, sha256: "offline", source: "offline" };
    state.dataDatasets = (state.dataDatasets || []).concat([entry]);
    return { dataset: entry, manifest_version: 2 };
  }

  function rebuildCosts() {
    return { costs: { rows: 4, path: "offline-mock", sha256: "offline" } };
  }

  function auditQuery(params) {
    const limit = Math.max(1, Math.min(Number(params.limit) || 25, 500));
    const offset = Math.max(0, Number(params.offset) || 0);
    const action = params.action || "all";
    const q = String(params.q || "").toLowerCase();
    const rows = state.audit.filter(a => (action === "all" || a.action.indexOf(action) === 0) && (!q || JSON.stringify(a).toLowerCase().includes(q)));
    return { items: deep(rows.slice(offset, offset + limit)), total: rows.length, limit, offset, filters: { action, q } };
  }

  function mulberry32(a) { return function () { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  function hashStr(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }
  function ema(values, n) { const out = []; const k = 2 / (n + 1); let e = values[0]; out.push(e); for (let i = 1; i < values.length; i++) { e = k * values[i] + (1 - k) * e; out.push(e); } return out; }
  function candles(symbol, tf, limit) {
    limit = Math.max(30, Math.min(limit || 90, 240));
    const inst = INST[symbol] || INST.XAUUSD;
    const secs = { M15: 900, H1: 3600, H4: 14400, D1: 86400 }[tf] || 3600;
    const bucket = Math.floor(Date.now() / 1000 / secs);
    const rng = mulberry32(hashStr(symbol + ":" + tf + ":" + bucket));
    const rows = []; let price = inst.base * (1 + (rng() - 0.5) * 0.016);
    const start = Date.now() - secs * (limit - 1) * 1000;
    for (let i = 0; i < limit; i++) {
      const o = price; const c = o + (rng() - 0.5) * inst.vol * inst.base * 2.2;
      const w = Math.abs(rng() - 0.5) * inst.vol * inst.base + Math.abs(c - o) * 0.15;
      const h = Math.max(o, c) + w; const l = Math.min(o, c) - w;
      const d = new Date(start + i * secs * 1000);
      const t = tf === "D1" ? d.toISOString().slice(0, 10) : d.toISOString().slice(5, 16).replace("T", " ");
      rows.push({ t, o: round(o, inst.digits), h: round(h, inst.digits), l: round(l, inst.digits), c: round(c, inst.digits), v: Math.round(120 + rng() * 1400) });
      price = c;
    }
    const live = quote(symbol).mid; const shift = live - rows[rows.length - 1].c;
    rows.forEach(r => { ["o", "h", "l", "c"].forEach(k => { r[k] = round(r[k] + shift, inst.digits); }); });
    const closes = rows.map(r => r.c);
    const e20 = ema(closes, 20), e50 = ema(closes, 50);
    const bbMid = [], bbUp = [], bbLo = [];
    for (let i = 0; i < closes.length; i++) {
      if (i < 19) { bbMid.push(null); bbUp.push(null); bbLo.push(null); continue; }
      const w = closes.slice(i - 19, i + 1); const mean = w.reduce((a, b) => a + b, 0) / 20;
      const sd = Math.sqrt(w.reduce((a, b) => a + Math.pow(b - mean, 2), 0) / 20);
      bbMid.push(round(mean, inst.digits)); bbUp.push(round(mean + 2 * sd, inst.digits)); bbLo.push(round(mean - 2 * sd, inst.digits));
    }
    return { symbol, tf, candles: rows, indicators: { ema20: e20, ema50: e50, bb_mid: bbMid, bb_upper: bbUp, bb_lower: bbLo }, meta: { source: "offline-mock", digits: inst.digits } };
  }

  window.QTMock = {
    INST, SYMBOLS, LIMITS, state, reset, snapshot, preview, place, cancelOrder,
    closePosition, modifyOrder, flattenAll, strategyAction, killSwitch, ackAlert, candles, auditQuery,
    orderReplay, omsAuditSummary, accountSync, accountSyncNow, logs, logsSchema,
    alertDispatch, testAlert, runbooks, runbookCoverage, alertRunbook, drillRunbook,
    idempotencySummary, recovery, drills, runDrill, dailyReport, sendDailyReport,
    riskDecisions, replayRiskDecision, riskDrills, runRiskDrill, governanceBoard, freezeStatus, freezeDeployment,
    riskParameters, positionSize, resetBreakers,
    dataOverview, generateData, rebuildCosts,
    resetDemo() { reset(); return snapshot(); }
  };
  reset();
})();
