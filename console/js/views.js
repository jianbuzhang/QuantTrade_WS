/* Page renderers. Pure functions return HTML; app.js binds events. */
(function () {
  "use strict";
  const QT = window.QT;
  const F = QT.fmt;

  const dot = status => '<span class="dot ' + (status || "muted") + '"></span>';
  const badge = (text, tone) => '<span class="badge ' + (tone || "muted") + '">' + F.esc(text) + "</span>";

  function card(title, body, actions, cls) {
    return '<section class="card ' + (cls || "") + '">' +
      '<div class="card-head"><div class="card-title">' + title + '</div><div class="card-actions">' + (actions || "") + "</div></div>" +
      '<div class="card-body">' + body + "</div></section>";
  }

  function kpi(label, value, sub, tone) {
    return '<div class="kpi ' + (tone || "") + '"><div class="kpi-label">' + F.esc(label) + '</div><div class="kpi-value">' + value + '</div><div class="kpi-sub">' + sub + "</div></div>";
  }

  function empty(text) {
    return '<div class="empty">' + F.esc(text) + "</div>";
  }

  function pnl(v) {
    return '<span class="' + F.cls(v) + '">' + F.money(v, true) + "</span>";
  }

  function side(s) {
    return s === "buy" ? '<span class="side buy">多</span>' : '<span class="side sell">空</span>';
  }

  function statusLabel(status) {
    return { running: "运行中", waiting: "等待", paused: "暂停", stopped: "已停止", degraded: "降级", online: "在线" }[status] || status;
  }

  function statusTone(status) {
    return { running: "ok", waiting: "warn", paused: "warn", stopped: "muted", degraded: "warn" }[status] || "muted";
  }

  function positionsTable(rows, compact) {
    if (!rows || !rows.length) return empty("当前没有持仓。策略信号或手动下单后会出现在这里。");
    const head = "<tr><th>品种</th><th>方向</th><th>手数</th><th>开仓</th><th>现价</th><th>浮动盈亏</th>" +
      (compact ? "" : "<th>止损 / 止盈</th><th>策略</th>") + "<th></th></tr>";
    const body = rows.map(p =>
      "<tr>" +
        '<td><b>' + F.esc(p.symbol) + "</b></td>" +
        "<td>" + side(p.side) + "</td>" +
        '<td class="num">' + p.qty.toFixed(2) + "</td>" +
        '<td class="num">' + F.price(p.entry, F.priceDigits(p.symbol)) + "</td>" +
        '<td class="num">' + F.price(p.current, F.priceDigits(p.symbol)) + "</td>" +
        '<td class="num">' + pnl(p.pnl) + '<span class="sub">' + (p.pips >= 0 ? "+" : "") + p.pips + " pips</span></td>" +
        (compact ? "" : '<td class="num small">' + F.price(p.sl, F.priceDigits(p.symbol)) + " / " + F.price(p.tp, F.priceDigits(p.symbol)) + "</td><td>" + badge(p.strategy, "muted") + "</td>") +
        '<td><button class="btn tiny ghost" data-action="close-position" data-id="' + p.id + '">平仓</button>' + (compact ? "" : '<button class="btn tiny ghost" data-action="partial-close" data-id="' + p.id + '">部分</button>') + "</td>" +
      "</tr>").join("");
    return '<div class="table-wrap"><table class="table"><thead>' + head + "</thead><tbody>" + body + "</tbody></table></div>";
  }

  function strategyRow(s) {
    return '<div class="strategy-row">' +
      '<div class="strategy-main">' + dot(statusTone(s.status)) + '<b>' + F.esc(s.id + " " + s.name) + "</b>" + badge(statusLabel(s.status), statusTone(s.status)) + "</div>" +
      '<div class="strategy-meta"><span>持仓 ' + s.positions + "</span><span>PnL " + pnl(s.pnl) + "</span></div>" +
      "</div>";
  }

  function alertList(alerts, limit) {
    const list = (alerts || []).slice(0, limit || 6);
    if (!list.length) return empty("暂无告警。");
    return '<div class="alert-list">' + list.map(a =>
      '<div class="alert ' + (a.acknowledged ? "acked" : "") + '">' +
        '<div class="alert-level ' + (a.level === "P0" ? "p0" : a.level === "P1" ? "p1" : a.level === "P2" ? "p2" : "p3") + '">' + F.esc(a.level) + "</div>" +
        '<div class="alert-body"><div class="alert-title">' + F.esc(a.title) + "</div><div class=\"alert-detail\">" + F.esc(a.detail) + "</div><div class=\"alert-time\">" + F.ts(a.ts) + (a.delivery ? ' · <span class="badge ' + (a.delivery.ok ? "ok" : "danger") + '">送达 ' + F.esc(a.delivery.delivered || 0) + "/" + F.esc((a.delivery.channels || []).length) + "</span>" : "") + (a.escalated ? ' · <span class="badge warn">已升级</span>' : "") + "</div></div>" +
        (a.acknowledged ? '<span class="muted small">已确认</span>' : '<button class="btn tiny ghost" data-action="ack-alert" data-id="' + a.id + '">确认</button>') +
        '<button class="btn tiny ghost" data-action="alert-runbook" data-id="' + a.id + '">处置</button>' +
      "</div>").join("") + "</div>";
  }

  function gauge(label, fillPct, valueText, hint) {
    const pct = Math.max(0, Math.min(100, Number(fillPct) || 0));
    const tone = pct >= 90 ? "danger" : pct >= 70 ? "warn" : "ok";
    return '<div class="gauge">' +
      '<div class="gauge-head"><span>' + F.esc(label) + "</span><b>" + valueText + "</b></div>" +
      '<div class="gauge-track"><i class="' + tone + '" style="width:' + pct.toFixed(1) + '%"></i></div>' +
      (hint ? '<div class="gauge-hint">' + hint + "</div>" : "") +
      "</div>";
  }

  function connChips(c) {
    const items = [
      ["网关心跳", c.heartbeat_ms + " ms", c.heartbeat_ms < 50 ? "ok" : "warn"],
      ["Tick 年龄", c.tick_age_s + " s", c.tick_age_s < 2 ? "ok" : "warn"],
      ["WS 延迟", c.ws_latency_ms + " ms", c.ws_latency_ms < 80 ? "ok" : "warn"],
      ["下单 P50", c.order_latency_p50 + " ms", c.order_latency_p50 < 150 ? "ok" : "warn"],
      ["下单 P99", c.order_latency_p99 + " ms", c.order_latency_p99 < 300 ? "ok" : "warn"],
      ["拒单率", c.reject_rate_pct + "%", c.reject_rate_pct < 1 ? "ok" : "warn"],
      ["滑点", c.slippage_pips + " pips", c.slippage_pips < 0.5 ? "ok" : "warn"],
      ["重连", c.reconnect_count + " 次", c.reconnect_count === 0 ? "ok" : "warn"]
    ];
    return '<div class="conn-grid">' + items.map(x =>
      '<div class="conn-item ' + x[2] + '"><span>' + x[0] + "</span><b>" + x[1] + "</b></div>"
    ).join("") + "</div>";
  }

  function orderTable(orders) {
    if (!orders || !orders.length) return empty("暂无订单。");
    const body = orders.map(o => {
      const total = Number(o.qty);
      const filled = Number(o.filled_qty != null ? o.filled_qty : (o.status === "FILLED" ? o.qty : 0));
      const remaining = Math.max(0, total - filled);
      const open = o.status === "NEW" || o.status === "PARTIALLY_FILLED";
      const statusTone = o.status === "FILLED" ? "ok" : open ? "warn" : o.status === "CANCELED" ? "muted" : "danger";
      return "<tr>" +
        '<td class="mono small">' + F.esc(o.id) + "</td>" +
        '<td class="small">' + F.ts(o.created_at) + "</td>" +
        '<td><b>' + F.esc(o.symbol) + "</b></td>" +
        "<td>" + side(o.side) + "</td>" +
        '<td class="num">' + total.toFixed(2) + "</td>" +
        '<td class="small">' + filled.toFixed(2) + " / " + remaining.toFixed(2) + "</td>" +
        '<td class="small">' + F.esc(o.type) + "</td>" +
        '<td class="num">' + F.price(o.price, F.priceDigits(o.symbol)) + "</td>" +
        '<td>' + badge(o.status, statusTone) + "</td>" +
        '<td class="small">' + F.esc(o.source) + "</td>" +
        '<td><button class="btn tiny ghost" data-action="order-replay" data-id="' + o.id + '">回放</button>' + (open ? '<button class="btn tiny ghost" data-action="modify-order" data-id="' + o.id + '">改单</button><button class="btn tiny ghost" data-action="cancel-order" data-id="' + o.id + '">撤单</button>' : "") + "</td>" +
      "</tr>";
    }).join("");
    return '<div class="table-wrap"><table class="table"><thead><tr><th>订单号</th><th>时间</th><th>品种</th><th>方向</th><th>手数</th><th>成交/剩余</th><th>类型</th><th>价格</th><th>状态</th><th>来源</th><th></th></tr></thead><tbody>' + body + "</tbody></table></div>";
  }

  // ------------------------------------------------------------------ overview
  function overview(s) {
    const a = s.account, r = s.risk, c = s.connectivity;
    return '<div class="kpi-grid">' +
        kpi("净值", F.money(a.equity), '<span class="' + F.cls(a.day_pnl) + '">' + F.money(a.day_pnl, true) + " · " + F.pct(a.day_pnl_pct) + "</span>") +
        kpi("今日盈亏", F.money(a.day_pnl, true), "峰值 " + F.money(a.peak_equity) + " · 回撤 " + F.pct(a.drawdown_pct), a.day_pnl >= 0 ? "good" : "bad") +
        kpi("保证金水平", F.pct(a.margin_level, 0), "已用 " + F.money(a.margin_used) + " · 可用 " + F.money(a.free_margin)) +
        kpi("风险占用", F.pct(r.usage.risk_used_pct, 0), "风险桶 " + F.pct(r.usage.risk_bucket_pct) + " / " + F.pct(r.limits.correlation_bucket_pct), "warn") +
      "</div>" +
      '<div class="grid-12">' +
        card("权益曲线", '<div class="chart-head"><span class="muted small">今日 · ' + s.equity_curve.length + " 个采样点</span>" + badge("SIM", "warn") + '</div><svg id="equityChart" class="spark"></svg>', '<a class="link" href="#/account">账户明细 →</a>', "col-8") +
        card("风险预算", '<div class="gauges">' +
          gauge("日亏损", r.usage.daily_loss_used_pct, F.pct(r.usage.daily_loss_used_pct, 0) + " 已用", "限额 " + F.pct(r.limits.max_daily_loss_pct)) +
          gauge("回撤", r.usage.drawdown_used_pct, F.pct(a.drawdown_pct) + " / " + F.pct(r.limits.max_drawdown_pct)) +
          gauge("保证金", r.usage.margin_used_pct, F.pct(r.usage.margin_used_pct)) +
          gauge("风险桶", r.usage.risk_bucket_pct / r.limits.correlation_bucket_pct * 100, F.pct(r.usage.risk_bucket_pct) + " / " + F.pct(r.limits.correlation_bucket_pct)) +
        "</div>", '<a class="link" href="#/risk">风险中心 →</a>', "col-4") +
      "</div>" +
      '<div class="grid-12">' +
        card("持仓（" + s.positions.length + "）", positionsTable(s.positions, true), '<button class="btn tiny danger-ghost" data-action="flatten-all">一键全平</button>', "col-7") +
        card("策略状态", '<div class="strategy-list">' + s.strategies.map(strategyRow).join("") + "</div>", '<a class="link" href="#/strategies">策略中心 →</a>', "col-5") +
      "</div>" +
      '<div class="grid-12">' +
        card("告警", alertList(s.alerts, 4), '<a class="link" href="#/logs">全部日志 →</a>', "col-6") +
        card("通讯与执行质量", connChips(c), '<a class="link" href="#/connectivity">通讯详情 →</a>', "col-6") +
      "</div>";
  }

  // ------------------------------------------------------------------ flow
  function flowStatus(level) {
    return {
      ok: ["正常", "b-green"],
      warn: ["注意", "b-gold"],
      down: ["异常", "b-red"],
      sim: ["模拟", "b-blue"],
      off: ["未启用", "b-gray"]
    }[level] || ["未启用", "b-gray"];
  }

  function graphNode(opts) {
    const st = flowStatus(opts.level);
    const dot = opts.level === "ok" ? "ok" : opts.level === "warn" ? "warn" : opts.level === "down" ? "danger" : "muted";
    const w = opts.w || 170;
    const h = opts.h || 104;
    return '<a class="flow-node graph-node status-' + opts.level + '" href="' + opts.href + '" title="' + F.esc(opts.desc) + '" ' +
      'style="left:' + (opts.x / 11).toFixed(2) + '%;top:' + (opts.y / 6.6).toFixed(2) + '%;width:' + (w / 11).toFixed(2) + '%;height:' + (h / 6.6).toFixed(2) + '%">' +
      '<div class="node-head"><span class="dot ' + dot + '"></span><b>' + F.esc(opts.title) + '</b><span class="badge ' + st[1] + '">' + st[0] + '</span></div>' +
      '<p>' + F.esc(opts.desc) + '</p>' +
      '<div class="node-metrics">' + opts.metrics.map(x => '<span>' + x + '</span>').join('') + '</div>' +
      '<div class="node-foot">' + F.esc(opts.action) + ' →</div>' +
    '</a>';
  }

  function flow(s) {
    const c = s.connectivity, a = s.account, r = s.risk, u = r.usage;
    const st = s.system.storage || {};
    const q = s.quotes;
    const running = s.strategies.filter(x => x.status === "running").length;
    const p0 = s.alerts.filter(x => x.level === "P0" && !x.acknowledged).length;
    const online = QT.state.apiOnline;
    const dataLevel = !online ? "off" : (c.gateway === "online" && c.tick_age_s <= 2) ? "ok" : c.tick_age_s <= 5 ? "warn" : "down";
    const storeLevel = st.persisted ? "ok" : "warn";
    const strategyLevel = running > 0 ? "ok" : "warn";
    const riskLevel = r.kill_switch ? "down" : u.risk_used_pct >= 70 ? "warn" : "ok";
    const execLevel = c.gateway === "online" ? "ok" : "warn";
    const accountLevel = a.margin_level > 200 ? "ok" : "warn";
    const consoleLevel = online ? "ok" : "off";
    const overall = !online ? "warn" : r.kill_switch ? "down" : dataLevel;
    const overallSt = flowStatus(overall);
    const overallDot = overall === "ok" ? "ok" : overall === "warn" ? "warn" : overall === "down" ? "danger" : "muted";
    const streamLabel = QT.state.stream === "live" ? "SSE 实时" : online ? "轮询" : "离线";
    const pnl = s.strategies.reduce((sum, x) => sum + x.pnl, 0);
    const fills = s.orders.filter(o => o.status === "FILLED").length;
    const sizeKb = (Number(st.size_bytes || 0) / 1024).toFixed(1);
    const auditCount = st.audit_events != null ? st.audit_events : s.audit.length;

    const nodes = [
      graphNode({
        x: 40, y: 66, title: '数据源', href: '#/market', level: dataLevel,
        desc: 'MT5 / Dukascopy / 宏观日历',
        metrics: ['4 品种', 'XAU ' + F.price(q.XAUUSD.bid, 2)],
        action: '进入行情'
      }),
      graphNode({
        x: 250, y: 66, title: '采集与治理', href: '#/connectivity', level: dataLevel,
        desc: 'Tick/Bar 采集、清洗、时区校准',
        metrics: ['WS ' + c.ws_latency_ms + 'ms', '心跳 ' + c.heartbeat_ms + 'ms'],
        action: '查看通讯'
      }),
      graphNode({
        x: 460, y: 66, title: '存储 / 特征', href: '#/settings', level: storeLevel,
        desc: 'SQLite 快照 + Feature Store（规划）',
        metrics: [st.mode || 'memory', sizeKb + ' KB'],
        action: '存储设置'
      }),
      graphNode({
        x: 670, y: 66, title: '因子研究', href: '#/strategies', level: 'sim',
        desc: '因子挖掘、IC 检验、回测验证',
        metrics: ['12 因子', '模拟研究'],
        action: '查看策略'
      }),
      graphNode({
        x: 880, y: 66, title: '策略 / 组合', href: '#/strategies', level: strategyLevel,
        desc: '趋势 / 突破 / 均值回归 / 组合',
        metrics: [running + ' 运行', F.money(pnl, true)],
        action: '策略中心'
      }),
      graphNode({
        x: 880, y: 286, title: '风控', href: '#/risk', level: riskLevel,
        desc: '预交易检查、风险桶、熔断',
        metrics: [F.pct(u.risk_used_pct, 0), 'Kill ' + (r.kill_switch ? 'ON' : 'OFF')],
        action: '风险中心'
      }),
      graphNode({
        x: 670, y: 286, title: '执行 / OMS', href: '#/trade', level: execLevel,
        desc: '订单状态机、幂等、价格保护',
        metrics: [s.orders.length + ' 订单', c.order_latency_p50 + 'ms'],
        action: '订单与交易'
      }),
      graphNode({
        x: 460, y: 286, title: 'MT5 经纪商', href: '#/connectivity', level: execLevel,
        desc: 'MT5 网关、成交回报、重连',
        metrics: [c.gateway === 'online' ? '在线' : '降级', c.heartbeat_ms + 'ms'],
        action: '通讯监控'
      }),
      graphNode({
        x: 250, y: 286, title: '成交回报', href: '#/logs', level: dataLevel,
        desc: '成交、滑点、对账与审计',
        metrics: [fills + ' 成交', c.slippage_pips + ' pips'],
        action: '审计日志'
      }),
      graphNode({
        x: 40, y: 286, title: '账户 / 持仓', href: '#/account', level: accountLevel,
        desc: '净值、保证金、敞口、相关性',
        metrics: [s.positions.length + ' 持仓', F.pct(a.margin_level, 0)],
        action: '账户与持仓'
      }),
      graphNode({
        x: 40, y: 500, title: '审计 / 监控', href: '#/logs', level: storeLevel,
        desc: '追加式审计、告警、执行质量',
        metrics: [auditCount + ' 条', 'P0 ' + p0],
        action: '监控与审计'
      }),
      graphNode({
        x: 250, y: 500, w: 220, h: 112, title: '控制台', href: '#/settings', level: consoleLevel,
        desc: '10 页可视化、登录解锁、人工干预',
        metrics: ['10 页', streamLabel, QT.auth.canTrade() ? '交易中' : '只读'],
        action: '控制台设置'
      })
    ];

    const edges = [
      { d: 'M 210 118 L 246 118', label: 'Tick / Bar', lx: 228, ly: 110 },
      { d: 'M 420 118 L 456 118', label: '清洗 / 对齐', lx: 438, ly: 110 },
      { d: 'M 630 118 L 666 118', label: '特征', lx: 648, ly: 110 },
      { d: 'M 840 118 L 876 118', label: '因子 / 信号', lx: 858, ly: 110 },
      { d: 'M 965 170 L 965 282', label: '目标仓位', lx: 978, ly: 230 },
      { d: 'M 880 338 L 844 338', label: '审批 / 限额', lx: 862, ly: 330 },
      { d: 'M 670 338 L 634 338', label: '订单', lx: 652, ly: 330 },
      { d: 'M 460 338 L 424 338', label: '成交', lx: 442, ly: 330 },
      { d: 'M 250 338 L 214 338', label: '持仓', lx: 232, ly: 330 },
      { d: 'M 125 390 L 125 492', label: '盈亏 / 审计', lx: 138, ly: 446 },
      { d: 'M 210 550 L 246 550', label: '监控', lx: 228, ly: 542 }
    ];
    const feedback = [
      { d: 'M 350 496 C 430 466, 570 424, 686 394', label: '手动下单 / 平仓', lx: 520, ly: 432 },
      { d: 'M 420 496 C 570 460, 760 424, 900 394', label: 'Kill Switch', lx: 742, ly: 440 },
      { d: 'M 470 520 C 720 566, 1080 540, 1080 400 L 1080 140 L 1052 140', label: '配置 / 策略', lx: 1006, ly: 468 }
    ];

    function edgeSvg() {
      const main = edges.map(e =>
        '<path d="' + e.d + '" fill="none" stroke="#5a7592" stroke-width="1.8" marker-end="url(#fe-arrow)"/>' +
        (e.label ? '<text x="' + e.lx + '" y="' + e.ly + '" font-size="8.4" fill="#8fa5ba" text-anchor="middle">' + e.label + '</text>' : '')
      ).join('');
      const loop = feedback.map(e =>
        '<path d="' + e.d + '" fill="none" stroke="#b9a3ff" stroke-width="1.45" stroke-dasharray="5 4" marker-end="url(#fe-dash)"/>' +
        (e.label ? '<text x="' + e.lx + '" y="' + e.ly + '" font-size="8.2" fill="#b9a3ff" text-anchor="middle">' + e.label + '</text>' : '')
      ).join('');
      return '<svg class="flow-edge" viewBox="0 0 1100 660" preserveAspectRatio="none" aria-hidden="true">' +
        '<defs>' +
          '<marker id="fe-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7 Z" fill="#5a7592"/></marker>' +
          '<marker id="fe-dash" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7 Z" fill="#a78bfa"/></marker>' +
        '</defs>' + main + loop + '</svg>';
    }

    return '<div class="flow-summary">' +
        '<div class="flow-summary-main"><span class="dot ' + overallDot + '"></span><div><small>整体状态</small><b class="' + (overall === "ok" ? "pos" : overall === "down" ? "neg" : "warn-text") + '">' + overallSt[0] + '</b></div></div>' +
        '<div><small>数据延迟</small><b>' + c.tick_age_s + ' s</b></div>' +
        '<div><small>风险占用</small><b>' + F.pct(u.risk_used_pct, 0) + '</b></div>' +
        '<div><small>审计事件</small><b>' + auditCount + '</b></div>' +
        '<div><small>实时模式</small><b>' + streamLabel + '</b></div>' +
        '<div class="flow-updated">更新 ' + F.ts(s.meta.server_time) + ' · SIM 模拟</div>' +
      '</div>' +
      '<div class="flow-legend">' +
        '<span><i class="dot ok"></i>正常</span>' +
        '<span><i class="dot warn"></i>注意</span>' +
        '<span><i class="dot danger"></i>异常</span>' +
        '<span><i class="dot muted"></i>模拟 / 未启用</span>' +
        '<span class="flow-line solid"></span>自动业务流' +
        '<span class="flow-line dashed"></span>人工干预 / 反馈' +
        '<span class="flow-hint">点击节点跳转对应板块；状态随 SSE/轮询更新</span>' +
      '</div>' +
      '<div class="flow-canvas-wrap">' +
        '<div class="flow-canvas">' +
          edgeSvg() +
          '<span class="flow-zone zone-data">数据接入</span>' +
          '<span class="flow-zone zone-research">研究决策</span>' +
          '<span class="flow-zone zone-exec">交易执行</span>' +
          '<span class="flow-zone zone-account">账户与反馈</span>' +
          nodes.join('') +
        '</div>' +
      '</div>' +
      '<div class="flow-canvas-hint">← 左右滑动查看完整业务流 →</div>' +
      '<div class="flow-note">实线为自动业务流：数据 → 研究 → 策略 → 风控 → 执行 → 经纪商 → 账户 → 审计 → 控制台；虚线为人工干预与配置反馈。控制台不是交易后门，人工操作与策略订单走同一条风控、OMS、幂等与审计链路。</div>';
  }


  function newsCountdown(hhmm) {
    const parts = String(hhmm || "15:30").split(":");
    const now = new Date();
    const target = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), Number(parts[0]) || 0, Number(parts[1]) || 0, 0));
    if (target.getTime() <= now.getTime()) target.setUTCDate(target.getUTCDate() + 1);
    let seconds = Math.max(0, Math.floor((target.getTime() - now.getTime()) / 1000));
    const hours = Math.floor(seconds / 3600);
    seconds -= hours * 3600;
    const minutes = Math.floor(seconds / 60);
    const secs = seconds - minutes * 60;
    const pad = n => String(n).padStart(2, "0");
    return { minutes: Math.floor((target.getTime() - now.getTime()) / 60000), text: pad(hours) + ":" + pad(minutes) + ":" + pad(secs) };
  }

  // ------------------------------------------------------------------ market
  function market(s) {
    const q = s.quotes[QT.state.symbol] || s.quotes.XAUUSD;
    const d = F.priceDigits(q.symbol);
    const tabs = Object.keys(s.quotes).map(sym =>
      '<button class="tab ' + (sym === q.symbol ? "active" : "") + '" data-action="set-symbol" data-symbol="' + sym + '">' + sym + "</button>"
    ).join("");
    const tfs = ["M15", "H1", "H4", "D1"].map(tf =>
      '<button class="chip ' + (tf === QT.state.tf ? "active" : "") + '" data-action="set-tf" data-tf="' + tf + '">' + tf + "</button>"
    ).join("");
    const inds = [["ema20", "EMA20"], ["ema50", "EMA50"], ["bb", "BB(20,2)"], ["volume", "成交量"], ["atr", "ATR14"], ["adx", "ADX14"]].map(x =>
      '<label class="check"><input type="checkbox" data-action="toggle-indicator" data-ind="' + x[0] + '" ' + (QT.state.indicators[x[0]] ? "checked" : "") + "> " + x[1] + "</label>"
    ).join("");
    const candleData = QT.state.candles;
    const indicators = (candleData && candleData.indicators) || {};
    const lastOf = (arr) => {
      if (!arr) return null;
      for (let i = arr.length - 1; i >= 0; i--) if (arr[i] != null) return arr[i];
      return null;
    };
    const atrLast = lastOf(indicators.atr14);
    const adxLast = lastOf(indicators.adx14);
    const legend = '<span class="lg gold">EMA20</span><span class="lg blue">EMA50</span><span class="lg violet">BB(20,2)</span>' +
      (QT.state.indicators.volume ? '<span class="lg muted">成交量</span>' : "") +
      '<span class="lg atr">ATR14 ' + F.price(atrLast, d) + "</span>" +
      '<span class="lg adx">ADX14 ' + (adxLast == null ? "—" : Number(adxLast).toFixed(1)) + "</span>";
    const news = s.risk.news || {};
    const nfp = news.nfp_utc || "15:30";
    const countdown = newsCountdown(nfp);
    const watch = Object.values(s.quotes).map(x =>
      '<tr class="' + (x.symbol === q.symbol ? "selected" : "") + '" data-action="set-symbol" data-symbol="' + x.symbol + '">' +
        '<td><b>' + x.symbol + "</b><span class=\"sub\">" + F.esc(x.session) + "</span></td>" +
        '<td class="num">' + F.price(x.bid, F.priceDigits(x.symbol)) + "</td>" +
        '<td class="num"><span class="' + F.cls(x.change_pct) + '">' + (x.change_pct > 0 ? "+" : "") + x.change_pct + "%</span></td>" +
      "</tr>").join("");
    return '<div class="quote-strip">' +
        '<div class="quote-main"><div class="quote-symbol">' + q.symbol + '<span class="muted small">' + F.esc(q.name) + "</span></div>" +
        '<div class="quote-price">' + F.price(q.bid, d) + '<span class="bidask">BID</span></div>' +
        '<div class="quote-price ask">' + F.price(q.ask, d) + '<span class="bidask">ASK</span></div>' +
        '<div class="' + F.cls(q.change_pct) + ' big-change">' + (q.change_pct > 0 ? "+" : "") + q.change_pct + "%</div></div>" +
        '<div class="quote-stats"><div><span>点差</span><b>' + q.spread + '</b></div><div><span>日内高</span><b>' + F.price(q.day_high, d) + '</b></div><div><span>日内低</span><b>' + F.price(q.day_low, d) + '</b></div><div><span>时段</span><b>' + F.esc(q.session) + "</b></div></div>" +
      "</div>" +
      '<div class="market-layout">' +
        card('<div class="market-title">' + q.symbol + " · " + QT.state.tf + ' <span class="muted small">' + (QT.state.candles ? QT.state.candles.meta.source : "loading") + "</span></div>",
          '<div class="chart-toolbar">' + tfs + '<span class="spacer"></span>' + inds + "</div>" +
          '<div class="chart-legend">' + legend + "</div>" +
          (QT.state.candles ? '<svg id="marketChart" class="chart"></svg>' : '<div class="chart-skeleton">正在加载 K 线与指标…</div>'),
          '<a class="link" href="#/trade">用此品种下单 →</a>', "col-9") +
        '<div class="col-3 market-side">' +
          card("自选品种", '<div class="table-wrap"><table class="table watch"><thead><tr><th>品种</th><th>Bid</th><th>涨跌</th></tr></thead><tbody>' + watch + "</tbody></table></div>") +
          card("执行提示", '<div class="info-list">' +
            '<div><span>Tick 年龄</span><b class="ok-text">' + s.connectivity.tick_age_s + " s</b></div>" +
            '<div><span>下单延迟</span><b>' + s.connectivity.order_latency_p50 + " / " + s.connectivity.order_latency_p99 + " ms</b></div>" +
            '<div><span>点差 / 均值</span><b>' + q.spread + " / " + (q.spread / 1.4).toFixed(3) + "</b></div>" +
            '<div><span>新闻窗口</span><b class="' + (countdown.minutes <= 15 ? "neg" : "warn-text") + '">' + F.esc(nfp) + " UTC · " + (countdown.minutes <= 15 ? "窗口内 " : "T-") + countdown.text + "</b></div>" +
          "</div>") +
        "</div>" +
      "</div>";
  }

  // ------------------------------------------------------------------ account
  function account(s) {
    const a = s.account;
    const sync = s.account_sync || {
      ok: true, source: "pending", checked_at: null, interval_s: 5, tolerance_pct: 1,
      drift_pct: 0, fields: {}, broker: {}
    };
    const syncFields = sync.fields || {};
    const drift = key => syncFields[key] ? syncFields[key].drift_pct : 0;
    const exposure = Object.keys(s.quotes).map(sym => {
      const p = s.positions.filter(x => x.symbol === sym).reduce((sum, x) => sum + x.entry * (s.quotes[sym].contract_size || 100000) * x.qty, 0);
      const pct = a.equity ? p / a.equity * 100 : 0;
      return { sym, pct, notional: p };
    });
    const max = Math.max.apply(null, exposure.map(x => x.pct).concat([1]));
    const matrix = [
      [1.00, 0.72, 0.61, 0.55],
      [0.72, 1.00, 0.58, 0.49],
      [0.61, 0.58, 1.00, 0.66],
      [0.55, 0.49, 0.66, 1.00]
    ];
    const syms = Object.keys(s.quotes);
    return '<div class="kpi-grid">' +
        kpi("账户净值", F.money(a.equity), "余额 " + F.money(a.balance)) +
        kpi("可用保证金", F.money(a.free_margin), "已用 " + F.money(a.margin_used)) +
        kpi("保证金水平", F.pct(a.margin_level, 0), "强平线 100%", a.margin_level < 200 ? "warn" : "good") +
        kpi("有效杠杆", a.effective_leverage.toFixed(2) + "×", "上限 " + s.risk.limits.max_leverage + "×") +
      "</div>" +
      card("账户与保证金同步",
        '<div class="info-list two">' +
          '<div><span>同步结果</span><b class="' + (sync.ok ? "pos" : "neg") + '">' + (sync.ok ? "一致" : "偏差超限") + "</b></div>" +
          '<div><span>数据源</span><b>' + F.esc(sync.source || "—") + "</b></div>" +
          '<div><span>最近同步</span><b>' + (sync.checked_at ? F.ts(sync.checked_at) : "—") + "</b></div>" +
          '<div><span>刷新间隔 / 容差</span><b>' + F.esc(sync.interval_s) + " s / " + F.pct(sync.tolerance_pct, 1) + "</b></div>" +
          '<div><span>最大偏差</span><b class="' + (sync.drift_pct > 1 ? "neg" : "pos") + '">' + F.pct(sync.drift_pct) + "</b></div>" +
          '<div><span>经纪商持仓</span><b>' + F.esc(sync.broker && sync.broker.open_positions != null ? sync.broker.open_positions : "—") + "</b></div>" +
          '<div><span>净值偏差</span><b>' + F.pct(drift("equity")) + "</b></div>" +
          '<div><span>保证金偏差</span><b>' + F.pct(drift("margin_used")) + "</b></div>" +
        "</div>" +
        '<div class="security-actions"><button class="btn tiny ghost" data-action="account-sync" ' + (QT.auth.canTrade() ? "" : "disabled") + ' title="' + (QT.auth.canTrade() ? "立即向经纪商同步账户与保证金" : "需要登录并解锁交易") + '">立即同步</button></div>',
        sync.ok ? '<span class="badge ok">≤ ' + F.pct(sync.tolerance_pct, 1) + "</span>" : '<span class="badge danger">暂停下单</span>') +
      card("持仓（" + s.positions.length + "）", positionsTable(s.positions, false), '<button class="btn tiny danger-ghost" data-action="flatten-all">一键全平</button>') +
      '<div class="grid-12">' +
        card("品种敞口", '<div class="exposure">' + exposure.map(x =>
          '<div class="exposure-row"><span>' + x.sym + "</span><div class=\"bar\"><i style=\"width:" + (x.pct / max * 100).toFixed(1) + "%\"></i></div><b>" + F.pct(x.pct) + "</b></div>"
        ).join("") + "</div>", "", "col-6") +
        card("相关性矩阵", '<div class="corr">' +
          '<div class="corr-row head"><span></span>' + syms.map(x => "<b>" + x.slice(0, 3) + "</b>").join("") + "</div>" +
          matrix.map((row, i) => '<div class="corr-row"><b>' + syms[i] + "</b>" + row.map(v => '<span class="corr-cell" style="background:rgba(90,169,255,' + (v * 0.35).toFixed(2) + ')">' + v.toFixed(2) + "</span>").join("") + "</div>").join("") +
        "</div>", "", "col-6") +
      "</div>" +
      card("账户明细", '<div class="info-list two">' +
        '<div><span>经纪商</span><b>' + F.esc(a.broker) + "</b></div>" +
        '<div><span>账户</span><b>' + F.esc(a.id) + "</b></div>" +
        '<div><span>模式</span><b class="warn-text">' + F.esc(a.mode) + " 模拟</b></div>" +
        '<div><span>币种</span><b>' + F.esc(a.currency) + "</b></div>" +
        '<div><span>杠杆</span><b>1:' + a.leverage + "</b></div>" +
        '<div><span>峰值净值</span><b>' + F.money(a.peak_equity) + "</b></div>" +
        '<div><span>浮动盈亏</span><b class="' + F.cls(a.floating_pnl) + '">' + F.money(a.floating_pnl, true) + "</b></div>" +
        '<div><span>回撤</span><b class="' + (a.drawdown_pct > 10 ? "neg" : "pos") + '">' + F.pct(a.drawdown_pct) + "</b></div>" +
      "</div>");
  }

  // ------------------------------------------------------------------ trade
  function previewPanel(p) {
    if (!p) {
      return '<div class="preview-empty"><div class="preview-icon">⌁</div><b>先预览，再提交</b><p>填写品种、方向、手数与止损，点击“预览校验”。系统会检查保证金、单笔风险、风险桶与数据新鲜度。</p></div>';
    }
    const checks = (p.checks || []).map(c => {
      const icon = c.level === "pass" ? "✓" : c.level === "warn" ? "!" : "×";
      return '<div class="check-row ' + c.level + '"><span class="check-icon">' + icon + "</span><span>" + F.esc(c.message) + "</span></div>";
    }).join("");
    return '<div class="preview-result ' + (p.ok ? "ok" : "bad") + '">' +
        '<div class="preview-banner">' + (p.ok ? "✓ 风控预检通过" : "× " + F.esc(p.message)) + "</div>" +
        '<div class="preview-grid">' +
          '<div><span>入场价</span><b>' + F.price(p.entry, F.priceDigits(p.symbol)) + "</b></div>" +
          '<div><span>保证金</span><b>' + F.money(p.margin) + "</b></div>" +
          '<div><span>风险金额</span><b>' + F.money(p.risk_amount) + "</b></div>" +
          '<div><span>风险占比</span><b class="' + (p.risk_pct > 0.5 ? "neg" : "pos") + '">' + F.pct(p.risk_pct) + "</b></div>" +
          '<div><span>建议手数</span><b>' + F.num(p.suggested_lots, 2) + "</b></div>" +
          '<div><span>R : R</span><b>' + p.rr.toFixed(2) + "</b></div>" +
          '<div><span>名义敞口</span><b>' + F.money(p.notional) + "</b></div>" +
        "</div>" +
        '<div class="checks">' + checks + "</div>" +
      "</div>";
  }

  function trade(s) {
    const t = QT.state.ticket;
    const canTrade = QT.auth.canTrade();
    const syms = Object.keys(s.quotes).map(sym => '<option value="' + sym + '" ' + (t.symbol === sym ? "selected" : "") + ">" + sym + " · " + s.quotes[sym].name + "</option>").join("");
    const p = QT.state.lastPreview;
    return (canTrade ? "" : '<div class="readonly-banner"><b>只读模式</b><span>可预览风险；提交订单、平仓与策略干预需要登录并解锁交易模式。</span><button class="btn tiny primary" data-action="show-auth">登录并解锁</button></div>') +
      '<div class="trade-layout">' +
      '<div class="trade-ticket">' +
        card("手动下单 " + (canTrade ? '<span class="badge ok">交易已解锁</span>' : '<span class="badge warn">只读</span>'),
          '<div class="side-toggle">' +
            '<button type="button" class="side-btn buy ' + (t.side === "buy" ? "active" : "") + '" data-action="set-side" data-side="buy">BUY 买入</button>' +
            '<button type="button" class="side-btn sell ' + (t.side === "sell" ? "active" : "") + '" data-action="set-side" data-side="sell">SELL 卖出</button>' +
          "</div>" +
          '<form id="ticketForm" class="form-grid" autocomplete="off">' +
            '<label class="field span-2"><span>品种</span><select data-ticket="symbol" name="symbol">' + syms + "</select></label>" +
            '<label class="field"><span>手数</span><input data-ticket="qty" name="qty" type="number" step="0.01" min="0.01" value="' + t.qty + '"></label>' +
            '<label class="field"><span>订单类型</span><select data-ticket="type" name="type"><option value="market" ' + (t.type === "market" ? "selected" : "") + ">市价 Market</option><option value=\"limit\" " + (t.type === "limit" ? "selected" : "") + ">限价 Limit</option></select></label>" +
            '<label class="field ' + (t.type === "market" ? "disabled" : "") + '"><span>限价</span><input data-ticket="price" name="price" type="number" step="0.00001" value="' + F.esc(t.price) + '" placeholder="限价单必填" ' + (t.type === "market" ? "disabled" : "") + "></label>" +
            '<label class="field"><span>止损 SL *</span><input data-ticket="sl" name="sl" type="number" step="0.00001" value="' + F.esc(t.sl) + '"></label>' +
            '<label class="field"><span>止盈 TP</span><input data-ticket="tp" name="tp" type="number" step="0.00001" value="' + F.esc(t.tp) + '"></label>' +
            '<label class="field"><span>滑点容差</span><input data-ticket="deviation" name="deviation" type="number" step="0.01" value="' + t.deviation + '"></label>' +
          "</form>" +
          '<div class="ticket-actions">' +
            '<button class="btn ghost" data-action="preview-order" ' + (QT.state.previewing ? "disabled" : "") + ">" + (QT.state.previewing ? "校验中…" : "预览校验") + "</button>" +
            '<button class="btn primary" data-action="submit-order" ' + (!canTrade || !p || !p.ok || QT.state.submitting ? "disabled" : "") + ' title="' + (canTrade ? "提交订单" : "请先登录并解锁交易") + '">' + (QT.state.submitting ? "提交中…" : canTrade ? "提交订单" : "需解锁") + "</button>" +
          "</div>" +
          '<p class="hint">手动订单与策略订单走同一条风控、OMS、幂等与审计链路。当前为 SIM 模拟环境。</p>',
          "", "ticket-card") +
      "</div>" +
      '<div class="trade-preview">' + card("风险预览", previewPanel(p), p && p.ok ? '<span class="badge ok">可提交</span>' : '<span class="badge muted">待校验</span>') + "</div>" +
      "</div>" +
      card("订单簿", orderTable(s.orders), '<button class="btn tiny danger-ghost" data-action="flatten-all">一键全平</button>') +
      '<div class="note">当前只读/交易模式为演示：提交后立即在模拟账户生成持仓与审计记录。真实接入前必须完成 T9A.2（认证/权限）与 T9A.9（下单安全链路）的剩余验收。</div>';
  }

  // ------------------------------------------------------------------ strategies
  function strategies(s) {
    const cards = s.strategies.map(st => {
      const tone = statusTone(st.status);
      const actions = st.status === "running"
        ? '<button class="btn tiny ghost" data-action="strategy" data-id="' + st.id + '" data-op="pause">暂停</button><button class="btn tiny ghost" data-action="strategy" data-id="' + st.id + '" data-op="stop">停止</button>'
        : st.status === "stopped"
          ? '<button class="btn tiny primary" data-action="strategy" data-id="' + st.id + '" data-op="start">启动</button>'
          : '<button class="btn tiny primary" data-action="strategy" data-id="' + st.id + '" data-op="start">启动</button><button class="btn tiny ghost" data-action="strategy" data-id="' + st.id + '" data-op="stop">停止</button>';
      return '<div class="strategy-card">' +
        '<div class="strategy-card-head">' + dot(tone) + "<h4>" + F.esc(st.id + " " + st.name) + "</h4>" + badge(statusLabel(st.status), tone) + "</div>" +
        '<div class="strategy-pnl ' + F.cls(st.pnl) + '">' + F.money(st.pnl, true) + '<span class="muted small">今日 PnL</span></div>' +
        '<div class="strategy-stats">' +
          "<div><span>持仓</span><b>" + st.positions + "</b></div>" +
          "<div><span>胜率</span><b>" + F.pct(st.win_rate, 1) + "</b></div>" +
          "<div><span>交易</span><b>" + st.trades + "</b></div>" +
          "<div><span>相关性</span><b>" + st.correlation.toFixed(2) + "</b></div>" +
        "</div>" +
        '<div class="strategy-note">' + F.esc(st.note) + "</div>" +
        '<div class="strategy-signal"><span>最近信号</span><b>' + F.esc(st.last_signal) + "</b></div>" +
        '<div class="strategy-params">参数 ' + F.esc(st.params_version) + " · 状态 2s 刷新</div>" +
        '<div class="strategy-actions">' + actions + '<button class="btn tiny danger-ghost" data-action="strategy" data-id="' + st.id + '" data-op="flatten">平仓</button></div>' +
      "</div>";
    }).join("");
    const logs = s.audit.filter(a => a.action.indexOf("STRATEGY") === 0 || a.action === "KILL_SWITCH").slice(0, 10);
    return '<div class="strategy-grid">' + cards + "</div>" +
      card("策略操作日志", logs.length ? '<div class="timeline">' + logs.map(a => '<div class="timeline-item"><span class="mono small">' + F.ts(a.ts) + '</span><b>' + F.esc(a.action) + "</b><span>" + F.esc(a.detail) + "</span></div>").join("") + "</div>" : empty("暂无策略操作记录。"), "") +
      '<div class="note"><b>策略干预规则：</b>暂停只停止新信号，不自动平仓；停止会阻止后续运行；平仓会以市价平掉该策略名下持仓。所有动作都会写入审计日志。</div>';
  }

  // ------------------------------------------------------------------ risk
  function risk(s) {
    const r = s.risk, a = s.account;
    const lim = r.limits, u = r.usage;
    const approvals = s.approvals || [];
    const pending = approvals.find(x => x.status === "PENDING" && x.action === "KILL_SWITCH");
    const canApprove = QT.auth.canApprove();
    const myPending = !!(pending && QT.state.auth.user && pending.requested_by !== QT.state.auth.user);
    const approvalStatus = { PENDING: ["待复核", "warn"], EXECUTED: ["已执行", "ok"], REJECTED: ["已驳回", "danger"], EXPIRED: ["已过期", "muted"] };
    const actionLabel = { KILL_SWITCH: "Kill Switch", FLATTEN_ALL: "一键全平" };
    const killButton = r.kill_switch
      ? '<button class="btn danger" disabled>Kill Switch 已触发</button>'
      : pending && canApprove && myPending
        ? '<button class="btn danger" data-action="approval-approve" data-id="' + F.esc(pending.id) + '">复核并执行</button>'
        : pending
          ? '<button class="btn danger" disabled title="等待第二人复核">等待复核 · ' + F.esc(pending.requested_by) + '</button>'
          : '<button class="btn danger" data-action="kill-switch" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "提交复核申请" : "需要 risk 角色") + '">' + (QT.auth.canRisk() ? "申请 Kill Switch（需复核）" : "需 risk 申请 + approver 复核") + '</button>';
    const approvalRows = approvals.length
      ? approvals.map(x => {
          const st = approvalStatus[x.status] || [x.status, "muted"];
          const canReview = x.status === "PENDING" && canApprove && QT.state.auth.user && x.requested_by !== QT.state.auth.user;
          return "<tr><td class=\"small mono\">" + F.ts(x.requested_at) + "</td><td><b>" + F.esc(actionLabel[x.action] || x.action) + "</b><br><span class=\"small muted\">" + F.esc(x.reason || "—") + "</span></td><td>" + badge(st[0], st[1]) + "</td><td class=\"small\">" + F.esc(x.requested_by) + "</td><td class=\"small\">" + F.esc(x.decided_by || "—") + "</td><td class=\"small\">" + (x.result && x.result.closed != null ? "平仓 " + x.result.closed + " 笔" : "—") + "</td><td>" +
            (canReview ? '<button class="btn tiny danger-ghost" data-action="approval-approve" data-id="' + F.esc(x.id) + '">通过</button><button class="btn tiny ghost" data-action="approval-reject" data-id="' + F.esc(x.id) + '">驳回</button>' : x.status === "PENDING" ? '<span class="small muted">等待他人复核</span>' : "") +
            "</td></tr>";
        }).join("")
      : '<tr><td colspan="7" class="empty">暂无复核记录</td></tr>';
    return '<div class="kpi-grid">' +
        kpi("风险占用", F.pct(u.risk_used_pct, 0), "综合日亏/保证金/回撤/风险桶", u.risk_used_pct > 70 ? "warn" : "good") +
        kpi("风险桶", F.pct(u.risk_bucket_pct), "上限 " + F.pct(lim.correlation_bucket_pct)) +
        kpi("保证金占用", F.pct(u.margin_used_pct), "可用 " + F.money(a.free_margin)) +
        kpi("回撤", F.pct(a.drawdown_pct), "上限 " + F.pct(lim.max_drawdown_pct), a.drawdown_pct > 10 ? "warn" : "good") +
      "</div>" +
      '<div class="grid-12">' +
        card("限额使用", '<div class="gauges">' +
          gauge("日亏损", u.daily_loss_used_pct, F.pct(u.daily_loss_used_pct / 100 * lim.max_daily_loss_pct) + " / " + F.pct(lim.max_daily_loss_pct)) +
          gauge("周亏损", u.weekly_loss_used_pct, F.pct(u.weekly_loss_used_pct / 100 * lim.max_weekly_loss_pct) + " / " + F.pct(lim.max_weekly_loss_pct)) +
          gauge("月亏损", u.monthly_loss_used_pct, F.pct(u.monthly_loss_used_pct / 100 * lim.max_monthly_loss_pct) + " / " + F.pct(lim.max_monthly_loss_pct)) +
          gauge("回撤", u.drawdown_used_pct, F.pct(a.drawdown_pct) + " / " + F.pct(lim.max_drawdown_pct)) +
          gauge("风险桶", u.risk_bucket_pct / lim.correlation_bucket_pct * 100, F.pct(u.risk_bucket_pct) + " / " + F.pct(lim.correlation_bucket_pct)) +
          gauge("保证金", u.margin_used_pct, F.pct(u.margin_used_pct)) +
        "</div>", "", "col-7") +
        card("Kill Switch · 双人复核", '<div class="kill-card ' + (r.kill_switch ? "active" : "") + '">' +
          '<div class="kill-status">' + (r.kill_switch ? "已触发 · 策略停止 · 持仓已清空" : "未触发") + "</div>" +
          '<p>触发后立即停止所有策略、平掉全部持仓、写入 P0 告警与风险事件。</p>' +
          '<div class="note" style="margin:8px 0">流程：risk 提交申请 → 第二人（approver / 已解锁 risk）输入 TOTP 与 APPROVE 复核 → 执行。申请人不能复核自己的请求。</div>' +
          killButton +
          (r.kill_switch ? '<button class="btn ghost" data-action="reset-demo">重置演示数据</button>' : "") +
        "</div>", "", "col-5") +
      "</div>" +
      card("相关性风险桶", '<div class="table-wrap"><table class="table"><thead><tr><th>风险桶</th><th>品种</th><th>已用 / 上限</th><th>使用率</th></tr></thead><tbody>' +
        r.buckets.map(b => "<tr><td><b>" + F.esc(b.name) + "</b></td><td>" + b.instruments.join(" · ") + '</td><td class="num">' + F.pct(b.used_pct) + " / " + F.pct(b.limit_pct) + '</td><td><div class="bar"><i style="width:' + Math.min(100, b.used_pct / b.limit_pct * 100).toFixed(1) + '%"></i></div></td></tr>').join("") +
      "</tbody></table></div>") +
      '<div class="grid-12">' +
        card("硬性限额", '<div class="info-list two">' +
          '<div><span>单笔风险预算</span><b>' + F.pct(lim.per_trade_risk_pct) + "</b></div>" +
          '<div><span>单笔硬上限</span><b>' + F.pct(lim.hard_trade_risk_pct) + "</b></div>" +
          '<div><span>最大持仓数</span><b>' + lim.max_open_positions + "</b></div>" +
          '<div><span>有效杠杆上限</span><b>' + lim.max_leverage + "×</b></div>" +
          '<div><span>新闻窗口</span><b>±' + lim.news_window_minutes + " 分钟</b></div>" +
          '<div><span>数据陈旧阈值</span><b>' + lim.stale_tick_seconds + " 秒</b></div>" +
        "</div>", "", "col-5") +
        card("风险事件", '<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>规则</th><th>决策</th><th>说明</th></tr></thead><tbody>' +
          s.risk_events.map(e => "<tr><td class=\"small\">" + F.ts(e.ts) + "</td><td>" + F.esc(e.rule) + "</td><td>" + badge(e.decision, e.decision === "pass" ? "ok" : e.decision === "warn" ? "warn" : "danger") + "</td><td class=\"small\">" + F.esc(e.detail) + "</td></tr>").join("") +
        "</tbody></table></div>", "", "col-7") +
      "</div>" +
      '<div class="grid-12">' +
        card("风控审计日志", '<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>品种/方向</th><th>结果</th><th>原因</th><th></th></tr></thead><tbody>' +
          ((s.risk_decisions && s.risk_decisions.recent) || []).slice(0, 8).map(item =>
            "<tr><td class=\"small mono\">" + F.ts(item.ts) + "</td><td>" + F.esc(item.symbol) + " " + F.esc(item.side) + "</td><td>" + badge(item.ok ? "通过" : "拒绝", item.ok ? "ok" : "danger") + "</td><td class=\"small\">" + F.esc(item.decision) + "</td><td><button class=\"btn tiny ghost\" data-action=\"risk-replay\" data-id=\"" + F.esc(item.id) + "\" " + (QT.auth.canRisk() ? "" : "disabled") + ">回放</button></td></tr>"
          ).join("") + "</tbody></table></div>", "", "col-7") +
        card("风控演练", '<div class="table-wrap"><table class="table"><thead><tr><th>场景</th><th>结果</th><th></th></tr></thead><tbody>' +
          ((s.risk_drills && s.risk_drills.items) || []).map(item =>
            "<tr><td><b>" + F.esc(item.title) + "</b><br><span class=\"small muted\">" + F.esc(item.runbook || "—") + "</span></td><td>" + ((s.risk_drills.recent || []).some(d => d.scenario === item.id && d.ok) ? badge("已演练", "ok") : badge("待演练", "muted")) + "</td><td><button class=\"btn tiny ghost\" data-action=\"risk-drill-run\" data-id=\"" + F.esc(item.id) + "\" " + (QT.auth.canRisk() ? "" : "disabled") + ">演练</button></td></tr>"
          ).join("") + "</tbody></table></div>", "", "col-5") +
      "</div>" +
      card("账户级熔断",
        (function () {
          const b = s.risk_breakers || { active: false, reasons: [], checks: {}, metrics: {} };
          const rows = [
            ["日亏损", b.metrics && b.metrics.daily_loss_pct, lim.max_daily_loss_pct],
            ["周亏损", b.metrics && b.metrics.weekly_loss_pct, lim.max_weekly_loss_pct],
            ["月亏损", b.metrics && b.metrics.monthly_loss_pct, lim.max_monthly_loss_pct],
            ["回撤", b.metrics && b.metrics.drawdown_pct, lim.max_drawdown_pct],
            ["连续亏损", b.metrics && b.metrics.consecutive_losses, s.risk.limits.max_consecutive_losses]
          ];
          return '<div class="info-list two">' +
            '<div><span>状态</span><b class="' + (b.active ? "neg" : "pos") + '">' + (b.active ? "已触发 · 禁止开仓" : "正常") + "</b></div>" +
            '<div><span>原因</span><b class="small">' + F.esc((b.reasons || []).join("；") || "—") + "</b></div>" +
            rows.map(row => '<div><span>' + F.esc(row[0]) + '</span><b class="' + (Number(row[1]) > Number(row[2]) ? "neg" : "pos") + '">' + F.esc(row[1] == null ? "—" : row[1]) + " / 上限 " + F.esc(row[2]) + "</b></div>").join("") +
          "</div>" +
          '<div class="security-actions"><button class="btn tiny ghost" data-action="risk-breaker-reset" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "人工复位熔断" : "需要 risk 角色") + '">复位熔断</button></div>';
        })(),
        s.risk_breakers && s.risk_breakers.active ? '<span class="badge danger">阻断</span>' : '<span class="badge ok">正常</span>') +
      card("复核记录（双人复核）", '<div class="table-wrap"><table class="table"><thead><tr><th>申请时间</th><th>操作 / 原因</th><th>状态</th><th>申请人</th><th>复核人</th><th>结果</th><th>操作</th></tr></thead><tbody>' + approvalRows + "</tbody></table></div>", "");
  }

  // ------------------------------------------------------------------ connectivity
  function connectivity(s) {
    const c = s.connectivity;
    const ex = (s.execution && s.execution.today) || {
      orders_submitted: 0, orders_filled: 0, orders_rejected: 0, fills: 0,
      avg_slippage_pips: 0, p50_latency_ms: 0, p95_latency_ms: 0,
      reject_rate_pct: 0, fill_rate_pct: 0, alerts: 0
    };
    return '<div class="conn-kpis">' +
        kpi("MT5 网关", c.gateway === "online" ? "在线" : "降级", "心跳 " + c.heartbeat_ms + " ms", c.gateway === "online" ? "good" : "warn") +
        kpi("Tick 年龄", c.tick_age_s + " s", "阈值 " + s.risk.limits.stale_tick_seconds + " s", c.tick_age_s < 2 ? "good" : "warn") +
        kpi("下单延迟", c.order_latency_p50 + " / " + c.order_latency_p99 + " ms", "P50 / P99") +
        kpi("拒单率", c.reject_rate_pct + "%", "滑点 " + c.slippage_pips + " pips", c.reject_rate_pct < 1 ? "good" : "warn") +
      "</div>" +
      card("执行质量（今日）",
        '<div class="info-list two">' +
          '<div><span>订单 / 成交</span><b>' + F.esc(ex.orders_submitted) + " / " + F.esc(ex.orders_filled) + "</b></div>" +
          '<div><span>成交率</span><b class="' + (ex.fill_rate_pct >= 80 ? "pos" : "warn-text") + '">' + F.pct(ex.fill_rate_pct) + "</b></div>" +
          '<div><span>拒单率</span><b class="' + (ex.reject_rate_pct <= 2 ? "pos" : "neg") + '">' + F.pct(ex.reject_rate_pct) + "</b></div>" +
          '<div><span>平均滑点</span><b>' + F.esc(ex.avg_slippage_pips) + " pips</b></div>" +
          '<div><span>延迟 P50 / P95</span><b>' + F.esc(ex.p50_latency_ms) + " / " + F.esc(ex.p95_latency_ms) + " ms</b></div>" +
          '<div><span>质量告警</span><b class="' + (ex.alerts ? "neg" : "pos") + '">' + (ex.alerts ? "已触发" : "正常") + "</b></div>" +
        "</div>",
        ex.alerts ? '<span class="badge danger">异常</span>' : '<span class="badge ok">正常</span>') +
      card("实时通讯指标", connChips(c), "") +
      '<div class="grid-12">' +
        card("延迟分布", '<div class="latency-bars">' +
          '<div class="lat-row"><span>WebSocket</span><div class="bar"><i style="width:' + Math.min(100, c.ws_latency_ms / 2).toFixed(1) + '%"></i></div><b>' + c.ws_latency_ms + " ms</b></div>" +
          '<div class="lat-row"><span>下单 P50</span><div class="bar"><i style="width:' + Math.min(100, c.order_latency_p50 / 3).toFixed(1) + '%"></i></div><b>' + c.order_latency_p50 + " ms</b></div>" +
          '<div class="lat-row"><span>下单 P99</span><div class="bar warn"><i style="width:' + Math.min(100, c.order_latency_p99 / 4).toFixed(1) + '%"></i></div><b>' + c.order_latency_p99 + " ms</b></div>" +
          '<div class="lat-row"><span>心跳</span><div class="bar"><i style="width:' + Math.min(100, c.heartbeat_ms / 1).toFixed(1) + '%"></i></div><b>' + c.heartbeat_ms + " ms</b></div>" +
        "</div>", "", "col-6") +
        card("连接事件", '<div class="timeline">' + c.events.map(e => '<div class="timeline-item"><span class="dot ' + (e.level === "ok" ? "ok" : "warn") + '"></span><span class="mono small">' + F.ts(e.ts) + "</span><span>" + F.esc(e.message) + "</span></div>").join("") + "</div>", "", "col-6") +
      "</div>" +
      '<div class="note"><b>数据来源：</b>当前为 Mock Market + BFF 内存状态。接入真实 MT5 后，心跳、Tick 年龄、延迟、拒单与滑点将由网关与 OMS 实时上报，阈值告警写入 P0/P1 通道。</div>';
  }

  // ------------------------------------------------------------------ logs
  function logs(s) {
    const f = QT.state.logsFilter;
    const data = QT.state.auditData;
    const rows = data.items || [];
    const total = data.total || 0;
    const pending = data.loading || !data.loaded;
    const start = total ? data.offset + 1 : 0;
    const end = Math.min(data.offset + data.limit, total);
    const actions = ["all", "ORDER", "POSITION", "STRATEGY", "KILL", "ALERT", "APPROVAL", "DEMO", "SESSION"];
    const options = actions.map(x => '<option value="' + x + '" ' + (f.action === x ? "selected" : "") + ">" + (x === "all" ? "全部动作" : x) + "</option>").join("");
    const table = pending && !rows.length
      ? '<div class="empty">正在加载审计事件…</div>'
      : rows.length
        ? '<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>动作</th><th>实体</th><th>操作者</th><th>详情</th><th>请求 ID</th><th></th></tr></thead><tbody>' +
          rows.map(a => "<tr><td class=\"small mono\">" + F.ts(a.ts) + "</td><td>" + badge(a.action, a.action.indexOf("KILL") >= 0 ? "danger" : a.action.indexOf("ORDER") === 0 ? "warn" : "muted") + "</td><td>" + F.esc(a.entity) + "</td><td class=\"small\">" + F.esc(a.actor) + '<br><span class="mono tiny muted">' + F.esc(a.ip || "—") + "</span></td><td class=\"small\">" + F.esc(a.detail) + "</td><td class=\"mono tiny\">" + F.esc(a.request_id) + '</td><td><button class="btn tiny ghost" data-action="audit-detail" data-id="' + F.esc(a.id) + '">详情</button></td></tr>').join("") +
          "</tbody></table></div>"
        : empty("没有匹配的日志。");
    const pager = '<div class="pager"><span>' + (pending ? "加载中…" : "第 " + start + "–" + end + " / " + total + " 条") + "</span>" +
      '<div class="pager-actions">' +
        '<button class="btn tiny ghost" data-action="audit-prev" ' + (data.offset <= 0 || pending ? "disabled" : "") + ">上一页</button>" +
        '<button class="btn tiny ghost" data-action="audit-next" ' + (data.offset + data.limit >= total || pending ? "disabled" : "") + ">下一页</button>" +
      "</div></div>";
    const ledger = QT.state.ledgerData;
    const summary = ledger.summary;
    const counts = summary && summary.counts ? summary.counts : null;
    const ledgerVerify = ledger.verify;
    const ledgerBadge = !ledgerVerify
      ? '<span class="badge muted">账本未核对</span>'
      : ledgerVerify.ok
        ? '<span class="badge ok">账本一致</span>'
        : '<span class="badge danger">账本不一致</span>';
    const fillRows = (ledger.fills || []).map(f =>
      "<tr><td class=\"small mono\">" + F.ts(f.ts) + "</td><td>" + badge(f.kind, f.kind === "OPEN" ? "ok" : "warn") + "</td><td>" + F.esc(f.symbol) + "</td><td>" + F.esc(f.side) + "</td><td>" + F.num(f.qty, 2) + "</td><td class=\"mono\">" + F.num(f.price) + "</td><td class=\"mono " + (Number(f.realized) >= 0 ? "pos" : "neg") + "\">" + F.money(f.realized) + "</td><td class=\"mono tiny\">" + F.esc(f.order_id || "—") + "</td></tr>"
    ).join("");
    const fillsTable = fillRows
      ? '<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>类型</th><th>品种</th><th>方向</th><th>手数</th><th>价格</th><th>实现盈亏</th><th>订单</th></tr></thead><tbody>' + fillRows + "</tbody></table></div>"
      : '<div class="empty">暂无成交记录；下单或平仓后会写入规范化账本。</div>';
    const ledgerCard = card("交易账本（规范化表） " + ledgerBadge,
      '<div class="storage-grid">' +
        '<div class="storage-item"><span>订单</span><b>' + (counts ? counts.orders : "—") + "</b></div>" +
        '<div class="storage-item"><span>成交</span><b>' + (counts ? counts.fills : "—") + (summary ? " · 实现 " + F.money(summary.fills.realized) : "") + "</b></div>" +
        '<div class="storage-item"><span>持仓</span><b>' + (summary ? summary.positions.open + " open / " + summary.positions.total + " total" : "—") + "</b></div>" +
        '<div class="storage-item"><span>订单事件</span><b>' + (counts ? counts.order_events : "—") + "</b></div>" +
      "</div>" +
      '<div class="filterbar"><span class="hint">orders / order_events / fills / positions 独立表，逐笔落库并与快照对账。</span>' +
        '<button class="btn tiny ghost" data-action="ledger-refresh">刷新账本</button>' +
        '<button class="btn tiny ghost" data-action="ledger-verify">核对账本</button>' +
      "</div>" + fillsTable,
      '<span class="badge ok">SQLite</span>');
    const bottomCards = '<div class="grid-12">' +
        card("告警", alertList(s.alerts, 10), "", "col-7") +
        card("日志说明", '<div class="info-list">' +
          "<div><span>数据源</span><b>SQLite 追加式审计</b></div>" +
          "<div><span>记录上下文</span><b>actor / IP / request_id / before / after</b></div>" +
          "<div><span>防篡改</span><b>HMAC-SHA256 哈希链（逐条前序校验）</b></div>" +
          "<div><span>分页</span><b>25 条 / 页 · 最多查询 500 条</b></div>" +
          "<div><span>回放</span><b>按实体/动作查看 before → after 时间线</b></div>" +
          "<div><span>导出</span><b>CSV（最多 5000 条，含哈希）</b></div>" +
        "</div>", "", "col-5") +
      "</div>";

    const integrity = QT.state.auditIntegrity;
    const integrityBadge = !integrity
      ? '<span class="badge muted">链未校验</span>'
      : integrity.ok
        ? '<span class="badge ok">链完整</span>'
        : '<span class="badge danger">链损坏</span>';
    const archives = QT.state.archiveData.items || [];
    const archiveRows = archives.length
      ? archives.map(a => "<tr><td class=\"mono\">" + F.esc(a.date) + "</td><td>" + F.esc(a.count) + "</td><td class=\"mono small\">" + F.esc(a.first_seq) + " → " + F.esc(a.last_seq) + "</td><td class=\"mono tiny\" title=\"" + F.esc(a.sha256) + "\">" + F.esc(String(a.sha256 || "").slice(0, 16)) + "…</td><td class=\"small\">" + F.esc(a.generated_by || "—") + "</td><td><button class=\"btn tiny ghost\" data-action=\"archive-verify\" data-day=\"" + F.esc(a.date) + "\">校验</button></td></tr>").join("")
      : '<tr><td colspan="6" class="empty">暂无归档；risk 可归档昨日审计。</td></tr>';
    const archiveCard = card("审计归档（每日 JSONL）",
      '<div class="filterbar"><span class="hint">JSONL + SHA-256 + HMAC manifest；归档后可按日期校验并下载。</span>' +
        '<button class="btn tiny ghost" data-action="archive-refresh">刷新</button>' +
        '<button class="btn tiny ghost" data-action="archive-audit" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "归档昨日审计" : "需要 risk 角色") + '">归档昨日</button>' +
      "</div>" +
      '<div class="table-wrap"><table class="table"><thead><tr><th>日期</th><th>事件数</th><th>seq 范围</th><th>SHA-256</th><th>归档人</th><th></th></tr></thead><tbody>' + archiveRows + "</tbody></table></div>",
      '<span class="badge ok">不可变文件</span>');
    const appLogs = QT.state.appLogs;
    const appItems = appLogs.items || [];
    const appLoading = appLogs.loading || !appLogs.loaded;
    const appRows = appLoading && !appItems.length
      ? '<tr><td colspan="6" class="empty">正在加载结构化日志…</td></tr>'
      : appItems.length
        ? appItems.map(l => "<tr><td class=\"small mono\">" + F.ts(l.ts) + "</td><td>" + badge(l.level, l.level === "error" ? "danger" : l.level === "warn" ? "warn" : "muted") + "</td><td class=\"mono small\">" + F.esc(l.event) + "</td><td class=\"small\">" + F.esc(l.message) + "</td><td class=\"mono tiny\">" + F.esc(l.request_id || "—") + "</td><td class=\"small\">" + F.esc(l.actor || "—") + "</td></tr>").join("")
        : '<tr><td colspan="6" class="empty">没有匹配的结构化日志。</td></tr>';
    const appLevels = ["all", "info", "warn", "error"];
    const appLevelOptions = appLevels.map(x => '<option value="' + x + '" ' + (appLogs.level === x ? "selected" : "") + ">" + (x === "all" ? "全部级别" : x) + "</option>").join("");
    const appPager = '<div class="pager"><span>' + (appLoading ? "加载中…" : "共 " + appLogs.total + " 条 · 第 " + (appLogs.total ? appLogs.offset + 1 : 0) + "–" + Math.min(appLogs.offset + appLogs.limit, appLogs.total) + " 条") + "</span>" +
      '<div class="pager-actions">' +
        '<button class="btn tiny ghost" data-action="app-logs-prev" ' + (appLogs.offset <= 0 || appLoading ? "disabled" : "") + ">上一页</button>" +
        '<button class="btn tiny ghost" data-action="app-logs-next" ' + (appLogs.offset + appLogs.limit >= appLogs.total || appLoading ? "disabled" : "") + ">下一页</button>" +
      "</div></div>";
    const schema = appLogs.schema;
    const appCard = card("结构化日志（JSONL） " + '<span class="badge ok">已脱敏</span>',
      '<div class="filterbar">' +
        '<input class="input" data-filter="app-log-q" placeholder="搜索事件 / 路径 / 订单号 / 请求 ID…" value="' + F.esc(appLogs.q) + '">' +
        '<select class="input" data-filter="app-log-level">' + appLevelOptions + "</select>" +
        '<button class="btn tiny ghost" data-action="app-logs-refresh">刷新</button>' +
      "</div>" +
      '<div class="hint">' + (schema ? "路径 " + F.esc(schema.path) + " · 保留 " + F.esc(schema.retention_days) + " 天 · 标签 " + F.esc((schema.loki && schema.loki.labels || []).join(" / ")) : "字段字典加载中…") + "</div>" +
      '<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>级别</th><th>事件</th><th>消息</th><th>请求 ID</th><th>操作者</th></tr></thead><tbody>' + appRows + "</tbody></table></div>" + appPager,
      '<span class="badge ok">Loki Ready</span>');
    const oms = QT.state.omsAudit.summary;
    const omsBadge = !oms
      ? '<span class="badge muted">未加载</span>'
      : oms.incomplete
        ? '<span class="badge danger">覆盖 ' + F.pct(oms.coverage_pct) + "</span>"
        : '<span class="badge ok">覆盖 ' + F.pct(oms.coverage_pct) + "</span>";
    const omsRows = oms && oms.items && oms.items.length
      ? oms.items.slice(0, 6).map(o =>
          "<tr><td class=\"mono small\">" + F.esc(o.id) + "</td><td><b>" + F.esc(o.symbol) + "</b> " + F.esc(o.side) + "</td><td>" + badge(o.status, o.status === "FILLED" ? "ok" : o.status === "NEW" ? "warn" : "muted") + "</td><td class=\"num\">" + F.esc(o.events) + "</td><td class=\"num\">" + F.esc(o.fills) + "</td><td class=\"num\">" + F.esc(o.audits) + "</td><td>" + (o.complete ? badge("完整", "ok") : badge("缺口 " + (o.missing || []).length, "danger")) + "</td><td><button class=\"btn tiny ghost\" data-action=\"order-replay\" data-id=\"" + F.esc(o.id) + "\">回放</button></td></tr>"
        ).join("")
      : '<tr><td colspan="8" class="empty">暂无订单；下单后可按订单完整回放。</td></tr>';
    const omsCard = card("OMS 审计回放 " + omsBadge,
      '<div class="storage-grid">' +
        '<div class="storage-item"><span>订单总数</span><b>' + (oms ? F.esc(oms.total) : "—") + "</b></div>" +
        '<div class="storage-item"><span>可完整回放</span><b class="pos">' + (oms ? F.esc(oms.replayable) : "—") + "</b></div>" +
        '<div class="storage-item"><span>存在缺口</span><b class="' + (oms && oms.incomplete ? "neg" : "pos") + '">' + (oms ? F.esc(oms.incomplete) : "—") + "</b></div>" +
        '<div class="storage-item"><span>审计哈希链</span><b class="' + (oms && oms.chain && oms.chain.ok ? "pos" : "warn-text") + '">' + (oms && oms.chain && oms.chain.ok ? "完整" : "待校验") + "</b></div>" +
      "</div>" +
      '<div class="filterbar"><span class="hint">逐单拼接 order_events / trade_fills / trade_positions / audit_events，校验事件-审计关联与哈希链。</span>' +
        '<button class="btn tiny ghost" data-action="oms-refresh">刷新 OMS</button>' +
      "</div>" +
      '<div class="table-wrap"><table class="table"><thead><tr><th>订单</th><th>品种/方向</th><th>状态</th><th>事件</th><th>成交</th><th>审计</th><th>回放</th><th></th></tr></thead><tbody>' + omsRows + "</tbody></table></div>",
      '<span class="badge ok">全链路</span>');
    const dispatch = s.alert_dispatch || {
      total: 0, escalations: 0, by_channel: {}, by_level: {}, recent: [],
      config: { channels: {}, routes: {}, escalation: {} }
    };
    const dispatchConfig = dispatch.config || {};
    const routes = dispatchConfig.routes || {};
    const channels = dispatchConfig.channels || {};
    const escalation = dispatchConfig.escalation || {};
    const routeRows = ["P0", "P1", "P2", "P3"].map(level =>
      "<tr><td>" + badge(level, level === "P0" ? "danger" : level === "P1" ? "warn" : "muted") + "</td><td class=\"small mono\">" + F.esc((routes[level] || []).join(" → ")) + "</td><td class=\"small\">" + (escalation[level] && escalation[level].after_minutes ? escalation[level].after_minutes + " 分钟" : "不升级") + "</td></tr>"
    ).join("");
    const channelRows = Object.keys(channels).map(name => {
      const ch = channels[name];
      return "<tr><td><b>" + F.esc(name) + "</b></td><td class=\"small\">" + F.esc(ch.type) + "</td><td>" + (ch.enabled ? (ch.configured ? badge("可用", "ok") : badge("未配置", "warn")) : badge("停用", "muted")) + "</td></tr>";
    }).join("");
    const deliveryRows = (dispatch.recent || []).slice(0, 6).map(d =>
      "<tr><td class=\"mono small\">" + F.esc(d.alert_id) + "</td><td>" + badge(d.level, d.level === "P0" ? "danger" : d.level === "P1" ? "warn" : "muted") + "</td><td>" + F.esc(d.channel) + "</td><td>" + badge(d.status, d.status === "delivered" ? "ok" : d.status === "failed" ? "danger" : "muted") + "</td><td class=\"small mono\">" + F.ts(d.ts) + "</td><td class=\"small\">" + F.esc(d.reason) + "</td></tr>"
    ).join("");
    const alertCard = card("告警分级与送达 " + '<span class="badge ' + ((dispatch.total || 0) > 0 ? "ok" : "muted") + '">回执 ' + F.esc(dispatch.total || 0) + "</span>",
      '<div class="storage-grid">' +
        '<div class="storage-item"><span>送达回执</span><b>' + F.esc(dispatch.total || 0) + "</b></div>" +
        '<div class="storage-item"><span>升级次数</span><b>' + F.esc(dispatch.escalations || 0) + "</b></div>" +
        '<div class="storage-item"><span>通道</span><b>' + F.esc(Object.keys(channels).length) + "</b></div>" +
        '<div class="storage-item"><span>路由级别</span><b>' + F.esc(Object.keys(routes).length) + "</b></div>" +
      "</div>" +
      '<div class="filterbar"><span class="hint">P0/P1 立即应用内送达并按配置尝试 Webhook；未配置的通道明确标记跳过。P0 5 分钟、P1 15 分钟未确认自动升级。</span>' +
        '<button class="btn tiny ghost" data-action="alert-test" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "发送 P1 测试告警" : "需要 risk 角色并解锁") + '">发送测试告警</button>' +
      "</div>" +
      '<div class="grid-12"><div class="col-6"><div class="table-wrap"><table class="table"><thead><tr><th>级别</th><th>路由</th><th>升级</th></tr></thead><tbody>' + routeRows + "</tbody></table></div></div>" +
      '<div class="col-6"><div class="table-wrap"><table class="table"><thead><tr><th>通道</th><th>类型</th><th>状态</th></tr></thead><tbody>' + channelRows + "</tbody></table></div></div></div>" +
      '<div class="table-wrap"><table class="table"><thead><tr><th>告警</th><th>级别</th><th>通道</th><th>送达</th><th>时间</th><th>原因</th></tr></thead><tbody>' + (deliveryRows || '<tr><td colspan="6" class="empty">暂无送达回执。</td></tr>') + "</tbody></table></div>",
      '<span class="badge ok">P0/P1/P2/P3</span>');
    const runbook = s.runbook_coverage || {
      ok: true, levels: {}, alerts: [], runbooks: 0, fallbacks: 0, drills: 0, recent_drills: []
    };
    const rbAlerts = (runbook.alerts || []).slice(0, 8);
    const rbRows = rbAlerts.map(item =>
      "<tr><td class=\"mono small\">" + F.esc(item.alert_id) + "</td><td>" + badge(item.level, item.level === "P0" ? "danger" : item.level === "P1" ? "warn" : "muted") + "</td><td class=\"small\">" + F.esc(item.title) + "</td><td class=\"mono small\">" + F.esc(item.runbook_id || "—") + "</td><td>" + (item.covered ? badge("已覆盖", "ok") : badge("缺口", "danger")) + "</td><td>" + (item.covered ? '<button class="btn tiny ghost" data-action="runbook-drill" data-id="' + F.esc(item.runbook_id) + '">演练</button>' : "") + "</td></tr>"
    ).join("");
    const drillRows = (runbook.recent_drills || []).slice(0, 5).map(d =>
      "<tr><td class=\"mono small\">" + F.esc(d.runbook_id) + "</td><td class=\"small\">" + F.esc(d.title) + "</td><td>" + F.esc(d.actor) + "</td><td class=\"small mono\">" + F.ts(d.ts) + "</td><td>" + badge(d.status, "ok") + "</td></tr>"
    ).join("");
    const p0 = runbook.levels && runbook.levels.P0 ? runbook.levels.P0 : { total: 0, covered: 0, coverage_pct: 100 };
    const p1 = runbook.levels && runbook.levels.P1 ? runbook.levels.P1 : { total: 0, covered: 0, coverage_pct: 100 };
    const runbookCard = card("Runbook 处置与演练 " + (runbook.ok ? '<span class="badge ok">P0/P1 全覆盖</span>' : '<span class="badge danger">存在缺口</span>'),
      '<div class="storage-grid">' +
        '<div class="storage-item"><span>P0 覆盖</span><b class="' + (p0.coverage_pct >= 100 ? "pos" : "neg") + '">' + F.esc(p0.covered) + " / " + F.esc(p0.total) + "</b></div>" +
        '<div class="storage-item"><span>P1 覆盖</span><b class="' + (p1.coverage_pct >= 100 ? "pos" : "neg") + '">' + F.esc(p1.covered) + " / " + F.esc(p1.total) + "</b></div>" +
        '<div class="storage-item"><span>Runbook 数</span><b>' + F.esc(runbook.runbooks || 0) + "</b></div>" +
        '<div class="storage-item"><span>演练记录</span><b>' + F.esc(runbook.drills || 0) + "</b></div>" +
      "</div>" +
      '<div class="filterbar"><span class="hint">每条 P0/P1 告警必须匹配处置手册；点击告警“处置”查看步骤，risk 可记录演练。</span></div>' +
      '<div class="table-wrap"><table class="table"><thead><tr><th>告警</th><th>级别</th><th>标题</th><th>Runbook</th><th>覆盖</th><th></th></tr></thead><tbody>' + (rbRows || '<tr><td colspan="6" class="empty">暂无 P0/P1 告警。</td></tr>') + "</tbody></table></div>" +
      '<div class="table-wrap"><table class="table"><thead><tr><th>Runbook</th><th>标题</th><th>演练人</th><th>时间</th><th>结果</th></tr></thead><tbody>' + (drillRows || '<tr><td colspan="5" class="empty">暂无演练记录。</td></tr>') + "</tbody></table></div>",
      '<span class="badge ok">可演练</span>');
    const report = QT.state.reportData.report || {
      date: "—", ok: false, pnl: {}, trading: {}, costs: {}, checks: []
    };
    const reportChecks = (report.checks || []).map(c => '<div class="check-row ' + (c.ok ? "pass" : "fail") + '"><span class="check-icon">' + (c.ok ? "✓" : "×") + "</span><span>" + F.esc(c.label) + " · " + F.esc(c.detail) + "</span></div>").join("");
    const reportCard = card("每日日报与对账 " + (report.ok ? '<span class="badge ok">三方一致</span>' : '<span class="badge muted">待加载</span>'),
      '<div class="storage-grid">' +
        '<div class="storage-item"><span>日期</span><b class="mono">' + F.esc(report.date || "—") + "</b></div>" +
        '<div class="storage-item"><span>实现盈亏</span><b class="' + F.cls((report.pnl || {}).realized) + '">' + F.money((report.pnl || {}).realized) + "</b></div>" +
        '<div class="storage-item"><span>订单 / 成交</span><b>' + F.esc((report.trading || {}).orders_created || 0) + " / " + F.esc((report.trading || {}).fills || 0) + "</b></div>" +
        '<div class="storage-item"><span>佣金</span><b>' + F.money((report.costs || {}).commission) + "</b></div>" +
      "</div>" + reportChecks +
      '<div class="filterbar"><span class="hint">日报由账本、执行质量、审计链与对账结果合成；可手动发送到告警通道，后台每日 00:00 UTC 自动发送前一日。</span>' +
        '<button class="btn tiny ghost" data-action="report-refresh">刷新日报</button>' +
        '<button class="btn tiny ghost" data-action="report-send" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "发送日报" : "需要 risk 角色") + '">发送日报</button>' +
      "</div>",
      '<span class="badge ok">PnL / 成本 / 对账</span>');
    const disaster = s.disaster || { items: [], recent: [], total: 0, passed: 0 };
    const drillCards = (disaster.items || []).map(item =>
      '<div class="check-row"><span class="check-icon">▸</span><span><b>' + F.esc(item.title) + "</b> · <span class=\"small muted\">" + F.esc(item.runbook || "—") + '</span></span><button class="btn tiny ghost" data-action="drill-run" data-id="' + F.esc(item.id) + '" ' + (QT.auth.canRisk() ? "" : "disabled") + ">演练</button></div>"
    ).join("");
    const disasterRows = (disaster.recent || []).slice(0, 5).map(d =>
      "<tr><td class=\"small\">" + F.esc(d.title) + "</td><td>" + badge(d.status, d.ok ? "ok" : "danger") + "</td><td class=\"mono small\">" + F.esc(d.duration_ms) + " ms</td><td class=\"small mono\">" + F.ts(d.ts) + "</td></tr>"
    ).join("");
    const disasterCard = card("灾备演练 " + '<span class="badge ok">' + F.esc(disaster.passed || 0) + " / " + F.esc(disaster.total || 0) + "</span>",
      drillCards +
      '<div class="table-wrap"><table class="table"><thead><tr><th>场景</th><th>结果</th><th>耗时</th><th>时间</th></tr></thead><tbody>' + (disasterRows || '<tr><td colspan="4" class="empty">暂无演练记录。</td></tr>') + "</tbody></table></div>",
      '<span class="badge ok">四类场景</span>');
    return reportCard + disasterCard + runbookCard + alertCard + appCard + omsCard + ledgerCard + archiveCard + card('审计日志（' + total + '） <span class="badge ok">持久化</span> ' + integrityBadge,
        '<div class="filterbar">' +
          '<input class="input" data-filter="logs-q" placeholder="搜索订单号 / 动作 / 详情…" value="' + F.esc(f.q) + '">' +
          '<select class="input" data-filter="logs-action">' + options + "</select>" +
          '<button class="btn tiny ghost" data-action="audit-refresh">刷新</button>' +
          '<button class="btn tiny ghost" data-action="audit-verify">校验完整性</button>' +
          '<button class="btn tiny ghost" data-action="export-audit">导出 CSV</button>' +
        "</div>" +
        table + pager,
        "") + bottomCards;
  }

  // ------------------------------------------------------------------ settings
  function settings(s) {
    const sys = s.system;
    const storage = sys.storage || { mode: "memory", persisted: false, path: "—", size_bytes: 0, updated_at: null };
    const theme = QT.state.theme;
    const mode = s.meta.source === "offline-mock" ? "离线演示" : "API 在线";
    return '<div class="grid-12">' +
        card("外观与刷新", '<div class="settings-block">' +
          '<div class="setting-row"><span>主题</span><div class="seg">' +
            '<button class="chip ' + (theme === "dark" ? "active" : "") + '" data-action="set-theme" data-theme="dark">深色</button>' +
            '<button class="chip ' + (theme === "light" ? "active" : "") + '" data-action="set-theme" data-theme="light">浅色</button>' +
          "</div></div>" +
          '<div class="setting-row"><span>刷新频率</span><select class="input" data-setting="refresh">' +
            [1000, 2000, 5000, 10000].map(ms => '<option value="' + ms + '" ' + (QT.state.refreshMs === ms ? "selected" : "") + ">" + (ms / 1000) + " 秒</option>").join("") +
          "</select></div>" +
          '<div class="setting-row"><span>数据模式</span><b class="' + (mode === "API 在线" ? "pos" : "warn-text") + '">' + mode + "</b></div>" +
          '<div class="setting-row"><span>API 基址</span><code>/api/v1</code></div>' +
        "</div>", "", "col-5") +
        card("系统模块", '<div class="table-wrap"><table class="table"><thead><tr><th>模块</th><th>职责</th><th>版本</th><th>状态</th></tr></thead><tbody>' +
          sys.modules.map(m => "<tr><td><b>" + F.esc(m.name) + "</b></td><td class=\"small\">" + F.esc(m.role) + "</td><td class=\"mono small\">" + F.esc(m.version) + "</td><td>" + badge(statusLabel(m.status), m.status === "online" ? "ok" : "warn") + "</td></tr>").join("") +
        "</tbody></table></div>", "", "col-7") +
      "</div>" +
      card("持久化存储",
        '<div class="storage-grid">' +
          '<div class="storage-item"><span>模式</span><b>' + (storage.mode === "sqlite" ? "SQLite" : "内存") + "</b></div>" +
          '<div class="storage-item"><span>状态</span><b class="' + (storage.persisted ? "pos" : "warn-text") + '">' + (storage.persisted ? "已持久化" : "未持久化") + "</b></div>" +
          '<div class="storage-item"><span>文件大小</span><b>' + (Number(storage.size_bytes || 0) / 1024).toFixed(1) + " KB</b></div>" +
          '<div class="storage-item"><span>最后写入</span><b>' + (storage.updated_at ? F.ts(storage.updated_at) : "—") + "</b></div>" +
          '<div class="storage-item"><span>审计链头</span><b class="mono">#' + (storage.audit_head_seq == null ? "—" : storage.audit_head_seq) + " · " + F.esc(storage.audit_key_source || "—") + "</b></div>" +
          '<div class="storage-item"><span>规范化账本</span><b>' + (storage.ledger ? "订单 " + storage.ledger.orders + " · 成交 " + storage.ledger.fills + " · 持仓 " + storage.ledger.positions : "—") + "</b></div>" +
          '<div class="storage-item"><span>账本 Schema</span><b class="mono">v' + (storage.schema_version == null ? "—" : storage.schema_version) + "</b></div>" +
          '<div class="storage-item path"><span>状态文件</span><b title="' + F.esc(storage.path || "—") + '">' + F.esc(storage.path || "—") + "</b></div>" +
        "</div>" +
        '<div class="hint">订单、成交、持仓与订单事件分别写入 SQLite 规范表，并与状态快照对账；审计为追加式 HMAC 哈希链。重启后自动恢复。</div>',
        storage.persisted ? '<span class="badge ok">SQLite</span>' : '<span class="badge muted">MEMORY</span>') +
      '<div class="grid-12">' +
      (function () {
        const rec = s.reconciliation || { ok: true, source: "pending", checked_at: null, orders_checked: 0, positions_checked: 0, audit_ok: true, schema_version: 0, diffs: [] };
        const diffs = rec.diffs || [];
        const diffRows = diffs.length
          ? diffs.map(d => '<div class="check-row fail"><span class="check-icon">×</span><span>' + F.esc(d.type) + " · " + F.esc(d.id || d.expected || "") + (d.reason ? " · " + F.esc(d.reason) : "") + "</span></div>").join("")
          : '<div class="check-row pass"><span class="check-icon">✓</span><span>快照 / 账本 / 审计链一致</span></div>';
        return card("启动与重连对账",
          '<div class="info-list two">' +
            '<div><span>结果</span><b class="' + (rec.ok ? "pos" : "neg") + '">' + (rec.ok ? "一致" : "差异 " + diffs.length + " 项") + "</b></div>" +
            '<div><span>来源</span><b>' + F.esc(rec.source || "—") + "</b></div>" +
            '<div><span>最近校验</span><b>' + (rec.checked_at ? F.ts(rec.checked_at) : "—") + "</b></div>" +
            '<div><span>订单 / 持仓</span><b>' + F.esc(rec.orders_checked) + " / " + F.esc(rec.positions_checked) + "</b></div>" +
            '<div><span>审计链</span><b class="' + (rec.audit_ok ? "pos" : "neg") + '">' + (rec.audit_ok ? "完整" : "异常") + "</b></div>" +
            '<div><span>账本 Schema</span><b class="mono">v' + F.esc(rec.schema_version == null ? "—" : rec.schema_version) + "</b></div>" +
          "</div>" + diffRows +
          '<div class="security-actions"><button class="btn tiny ghost" data-action="reconcile-run" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "重新对账" : "需要 risk 角色") + '">重新对账</button></div>',
          '<span class="badge ' + (rec.ok ? "ok" : "danger") + '">' + (rec.ok ? "一致" : "需处理") + "</span>",
          "col-6");
      })() +
      card("实时通道",
        '<div class="storage-grid">' +
          '<div class="storage-item"><span>传输</span><b>' + (QT.realtime ? QT.realtime.transport() : "—") + "</b></div>" +
          '<div class="storage-item"><span>状态</span><b class="' + (QT.state.stream === "live" ? "pos" : "warn-text") + '">' + (QT.state.stream === "live" ? "实时" : QT.state.stream === "reconnecting" ? "重连中" : QT.state.apiOnline ? "轮询兜底" : "离线") + "</b></div>" +
          '<div class="storage-item"><span>序列号</span><b class="mono">' + (QT.state.streamSeq == null ? "—" : "#" + QT.state.streamSeq) + "</b></div>" +
          '<div class="storage-item"><span>状态版本</span><b class="mono">' + (QT.state.streamRevision == null ? "—" : QT.state.streamRevision) + "</b></div>" +
          '<div class="storage-item"><span>重连次数</span><b>' + QT.state.streamReconnects + "</b></div>" +
          '<div class="storage-item"><span>WS RTT</span><b>' + (QT.state.wsLatencyMs == null ? "—" : QT.state.wsLatencyMs + " ms") + "</b></div>" +
        "</div>" +
        '<div class="hint">WS 优先 → SSE 兜底 → 轮询；增量帧带 seq，缺口自动补帧；慢客户端由服务端以快照重新同步。</div>' +
        '<div class="security-actions"><button class="btn tiny ghost" data-action="reconnect-live">重连实时通道</button></div>',
        badge(QT.state.stream === "live" ? "实时" : "降级", QT.state.stream === "live" ? "ok" : "warn"),
        "col-6") +
      "</div>" +
      card("状态快照与恢复",
        (function () {
          const rec = s.recovery || { ok: true, source: "pending", checks: [], within_target: true, restore_seconds: 0, target_seconds: 300, counts: {} };
          const checks = (rec.checks || []).map(c => '<div class="check-row ' + (c.ok ? "pass" : "fail") + '"><span class="check-icon">' + (c.ok ? "✓" : "×") + "</span><span>" + F.esc(c.label) + " · " + F.esc(c.detail) + "</span></div>").join("");
          return '<div class="info-list two">' +
            '<div><span>恢复结果</span><b class="' + (rec.ok ? "pos" : "neg") + '">' + (rec.ok ? "通过" : "失败") + "</b></div>" +
            '<div><span>来源</span><b>' + F.esc(rec.source || "—") + "</b></div>" +
            '<div><span>耗时 / 目标</span><b>' + F.esc(rec.restore_seconds == null ? "—" : rec.restore_seconds) + " s / " + F.esc(rec.target_seconds || 300) + " s</b></div>" +
            '<div><span>订单 / 持仓</span><b>' + F.esc((rec.counts || {}).orders == null ? "—" : rec.counts.orders) + " / " + F.esc((rec.counts || {}).positions == null ? "—" : rec.counts.positions) + "</b></div>" +
          "</div>" + checks +
          '<div class="security-actions"><button class="btn tiny ghost" data-action="recovery-check" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "执行恢复检查" : "需要 risk 角色") + '">恢复检查</button></div>';
        })(),
        s.recovery && s.recovery.ok ? '<span class="badge ok">≤ 5 分钟</span>' : '<span class="badge muted">待检查</span>') +
      card("模拟盘部署冻结",
        (function () {
          const f = QT.state.freezeData.manifest || { ready: false, checks: [], configs: {}, version: "—", git_commit: "—", generated_at: null };
          const checks = (f.checks || []).map(c => '<div class="check-row ' + (c.ok ? "pass" : "fail") + '"><span class="check-icon">' + (c.ok ? "✓" : "×") + "</span><span>" + F.esc(c.label) + " · " + F.esc(c.detail) + "</span></div>").join("");
          return '<div class="info-list two">' +
            '<div><span>版本</span><b class="mono">' + F.esc(f.version || "—") + "</b></div>" +
            '<div><span>Commit</span><b class="mono tiny">' + F.esc((f.git_commit || "—").slice(0, 12)) + "</b></div>" +
            '<div><span>数据版本</span><b class="mono">' + F.esc(f.data_version || "—") + "</b></div>" +
            '<div><span>配置哈希</span><b>' + F.esc(Object.keys(f.configs || {}).length) + " 个</b></div>" +
            '<div><span>就绪</span><b class="' + (f.ready ? "pos" : "neg") + '">' + (f.ready ? "可冻结" : "未就绪") + "</b></div>" +
            '<div><span>最近冻结</span><b>' + (f.last_freeze ? F.ts(f.last_freeze.generated_at) : "—") + "</b></div>" +
          "</div>" + checks +
          '<div class="security-actions"><button class="btn tiny ghost" data-action="freeze-run" ' + (QT.auth.canRisk() ? "" : "disabled") + ' title="' + (QT.auth.canRisk() ? "生成冻结清单" : "需要 risk 角色") + '">冻结模拟盘</button></div>';
        })(),
        '<span class="badge ok">版本可追溯</span>') +
      card("数据平台（Parquet + manifest）",
        (function () {
          const d = QT.state.dataPlatform.overview || { manifest_version: 0, datasets: 0, rows: 0, quality: [], costs: null, data_root: "—" };
          const quality = (d.quality || []).slice(0, 5).map(item => '<div class="check-row ' + (item.ok ? "pass" : "fail") + '"><span class="check-icon">' + (item.ok ? "✓" : "×") + "</span><span>" + F.esc(item.symbol) + " " + F.esc(item.timeframe) + " · " + F.esc(item.rows) + " 行" + (item.issues && item.issues.length ? " · " + F.esc(item.issues.join(",")) : "") + "</span></div>").join("");
          return '<div class="storage-grid">' +
            '<div class="storage-item"><span>Manifest</span><b class="mono">v' + F.esc(d.manifest_version || 0) + "</b></div>" +
            '<div class="storage-item"><span>数据集</span><b>' + F.esc(d.datasets || 0) + "</b></div>" +
            '<div class="storage-item"><span>总行数</span><b>' + F.esc(d.rows || 0) + "</b></div>" +
            '<div class="storage-item"><span>成本数据</span><b class="' + (d.costs ? "pos" : "warn-text") + '">' + (d.costs ? d.costs.rows + " 品种" : "未入库") + "</b></div>" +
          "</div>" +
          '<div class="hint">数据根目录：' + F.esc(d.data_root || "—") + "；curated Parquet + ZSTD，manifest 记录版本/哈希/行数；UTC 交易日历。</div>" +
          (quality || '<div class="check-row pass"><span class="check-icon">✓</span><span>暂无数据集，点击“生成 SIM 数据”</span></div>') +
          '<div class="security-actions">' +
            '<button class="btn tiny ghost" data-action="data-generate" ' + (QT.auth.canRisk() ? "" : "disabled") + '>生成 SIM 数据</button>' +
            '<button class="btn tiny ghost" data-action="data-costs" ' + (QT.auth.canRisk() ? "" : "disabled") + '>成本入库</button>' +
          "</div>";
        })(),
        '<span class="badge ok">Parquet</span>') +
      card("会话与安全",
        '<div class="info-list two">' +
          '<div><span>登录状态</span><b>' + (QT.state.auth.user ? "已登录" : "未登录 · 只读") + "</b></div>" +
          '<div><span>用户</span><b>' + (QT.state.auth.user ? F.esc(QT.state.auth.name) + "（" + F.esc(QT.state.auth.role) + "）" : "—") + "</b></div>" +
          '<div><span>交易模式</span><b class="' + (QT.state.auth.unlocked ? "pos" : "warn-text") + '">' + (QT.state.auth.unlocked ? "已解锁" : "只读") + "</b></div>" +
          '<div><span>会话到期</span><b>' + (QT.state.auth.expiresAt ? F.date(new Date(QT.state.auth.expiresAt).toISOString()) : "—") + "</b></div>" +
          '<div><span>TOTP</span><b>已启用（登录 + 交易解锁）</b></div>' +
          '<div><span>JWT</span><b>HS256 · 服务端会话可撤销</b></div>' +
        "</div>" +
        '<div class="security-actions">' +
          (QT.state.auth.user
            ? '<button class="btn danger" data-action="logout">退出登录</button>'
            : '<button class="btn primary" data-action="show-auth">登录</button>') +
        "</div>",
        QT.state.auth.user ? '<span class="badge ok">已认证</span>' : '<span class="badge muted">只读</span>') +
      '<div class="grid-12">' +
        card("功能状态", '<div class="feature-grid">' + sys.features.map(f =>
          '<div class="feature ' + f.status + '"><div><b>' + F.esc(f.name) + "</b>" + badge(f.status === "ready" ? "已就绪" : f.status === "planned" ? "计划中" : "已锁定", f.status === "ready" ? "ok" : f.status === "planned" ? "warn" : "muted") + "</div><span>" + F.esc(f.detail) + "</span></div>"
        ).join("") + "</div>", "", "col-7") +
        card("文档与入口", '<div class="doc-links">' +
          '<a href="/docs" target="_blank" rel="noopener"><b>API 文档</b><span>Swagger UI · 在线调试</span></a>' +
          '<a href="/design" target="_blank" rel="noopener"><b>设计方案</b><span>架构 / 风控 / 控制台 / 图集</span></a>' +
          '<a href="/tasks" target="_blank" rel="noopener"><b>开发任务清单</b><span>15 Epic / 124 任务</span></a>' +
          '<a href="/api/v1/health" target="_blank" rel="noopener"><b>健康检查</b><span>JSON · 状态与版本</span></a>' +
          '<a href="/metrics" target="_blank" rel="noopener"><b>Prometheus 指标</b><span>账户 / 风险 / 执行 / 实时</span></a>' +
          '<a href="/api/v1/config" target="_blank" rel="noopener"><b>运行配置</b><span>合约 / 风控 / 成本</span></a>' +
        "</div>", "", "col-5") +
      "</div>" +
      card("API 接口", '<div class="table-wrap"><table class="table"><thead><tr><th>方法</th><th>路径</th><th>说明</th></tr></thead><tbody>' +
        sys.endpoints.map(e => "<tr><td>" + badge(e.method, e.method === "GET" ? "ok" : "warn") + "</td><td class=\"mono small\">" + F.esc(e.path) + "</td><td class=\"small\">" + F.esc(e.desc) + "</td></tr>").join("") +
      "</tbody></table></div>") +
      '<div class="grid-12">' +
        card("危险区", '<div class="danger-zone"><div><b>重置演示数据</b><p>清空本轮所有订单、持仓、告警与审计，恢复到初始状态。仅影响当前内存状态。</p></div><button class="btn danger" data-action="reset-demo" title="需要登录并以 risk 风控角色解锁">重置演示数据</button></div>', "", "col-7") +
        card("关于", '<div class="info-list">' +
          "<div><span>版本</span><b>" + F.esc(sys.version) + "</b></div>" +
          "<div><span>环境</span><b class=\"warn-text\">" + F.esc(sys.env) + " 模拟</b></div>" +
          "<div><span>数据源</span><b>" + (s.meta.source === "offline-mock" ? "离线 Mock" : "BFF 模拟器") + "</b></div>" +
          "<div><span>声明</span><b>不构成投资建议</b></div>" +
        "</div>", "", "col-5") +
      "</div>";
  }

  function governance() {
    const g = QT.state.governance.board;
    if (!g) return '<div class="loading"><div class="spinner"></div><p>正在加载迭代治理数据…</p><span class="muted small">GET /api/v1/governance/board</span></div>';
    const t = g.tasks;
    const priorityRows = Object.keys(t.by_priority || {}).sort().map(p => {
      const row = t.by_priority[p];
      return "<tr><td><b>" + F.esc(p) + "</b></td><td class=\"num\">" + row.done + "</td><td class=\"num\">" + row.partial + "</td><td class=\"num\">" + row.todo + "</td></tr>";
    }).join("");
    const partialRows = (g.partials || []).length
      ? g.partials.map(p => "<tr><td><b>" + F.esc(p.id) + "</b></td><td>" + F.esc(p.title) + "</td><td>" + badge(p.priority, "warn") + "</td><td class=\"small\">" + F.esc(p.reason) + "</td></tr>").join("")
      : '<tr><td colspan="4" class="muted">当前没有部分完成项。</td></tr>';
    const p0Rows = (g.todo_p0 || []).length
      ? g.todo_p0.map(p => "<tr><td><b>" + F.esc(p.id) + "</b></td><td>" + F.esc(p.title) + "</td><td class=\"num\">" + p.estimate + " 人日</td></tr>").join("")
      : '<tr><td colspan="3" class="muted">P0 待开发项已清零。</td></tr>';
    const risk = g.risks || { items: [] };
    const riskRows = (risk.items || []).length
      ? risk.items.slice(0, 6).map(r => "<tr><td><b>" + F.esc(r.id) + "</b></td><td>" + F.esc(r.title) + "</td><td>" + badge(r.level, r.level === "critical" || r.level === "high" ? "danger" : "warn") + "</td><td>" + F.esc(r.owner) + "</td><td class=\"small\">" + F.esc(r.review_date || "—") + "</td></tr>").join("")
      : '<tr><td colspan="5" class="muted">风险登记为空；可在风险中心写入。</td></tr>';
    const adrRows = (g.adrs || []).map(a => "<div class=\"check-row pass\"><span class=\"check-icon\">✓</span><span><b>ADR-" + F.esc(a.id) + "</b> " + F.esc(a.title) + " <span class=\"muted small\">· " + F.esc(a.date) + "</span></span></div>").join("");
    return '<div class="kpi-grid">' +
        kpi("任务总数", t.total, "15 Epics · 124 Tasks") +
        kpi("已实现", t.done, "done · " + F.pct(t.done_pct), "good") +
        kpi("部分实现", t.partial, "partial", t.partial ? "warn" : "") +
        kpi("待开发", t.todo, "todo · 剩余 " + t.remaining_days + " 人日", t.todo ? "warn" : "good") +
      "</div>" +
      '<div class="grid-12">' +
        card("任务实现进度", '<div class="setting-row"><span>已实现</span><div class="bar"><i style="width:' + t.done_pct + '%"></i></div><b>' + F.pct(t.done_pct) + "</b></div>" +
          '<div class="setting-row"><span>加权进度</span><div class="bar"><i style="width:' + t.weighted_pct + '%"></i></div><b>' + F.pct(t.weighted_pct) + "</b></div>" +
          '<div class="table-wrap"><table class="table"><thead><tr><th>优先级</th><th>Done</th><th>Partial</th><th>Todo</th></tr></thead><tbody>' + priorityRows + "</tbody></table></div>" +
          '<div class="hint">impl 徽标是开发实现状态；人工验收 checkbox 独立维护。</div>',
          '<span class="badge ok">v' + F.esc(g.version) + " · Iteration " + g.iteration + "</span>", "col-7") +
        card("部分完成与阻断", '<div class="table-wrap"><table class="table"><thead><tr><th>任务</th><th>标题</th><th>优先级</th><th>原因</th></tr></thead><tbody>' + partialRows + "</tbody></table></div>" +
          '<div class="hint">阻断：' + (g.blockers || []).map(b => F.esc(b.id + " " + b.title + "：" + b.reason)).join("；") + "</div>",
          badge(t.partial ? "需关注" : "正常", t.partial ? "warn" : "ok"), "col-5") +
      "</div>" +
      '<div class="grid-12">' +
        card("周度风险登记", '<div class="info-list two"><div><span>Open</span><b>' + risk.open + "</b></div><div><span>Critical/High</span><b class=\"" + (risk.critical_open ? "neg" : "pos") + "\">" + risk.critical_open + "</b></div><div><span>逾期复核</span><b class=\"" + (risk.overdue_reviews ? "neg" : "pos") + "\">" + risk.overdue_reviews + "</b></div><div><span>总条目</span><b>" + risk.total + "</b></div></div>" +
          '<div class="table-wrap"><table class="table"><thead><tr><th>ID</th><th>风险</th><th>等级</th><th>责任人</th><th>复核</th></tr></thead><tbody>' + riskRows + "</tbody></table></div>",
          '<a class="link" href="#/risk">风险中心 →</a>', "col-6") +
        card("ADR 与发布", '<div class="info-list two"><div><span>版本</span><b class="mono">' + F.esc(g.release.version) + "</b></div><div><span>Tag</span><b class=\"mono\">" + F.esc(g.release.tag) + "</b></div><div><span>Commit</span><b class=\"mono\" title=\"" + F.esc(g.release.commit || "") + "\">" + F.esc((g.release.commit || "—").slice(0, 12)) + "</b></div><div><span>生成时间</span><b>" + F.ts(g.generated_at) + "</b></div></div>" + adrRows,
          '<a class="link" href="/tasks" target="_blank" rel="noopener">任务清单 →</a>', "col-6") +
      "</div>" +
      card("P0 待开发", '<div class="table-wrap"><table class="table"><thead><tr><th>任务</th><th>标题</th><th>估算</th></tr></thead><tbody>' + p0Rows + "</tbody></table></div>", "", "col-12");
  }

  QT.views = { overview, flow, market, account, trade, strategies, risk, connectivity, logs, settings, governance };

  QT.views.after = function (page) {
    const s = QT.state.snapshot;
    if (!s) return;
    const light = QT.state.theme === "light";
    if (page === "overview") {
      const el = document.getElementById("equityChart");
      if (el) QT.chart.sparkline(el, s.equity_curve, { light });
    }
    if (page === "market" && QT.state.candles) {
      if (QT.drawMarketChart) QT.drawMarketChart();
    }
    if (page === "logs" && QT.loadLedger && !QT.state.ledgerData.loaded && !QT.state.ledgerData.loading) {
      QT.loadLedger();
    }
    if (page === "logs" && QT.loadArchives && !QT.state.archiveData.loaded && !QT.state.archiveData.loading) {
      QT.loadArchives();
    }
    if (page === "logs" && QT.loadOmsAudit && !QT.state.omsAudit.loaded && !QT.state.omsAudit.loading) {
      QT.loadOmsAudit();
    }
    if (page === "logs" && QT.loadAppLogs && !QT.state.appLogs.loaded && !QT.state.appLogs.loading) {
      QT.loadAppLogs();
    }
    if ((page === "logs" || page === "settings") && QT.loadReport && !QT.state.reportData.loaded && !QT.state.reportData.loading) {
      QT.loadReport();
    }
    if (page === "settings" && QT.loadFreeze && !QT.state.freezeData.loaded && !QT.state.freezeData.loading) {
      QT.loadFreeze();
    }
    if (page === "settings" && QT.loadDataPlatform && !QT.state.dataPlatform.loaded && !QT.state.dataPlatform.loading) {
      QT.loadDataPlatform();
    }
    if (page === "governance" && QT.loadGovernance && !QT.state.governance.loaded && !QT.state.governance.loading) {
      QT.loadGovernance();
    }
    if (page === "logs" && QT.loadAudit && !QT.state.auditData.loaded && !QT.state.auditData.loading) {
      QT.loadAudit(true);
    }
  };
})();
