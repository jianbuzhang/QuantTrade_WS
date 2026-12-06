/* Application shell: routing, data refresh, actions and event binding. */
(function () {
  "use strict";
  const QT = window.QT;
  const F = QT.fmt;
  let pollTimer = null;
  let candleReq = 0;
  let logsTimer = null;

  const $ = sel => document.querySelector(sel);
  const $$ = sel => Array.prototype.slice.call(document.querySelectorAll(sel));

  function pageMeta(id) {
    return QT.pages.find(p => p.id === id) || QT.pages[0];
  }

  function route() {
    const raw = (location.hash || "#/overview").replace(/^#\/?/, "");
    const page = QT.pages.some(p => p.id === raw) ? raw : "overview";
    QT.state.page = page;
    if (page === "logs") QT.state.auditData.loaded = false;
    render();
    if (page === "market" && !QT.state.candles) loadCandles();
  }

  function navigate(page) {
    if (!QT.pages.some(p => p.id === page)) page = "overview";
    if (location.hash === "#/" + page) render();
    else location.hash = "#/" + page;
  }

  function updateTopbar() {
    const s = QT.state.snapshot;
    const meta = pageMeta(QT.state.page);
    const title = $("#pageTitle"), sub = $("#pageSub");
    if (title) title.textContent = meta.title;
    if (sub) sub.textContent = meta.sub;

    const api = $("#apiStatus");
    const live = QT.state.stream === "live";
    if (api) {
      const online = QT.state.apiOnline;
      api.className = "pill " + (online || live ? "ok" : "warn");
      api.innerHTML = live
        ? '<span class="dot ok"></span> ' + QT.realtime.label()
        : online
          ? '<span class="dot ok"></span> API 在线'
          : '<span class="dot warn"></span> 离线演示';
      api.title = live
        ? QT.realtime.transport() + " 实时通道，seq #" + (QT.state.streamSeq == null ? "—" : QT.state.streamSeq)
        : online ? "FastAPI BFF 已连接（轮询兜底）" : "未连接 BFF，使用内置模拟数据";
    }
    const streamEl = $("#statusStream");
    if (streamEl) streamEl.textContent = live ? QT.realtime.label() : QT.state.stream === "reconnecting" ? "重连中 · 轮询兜底" : QT.state.apiOnline ? "轮询" : "离线";
    const authBadge = $("#authBadge");
    const authBtn = $("#authBtn");
    const a = QT.state.auth;
    if (authBadge) {
      authBadge.style.display = a.offline ? "none" : "";
      authBadge.textContent = QT.auth.label();
      authBadge.className = "pill " + (a.offline ? "warn" : a.unlocked ? "ok" : a.user ? "warn" : "muted");
    }
    if (authBtn) {
      authBtn.textContent = a.offline ? "本地模式" : !a.user ? "登录" : a.role === "viewer" ? "账户" : !a.unlocked ? "解锁交易" : "账户";
      authBtn.disabled = !!a.offline;
      authBtn.title = a.offline ? "离线演示模式，操作仅影响本地" : "登录 / 解锁交易 / 账户";
    }
    const env = $("#envBadge");
    if (env && s) env.textContent = s.meta.mode + " · 模拟";
    const conn = $("#connBadge");
    if (conn && s) {
      conn.className = "pill " + (s.connectivity.gateway === "online" ? "ok" : "warn");
      conn.innerHTML = '<span class="dot ' + (s.connectivity.gateway === "online" ? "ok" : "warn") + '"></span> MT5 ' + s.connectivity.heartbeat_ms + "ms";
    }
    const side = $("#sideMeta");
    if (side && s) {
      const unack = s.alerts.filter(a => !a.acknowledged).length;
      side.innerHTML = "<span>" + s.positions.length + " 持仓</span><span>" + unack + " 告警</span><span>" + s.strategies.filter(x => x.status === "running").length + " 运行</span>";
    }
    const ver = $("#sideVersion");
    if (ver) ver.textContent = "v" + (s ? s.meta.version : "0.8.0") + " · SIM";
    const tick = $("#statusTick");
    if (tick && s) tick.textContent = "Tick " + s.connectivity.tick_age_s + "s";
    const lat = $("#statusLatency");
    if (lat && s) lat.textContent = "下单 " + s.connectivity.order_latency_p50 + "ms";
    const sync = $("#statusSync");
    if (sync && s) sync.textContent = "同步 " + F.ts(s.meta.server_time);
    const alertCount = $("#alertCount");
    if (alertCount && s) alertCount.textContent = s.alerts.filter(a => !a.acknowledged).length;
    const mobileEmergency = $("#mobileEmergency");
    if (mobileEmergency && s) {
      mobileEmergency.classList.toggle("show", s.positions.length > 0 && QT.auth.canTrade());
    }
  }

  function render() {
    updateTopbar();
    $$("#nav a").forEach(a => a.classList.toggle("active", a.getAttribute("data-page") === QT.state.page));
    const view = $("#view");
    if (!view) return;
    if (QT.state.loading && !QT.state.snapshot) {
      view.innerHTML = '<div class="loading"><div class="spinner"></div><p>正在连接交易核心…</p><span class="muted small">GET /api/v1/snapshot</span></div>';
      return;
    }
    if (QT.state.error && !QT.state.snapshot) {
      view.innerHTML = '<div class="error-state"><h3>无法加载快照</h3><p>' + F.esc(QT.state.error) + '</p><button class="btn primary" data-action="retry">重试</button></div>';
      return;
    }
    const s = QT.state.snapshot;
    if (!s) return;
    const banner = s.meta.source === "offline-mock"
      ? '<div class="offline-banner"><b>离线演示模式</b><span>未连接 FastAPI BFF，当前使用浏览器内置模拟数据；所有操作只影响本页内存。</span><button class="btn tiny ghost" data-action="retry">尝试连接</button></div>'
      : "";
    view.innerHTML = banner + QT.views[QT.state.page](s);
    QT.views.after(QT.state.page);
  }

  async function loadSnapshot() {
    try {
      const snap = await QTApi.snapshot();
      QT.state.snapshot = snap;
      QT.state.streamSeq = null;
      QT.state.streamRevision = snap.meta.revision;
      QT.state.apiOnline = QTApi.isOnline();
      QT.state.auth.offline = !QT.state.apiOnline || snap.meta.source === "offline-mock";
      if (QT.state.auth.offline) QT.state.auth.unlocked = true;
      QT.state.loading = false;
      QT.state.error = null;
      QT.state.lastRefresh = new Date();
      document.body.classList.toggle("light", QT.state.theme === "light");
      render();
    } catch (e) {
      QT.state.loading = false;
      QT.state.error = e.message || "加载失败";
      render();
      QT.ui.toast("快照加载失败：" + QT.state.error, "error");
    }
  }

  async function refresh(silent) {
    if (document.hidden) return;
    if (QT.state.stream === "live") return;
    const page = QT.state.page;
    if ((page === "trade" || page === "logs") && document.activeElement && document.activeElement.closest("input,select,textarea")) {
      return;
    }
    try {
      const snap = await QTApi.snapshot();
      QT.state.snapshot = snap;
      QT.state.streamSeq = null;
      QT.state.streamRevision = snap.meta.revision;
      QT.state.apiOnline = QTApi.isOnline();
      QT.state.auth.offline = !QT.state.apiOnline || snap.meta.source === "offline-mock";
      if (QT.state.auth.offline) QT.state.auth.unlocked = true;
      QT.state.error = null;
      QT.state.lastRefresh = new Date();
      if (page === "market") {
        updateTopbar();
        return; // avoid redrawing the chart on every poll; chart refreshes on demand
      }
      render();
    } catch (e) {
      if (!silent) QT.ui.toast("刷新失败：" + e.message, "error");
    }
  }

  async function loadAudit(resetOffset) {
    const a = QT.state.auditData;
    const focusLogs = !!(document.activeElement && document.activeElement.matches('[data-filter="logs-q"]'));
    if (resetOffset) a.offset = 0;
    if (a.loading) return;
    a.loading = true;
    try {
      const res = await QTApi.audit({
        limit: a.limit,
        offset: a.offset,
        action: QT.state.logsFilter.action,
        q: QT.state.logsFilter.q
      });
      a.items = res.items || [];
      a.total = res.total || 0;
      a.offset = res.offset || 0;
      a.loaded = true;
      a.loading = false;
      if (QT.state.page === "logs") render();
      if (focusLogs) {
        const el = document.querySelector('[data-filter="logs-q"]');
        if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
      }
    } catch (e) {
      a.loading = false;
      a.loaded = true;
      if (QT.state.page === "logs") render();
      QT.ui.toast("审计加载失败：" + e.message, "error");
    }
  }
  QT.loadAudit = loadAudit;

  function startPolling() {
    if (QT.state.stream === "live" || QT.state.stream === "connecting") return;
    if (pollTimer) clearInterval(pollTimer);
    if (!QT.state.refreshMs) return;
    if (QT.state.transport !== "ws" && QT.state.transport !== "sse") QT.state.transport = "poll";
    if (QT.state.stream !== "reconnecting") QT.state.stream = "polling";
    pollTimer = setInterval(() => refresh(true), QT.state.refreshMs);
  }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  async function loadCandles(force) {
    const token = ++candleReq;
    if (force) QT.state.candles = null;
    if (!QT.state.candles) render();
    try {
      const data = await QTApi.candles(QT.state.symbol, QT.state.tf);
      if (token !== candleReq) return;
      QT.state.candles = data;
      if (QT.state.page === "market") render();
    } catch (e) {
      QT.ui.toast("K 线加载失败：" + e.message, "error");
    }
  }

  function ticketPayload() {
    const t = QT.state.ticket;
    return {
      symbol: t.symbol,
      side: t.side,
      qty: Number(t.qty),
      type: t.type,
      price: t.type === "limit" ? Number(t.price) : null,
      sl: Number(t.sl),
      tp: t.tp === "" ? null : Number(t.tp),
      deviation: Number(t.deviation),
      reason: "console manual order"
    };
  }

  function defaults(symbol) {
    const map = {
      XAUUSD: { price: "2646.80", sl: "2638.00", tp: "2665.00" },
      EURUSD: { price: "1.08420", sl: "1.08120", tp: "1.09020" },
      GBPUSD: { price: "1.26950", sl: "1.26550", tp: "1.27750" },
      AUDUSD: { price: "0.65840", sl: "0.65540", tp: "0.66440" }
    };
    return map[symbol] || map.XAUUSD;
  }

  function invalidatePreview() {
    QT.state.lastPreview = null;
    const btn = document.querySelector('[data-action="submit-order"]');
    if (btn) { btn.disabled = true; btn.textContent = "提交订单"; }
    const body = document.querySelector(".trade-preview .card-body");
    if (body) body.innerHTML = '<div class="preview-empty"><div class="preview-icon">!</div><b>参数已变化</b><p>请重新点击“预览校验”，确认风险与保证金后再提交。</p></div>';
  }

  async function previewOrder() {
    if (QT.state.previewing) return;
    QT.state.previewing = true;
    render();
    try {
      const p = await QTApi.preview(ticketPayload());
      QT.state.lastPreview = p;
      QT.state.previewing = false;
      render();
      QT.ui.toast(p.ok ? "风控预检通过，可以提交" : p.message, p.ok ? "success" : "warn");
    } catch (e) {
      QT.state.previewing = false;
      render();
      QT.ui.toast("预检失败：" + e.message, "error");
    }
  }

  // ---------------------------------------------------------------- auth
  async function restoreAuth() {
    const token = QTApi.token();
    if (!token) { QT.state.auth.ready = true; return; }
    try {
      const me = await QTApi.me();
      QT.state.auth = {
        token, user: me.username, role: me.role, name: me.name,
        unlocked: me.trading_unlocked, offline: false, ready: true,
        expiresAt: me.expires_at ? me.expires_at * 1000 : null, preauth: null
      };
    } catch (e) {
      QTApi.setToken("");
      QT.state.auth = { token: "", user: null, role: null, name: null, unlocked: false, offline: false, ready: true, expiresAt: null, preauth: null };
    }
  }

  function setAuthSession(res) {
    QTApi.setToken(res.token);
    QT.state.auth = {
      token: res.token, user: res.username, role: res.role, name: res.name,
      unlocked: !!res.trading_unlocked, offline: false, ready: true,
      expiresAt: res.expires_at ? res.expires_at * 1000 : null, preauth: null
    };
    QT.state.preauth = null;
  }

  function bindDemoCode(buttonId, inputId, username) {
    setTimeout(() => {
      const btn = document.getElementById(buttonId);
      if (!btn) return;
      btn.addEventListener("click", async () => {
        try {
          const p = await QTApi.totpPreview(username);
          const input = document.getElementById(inputId);
          if (input) input.value = p.code;
          QT.ui.toast("演示码 " + p.code + "（" + p.expires_in + " 秒内有效）", "info");
        } catch (e) {
          QT.ui.toast("获取演示码失败：" + e.message, "error");
        }
      });
    }, 60);
  }

  function showLogin() {
    if (QT.state.auth.offline) { QT.ui.toast("离线演示模式无需登录", "warn"); return; }
    QT.ui.modal({
      title: "登录演示账号",
      body: '<div class="modal-warn">演示账号：<b>trader / risk / viewer</b>，密码 <b>demo1234</b>。密码通过后需要 TOTP 动态码。</div>' +
        '<label class="modal-label">用户名</label><input id="loginUser" class="input" value="trader" autocomplete="username">' +
        '<label class="modal-label" style="margin-top:8px">密码</label><input id="loginPass" class="input" type="password" value="demo1234" autocomplete="current-password">' +
        '<div class="hint" style="margin-top:8px">trader 可下单与干预；risk 可触发 Kill Switch；viewer 只读。生产环境使用真实密码哈希与 TOTP。</div>',
      confirmText: "下一步：动态码",
      onConfirm: async () => {
        const username = (document.getElementById("loginUser") || {}).value || "";
        const password = (document.getElementById("loginPass") || {}).value || "";
        const res = await QTApi.login(username.trim(), password);
        if (res.stage === "totp") {
          QT.state.preauth = {
            token: res.pre_token, username: res.username, name: res.name,
            expiresAt: Date.now() + (res.expires_in || 300) * 1000
          };
          QT.ui.toast("密码验证通过，请输入 TOTP 动态码", "success");
          render();
          setTimeout(showTotpLogin, 250);
          return;
        }
        setAuthSession(res);
        QT.ui.toast("已登录：" + res.name + "（" + res.role + "）", "success");
        render();
      }
    });
  }

  function showTotpLogin() {
    const p = QT.state.preauth;
    if (!p) { showLogin(); return; }
    QT.ui.modal({
      title: "两步验证",
      body: '<div class="modal-warn">账号 <b>' + F.esc(p.name) + '</b> 密码验证通过。请输入 6 位 TOTP 动态码。</div>' +
        '<label class="modal-label">动态码</label><input id="totpLoginCode" class="input" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="000000">' +
        '<button class="btn tiny ghost" id="totpLoginDemo" type="button" style="margin-top:8px">获取演示码</button>' +
        '<div class="hint" style="margin-top:8px">演示码仅在本地 demo 模式可用；生产环境请使用认证器 App。</div>',
      confirmText: "验证并登录",
      onConfirm: async () => {
        const code = (document.getElementById("totpLoginCode") || {}).value || "";
        const res = await QTApi.verifyTotp(p.token, code);
        setAuthSession(res);
        QT.ui.toast("已登录：" + res.name + "（" + res.role + "）", "success");
        render();
        if (res.role !== "viewer") setTimeout(showUnlock, 250);
      }
    });
    bindDemoCode("totpLoginDemo", "totpLoginCode", p.username);
  }

  function showUnlock() {
    if (!QT.state.auth.user) { showLogin(); return; }
    if (QT.state.auth.role === "viewer") { QT.ui.toast("viewer 为只读角色，不能解锁交易", "warn"); return; }
    QT.ui.modal({
      title: "解锁交易模式",
      body: '<div class="modal-warn">当前账号：<b>' + F.esc(QT.state.auth.name) + '</b>（' + F.esc(QT.state.auth.role) + '）。解锁后才能提交订单、平仓、启停策略或触发 Kill Switch。</div>' +
        '<label class="modal-label">TOTP 动态码</label><input id="unlockCode" class="input" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="000000">' +
        '<button class="btn tiny ghost" id="totpUnlockDemo" type="button" style="margin-top:8px">获取演示码</button>' +
        '<div class="hint" style="margin-top:8px">演示码仅在本地 demo 模式可用；生产环境使用 TOTP / WebAuthn，并记录审计。</div>',
      confirmText: "解锁交易",
      onConfirm: async () => {
        const code = (document.getElementById("unlockCode") || {}).value || "";
        const res = await QTApi.unlock(code);
        QT.state.auth.unlocked = !!res.trading_unlocked;
        QT.state.auth.expiresAt = res.expires_at ? res.expires_at * 1000 : QT.state.auth.expiresAt;
        QT.ui.toast("交易模式已解锁", "success");
        render();
      }
    });
    bindDemoCode("totpUnlockDemo", "unlockCode", QT.state.auth.user);
  }

  async function logoutSession() {
    try { await QTApi.logout(); } catch (e) { /* session may be gone */ }
    QTApi.setToken("");
    QT.state.auth = { token: "", user: null, role: null, name: null, unlocked: false, offline: false, ready: true, expiresAt: null, preauth: null };
    QT.state.preauth = null;
    QT.ui.toast("已退出登录，恢复只读", "success");
    render();
  }

  function showAccount() {
    const a = QT.state.auth;
    const exp = a.expiresAt ? F.date(new Date(a.expiresAt).toISOString()) : "—";
    QT.ui.modal({
      title: "当前会话",
      body: '<div class="confirm-grid">' +
        '<div><span>用户</span><b>' + F.esc(a.name || "—") + '</b></div>' +
        '<div><span>角色</span><b>' + F.esc(a.role || "—") + '</b></div>' +
        '<div><span>交易模式</span><b>' + (a.unlocked ? "已解锁" : "只读") + '</b></div>' +
        '<div><span>会话到期</span><b>' + F.esc(exp) + '</b></div>' +
        '</div><div class="note">所有交易与干预操作都会写入审计日志。退出后恢复只读，JWT 会话立即失效。</div>',
      confirmText: "退出登录",
      danger: true,
      onConfirm: logoutSession
    });
  }

  function requireLogin() {
    if (QT.state.auth.offline) return true;
    if (!QT.state.auth.user) {
      QT.ui.toast("请先登录演示账号", "warn");
      showLogin();
      return false;
    }
    return true;
  }

  function requireAuth() {
    if (!requireLogin()) return false;
    if (!QT.state.auth.offline && QT.state.auth.role === "viewer") {
      QT.ui.toast("viewer 为只读角色，不能执行交易操作", "warn");
      return false;
    }
    if (!QT.state.auth.unlocked) {
      QT.ui.toast("请先解锁交易模式", "warn");
      showUnlock();
      return false;
    }
    return true;
  }

  function requireRisk() {
    if (QT.state.auth.offline) return true;
    if (!requireLogin()) return false;
    if (QT.state.auth.role !== "risk") {
      QT.ui.toast("该操作需要风控角色（risk）", "warn");
      return false;
    }
    if (!QT.state.auth.unlocked) {
      QT.ui.toast("请先解锁交易模式", "warn");
      showUnlock();
      return false;
    }
    return true;
  }

  function modifyOrder(id) {
    if (!requireAuth()) return;
    const s = QT.state.snapshot;
    const o = s && s.orders.find(x => x.id === id);
    if (!o) return;
    QT.ui.modal({
      title: "修改限价单",
      body: '<div class="note">仅 NEW 状态可改单。修改后仍需通过风控检查。</div>' +
        '<label class="modal-label">限价</label><input id="modPrice" class="input" type="number" step="0.00001" value="' + o.price + '">' +
        '<div class="confirm-grid" style="margin-top:8px">' +
          '<div><span>止损 SL</span><input id="modSl" class="input" type="number" step="0.00001" value="' + (o.sl == null ? "" : o.sl) + '"></div>' +
          '<div><span>止盈 TP</span><input id="modTp" class="input" type="number" step="0.00001" value="' + (o.tp == null ? "" : o.tp) + '"></div>' +
        '</div>' +
        '<label class="modal-label" style="margin-top:8px">手数</label><input id="modQty" class="input" type="number" step="0.01" value="' + o.qty + '">',
      confirmText: "保存修改",
      onConfirm: async () => {
        const price = Number((document.getElementById("modPrice") || {}).value);
        const sl = (document.getElementById("modSl") || {}).value;
        const tp = (document.getElementById("modTp") || {}).value;
        const qty = Number((document.getElementById("modQty") || {}).value);
        if (!price || !qty) throw new Error("请填写价格与手数");
        const res = await QTApi.modifyOrder(id, {
          price, qty,
          sl: sl === "" ? null : Number(sl),
          tp: tp === "" ? null : Number(tp),
          reason: "console modify order"
        });
        QT.ui.toast("订单已修改：" + res.order.id, "success");
        await loadSnapshot();
      }
    });
  }

  function partialClose(id) {
    if (!requireAuth()) return;
    const s = QT.state.snapshot;
    const p = s && s.positions.find(x => x.id === id);
    if (!p) return;
    const half = Math.max(0.01, Math.round(p.qty / 2 * 100) / 100);
    QT.ui.modal({
      title: "部分平仓",
      body: '<div class="note">持仓 <b>' + F.esc(p.symbol) + '</b> 共 <b>' + p.qty + '</b> 手。输入要平掉的手数，剩余部分继续持有。</div>' +
        '<label class="modal-label">平仓手数</label><input id="partialQty" class="input" type="number" step="0.01" min="0.01" max="' + p.qty + '" value="' + half + '">',
      confirmText: "确认部分平仓",
      danger: true,
      onConfirm: async () => {
        const qty = Number((document.getElementById("partialQty") || {}).value);
        if (!qty || qty <= 0) throw new Error("请输入有效手数");
        const res = await QTApi.closePosition(id, qty);
        QT.ui.toast(res.partial ? "部分平仓 " + qty + "，剩余 " + res.remaining_qty : "已平仓 " + id, "success");
        await loadSnapshot();
      }
    });
  }

  // ---------------------------------------------------------------- live stream
  let eventSource = null;
  let socket = null;
  let wsRetryTimer = null;
  let fallbackTimer = null;
  let pingTimer = null;
  let liveGeneration = 0;
  const TRANSPORT_LABEL = { ws: "WebSocket", sse: "SSE", poll: "轮询", "": "离线" };

  function streamLabel() {
    const st = QT.state;
    if (st.stream === "live") return (TRANSPORT_LABEL[st.transport] || "实时") + " 实时";
    if (st.stream === "connecting") return "连接中";
    if (st.stream === "reconnecting") return "重连中";
    if (st.stream === "polling" || st.apiOnline) return "轮询兜底";
    return "离线";
  }

  function transportLabel() {
    return TRANSPORT_LABEL[QT.state.transport] || "—";
  }

  function liveBlocked() {
    return location.protocol === "file:" || new URLSearchParams(location.search).get("no_sse") === "1";
  }

  function connectLive() {
    if (liveBlocked()) { QT.state.stream = "off"; return; }
    const noWs = new URLSearchParams(location.search).get("no_ws") === "1";
    if (!noWs && window.WebSocket) connectWebSocket(0);
    else connectSse();
  }

  function connectWebSocket(attempt) {
    if (socket) return;
    clearTimeout(wsRetryTimer);
    if (new URLSearchParams(location.search).get("no_ws") === "1") { connectSse(); return; }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const query = QT.state.streamSeq != null ? "?since=" + encodeURIComponent(QT.state.streamSeq) : "";
    let ws;
    try {
      ws = new WebSocket(proto + "//" + location.host + "/ws" + query);
    } catch (e) {
      connectSse();
      return;
    }
    const gen = ++liveGeneration;
    socket = ws;
    QT.state.transport = "ws";
    QT.state.stream = "connecting";
    updateTopbar();
    let opened = false;
    const openTimer = setTimeout(() => { if (!opened) { try { ws.close(); } catch (e) {} } }, 4000);
    ws.onopen = () => {
      if (gen !== liveGeneration) return;
      opened = true;
      clearTimeout(openTimer);
      QT.state.stream = "live";
      QT.state.apiOnline = true;
      QT.state.auth.offline = false;
      stopPolling();
      startPing();
      updateTopbar();
      if (QT.state.page !== "market") render();
    };
    ws.onmessage = (ev) => {
      if (gen !== liveGeneration) return;
      try { handleFrame(JSON.parse(ev.data), "ws"); } catch (e) { /* ignore malformed frame */ }
    };
    ws.onerror = () => { /* onclose handles fallback */ };
    ws.onclose = () => {
      if (gen !== liveGeneration) return;
      clearTimeout(openTimer);
      stopPing();
      if (socket === ws) socket = null;
      if (opened) QT.state.streamReconnects += 1;
      QT.state.stream = "reconnecting";
      startPolling();
      updateTopbar();
      if (attempt < 1) {
        wsRetryTimer = setTimeout(() => connectWebSocket(attempt + 1), 1200);
      } else {
        connectSse();
      }
    };
  }

  function connectSse() {
    clearTimeout(wsRetryTimer);
    if (socket) { try { socket.close(); } catch (e) {} socket = null; }
    if (eventSource) { eventSource.close(); eventSource = null; }
    QT.state.transport = "sse";
    QT.state.stream = "connecting";
    updateTopbar();
    try {
      const gen = ++liveGeneration;
      const query = QT.state.streamSeq != null ? "?since=" + encodeURIComponent(QT.state.streamSeq) : "";
      eventSource = new EventSource("/api/v1/stream" + query);
      eventSource.onopen = () => {
        if (gen !== liveGeneration) return;
        QT.state.stream = "live";
        QT.state.apiOnline = true;
        QT.state.auth.offline = false;
        stopPolling();
        updateTopbar();
        if (QT.state.page !== "market") render();
      };
      eventSource.onmessage = (ev) => {
        if (gen !== liveGeneration) return;
        try { handleFrame(JSON.parse(ev.data), "sse"); } catch (e) { /* ignore malformed frame */ }
      };
      eventSource.onerror = () => {
        if (gen !== liveGeneration) return;
        const wasLive = QT.state.stream === "live";
        if (wasLive) QT.state.streamReconnects += 1;
        QT.state.stream = "reconnecting";
        updateTopbar();
        startPolling();
        clearTimeout(fallbackTimer);
        fallbackTimer = setTimeout(() => {
          if (QT.state.stream === "live") return;
          if (eventSource) { eventSource.close(); eventSource = null; }
          if (window.WebSocket && new URLSearchParams(location.search).get("no_ws") !== "1") connectWebSocket(1);
          else connectSse();
        }, 6000);
      };
    } catch (e) {
      QT.state.stream = "offline";
      startPolling();
    }
  }

  function stopLive() {
    liveGeneration += 1;
    clearTimeout(wsRetryTimer);
    clearTimeout(fallbackTimer);
    stopPing();
    if (socket) { try { socket.close(); } catch (e) {} socket = null; }
    if (eventSource) { eventSource.close(); eventSource = null; }
    QT.state.stream = "off";
  }

  function startPing() {
    stopPing();
    const ping = () => {
      if (socket && socket.readyState === 1) {
        try { socket.send(JSON.stringify({ action: "ping", ts: Date.now() })); } catch (e) { /* ignore */ }
      }
    };
    ping();
    pingTimer = setInterval(ping, 10000);
  }

  function stopPing() {
    if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
  }

  function handleFrame(env, transport) {
    if (!env || !env.type) return;
    if (env.type === "pong") {
      if (typeof env.echo === "number") QT.state.wsLatencyMs = Math.max(0, Date.now() - env.echo);
      return;
    }
    if (env.type === "hello") {
      if (env.seq != null) QT.state.streamSeq = env.seq;
      if (env.revision != null) QT.state.streamRevision = env.revision;
      return;
    }
    if (env.type === "snapshot") {
      QT.state.snapshot = env.data;
    } else if (env.type === "delta") {
      if (QT.state.streamSeq != null && env.seq !== QT.state.streamSeq + 1) {
        resyncLive();
        return;
      }
      mergeDelta(env.data);
    } else {
      return;
    }
    QT.state.streamSeq = env.seq;
    QT.state.streamRevision = env.revision;
    QT.state.transport = transport || QT.state.transport;
    QT.state.stream = "live";
    QT.state.apiOnline = true;
    QT.state.auth.offline = false;
    QT.state.lastRefresh = new Date();
    clearTimeout(fallbackTimer);
    applyLiveSnapshot();
  }

  function mergeDelta(data) {
    const snap = QT.state.snapshot;
    if (!snap || !data) return;
    Object.keys(data).forEach((key) => {
      if (key === "meta") snap.meta = Object.assign({}, snap.meta, data.meta);
      else snap[key] = data[key];
    });
  }

  function resyncLive() {
    if (socket && socket.readyState === 1) {
      try { socket.send(JSON.stringify({ action: "resync", since: QT.state.streamSeq })); } catch (e) { connectSse(); }
      return;
    }
    if (eventSource) { eventSource.close(); eventSource = null; connectSse(); return; }
    refresh(true);
  }

  function applyLiveSnapshot() {
    const page = QT.state.page;
    if ((page === "trade" || page === "logs") && document.activeElement && document.activeElement.closest("input,select,textarea")) {
      updateTopbar();
      return;
    }
    if (page === "market") {
      updateTopbar();
      return;
    }
    render();
  }

  function restartLive() {
    stopLive();
    QT.state.transport = "";
    QT.state.stream = "connecting";
    connectLive();
  }

  QT.realtime = { label: streamLabel, transport: transportLabel, stop: stopLive, restart: restartLive };

  function submitOrder() {
    const p = QT.state.lastPreview;
    if (!p || !p.ok) {
      QT.ui.toast("请先完成风控预检", "warn");
      return;
    }
    const t = QT.state.ticket;
    const requireText = p.risk_pct > 0.5 || t.qty > 2 ? "CONFIRM" : "";
    QT.ui.modal({
      title: "确认提交订单",
      danger: false,
      body: '<div class="confirm-grid">' +
        "<div><span>品种</span><b>" + F.esc(t.symbol) + "</b></div>" +
        "<div><span>方向</span><b>" + (t.side === "buy" ? "BUY 买入" : "SELL 卖出") + "</b></div>" +
        "<div><span>手数</span><b>" + Number(t.qty).toFixed(2) + "</b></div>" +
        "<div><span>类型</span><b>" + (t.type === "market" ? "市价" : "限价") + "</b></div>" +
        "<div><span>保证金</span><b>" + F.money(p.margin) + "</b></div>" +
        "<div><span>风险</span><b>" + F.money(p.risk_amount) + " · " + F.pct(p.risk_pct) + "</b></div>" +
        "</div>" +
        '<div class="note">提交后将生成订单与审计记录；SIM 模式下市价单立即成交。</div>',
      confirmText: "确认提交",
      requireText,
      onConfirm: async () => {
        QT.state.submitting = true;
        try {
          const payload = ticketPayload();
          payload.client_order_id = "WEB-" + Date.now() + "-" + Math.random().toString(16).slice(2, 8).toUpperCase();
          const res = await QTApi.place(payload);
          QT.state.submitting = false;
          QT.state.lastPreview = null;
          QT.ui.toast(res.duplicate ? "重复提交已拦截，返回原订单" : "订单已提交：" + res.order.id, "success");
          await loadSnapshot();
          navigate("trade");
        } catch (e) {
          QT.state.submitting = false;
          QT.ui.toast("下单失败：" + e.message, "error");
          throw e;
        }
      }
    });
  }

  function confirmModal(title, body, confirmText, danger, requireText, onConfirm) {
    QT.ui.modal({ title, body, confirmText, danger, requireText, onConfirm });
  }

  function closePosition(id) {
    const s = QT.state.snapshot;
    const p = s && s.positions.find(x => x.id === id);
    confirmModal("确认平仓", '<p>将以市价平掉 <b>' + F.esc(p ? p.symbol : id) + "</b>，实现盈亏会计入余额并写入审计。</p>", "确认平仓", true, "CLOSE", async () => {
      await QTApi.closePosition(id);
      QT.ui.toast("已平仓 " + id, "success");
      await loadSnapshot();
    });
  }

  function flattenAll() {
    const s = QT.state.snapshot;
    const n = s ? s.positions.length : 0;
    if (!n) { QT.ui.toast("当前没有持仓", "warn"); return; }
    confirmModal("一键全平", "<p>将平掉全部 <b>" + n + "</b> 笔持仓，并写入审计。此操作不可撤销。</p>", "全部平仓", true, "FLATTEN", async () => {
      const r = await QTApi.flattenAll();
      QT.ui.toast("已全平 " + r.count + " 笔，实现盈亏 " + F.money(r.realized, true), "success");
      await loadSnapshot();
    });
  }

  function strategyAction(id, op) {
    const s = QT.state.snapshot;
    const st = s && s.strategies.find(x => x.id === id);
    const label = { start: "启动", pause: "暂停", stop: "停止", flatten: "平仓" }[op] || op;
    if (op === "start" || op === "pause") {
      QTApi.strategyAction(id, op).then(async r => {
        QT.ui.toast((st ? st.name : id) + " 已" + label, "success");
        await loadSnapshot();
      }).catch(e => QT.ui.toast("操作失败：" + e.message, "error"));
      return;
    }
    confirmModal("确认" + label + "策略", "<p>将对 <b>" + F.esc(st ? st.name : id) + "</b> 执行“" + label + "”。" + (op === "flatten" ? "该策略名下持仓将以市价平掉。" : "该操作会写入审计。") + "</p>", "确认" + label, op !== "start", op === "flatten" ? "FLATTEN" : "", async () => {
      const r = await QTApi.strategyAction(id, op);
      QT.ui.toast((st ? st.name : id) + " 已" + label + (r.closed ? "，平仓 " + r.closed + " 笔" : ""), "success");
      await loadSnapshot();
    });
  }

  function killSwitch() {
    confirmModal("触发 Kill Switch",
      '<div class="modal-warn">这会立即停止所有策略、平掉全部持仓，并写入 P0 告警与风险事件。</div>' +
      '<label class="modal-label">原因（可选）</label><input id="killReason" class="input" placeholder="例如：异常行情 / 经纪商断线 / 人工复核">',
      "触发 Kill Switch", true, "KILL", async () => {
        const reason = (document.getElementById("killReason") || {}).value || "console manual kill switch";
        const r = await QTApi.killSwitch("KILL", reason);
        QT.ui.toast("Kill Switch 已触发，平仓 " + r.closed + " 笔", "warn");
        await loadSnapshot();
      });
  }

  function resetDemo() {
    confirmModal("重置演示数据", "<p>将清空本轮订单、持仓、告警与审计，恢复到初始状态。仅影响演示内存，不会影响真实账户。</p>", "重置", true, "RESET", async () => {
      await QTApi.reset();
      QT.state.lastPreview = null;
      QT.state.candles = null;
      QT.ui.toast("演示数据已重置", "success");
      await loadSnapshot();
      navigate("overview");
    });
  }

  function showAuditDetail(id) {
    const item = QT.state.auditData.items.find(x => x.id === id);
    if (!item) return;
    QT.ui.modal({
      title: "审计事件详情",
      body: '<div class="confirm-grid">' +
        '<div><span>事件 ID</span><b>' + F.esc(item.id) + "</b></div>" +
        '<div><span>时间</span><b>' + F.esc(item.ts) + "</b></div>" +
        '<div><span>动作</span><b>' + F.esc(item.action) + "</b></div>" +
        '<div><span>实体</span><b>' + F.esc(item.entity) + "</b></div>" +
        '<div><span>操作者</span><b>' + F.esc(item.actor) + "</b></div>" +
        '<div><span>请求 ID</span><b>' + F.esc(item.request_id) + "</b></div>" +
        "</div>" +
        '<label class="modal-label">原始事件</label><pre class="audit-json">' + F.esc(JSON.stringify(item, null, 2)) + "</pre>",
      confirmText: "关闭",
      onConfirm: async () => {}
    });
  }

  async function exportAudit() {
    try {
      const res = await QTApi.audit({
        limit: 500, offset: 0,
        action: QT.state.logsFilter.action,
        q: QT.state.logsFilter.q
      });
      const rows = [["id", "ts", "action", "entity", "actor", "detail", "request_id"]].concat(
        (res.items || []).map(a => [a.id, a.ts, a.action, a.entity, a.actor, a.detail, a.request_id])
      );
      const csv = rows.map(r => r.map(x => '"' + String(x == null ? "" : x).replace(/"/g, '""') + '"').join(",")).join("\r\n");
      QT.download("qt-audit-" + new Date().toISOString().slice(0, 10) + ".csv", "\ufeff" + csv, "text/csv;charset=utf-8");
      QT.ui.toast("审计日志已导出（最多 500 条）", "success");
    } catch (e) {
      QT.ui.toast("导出失败：" + e.message, "error");
    }
  }

  function setTheme(theme) {
    QT.state.theme = theme;
    localStorage.setItem("qt.theme", theme);
    document.body.classList.toggle("light", theme === "light");
    render();
    QT.ui.toast("已切换为" + (theme === "light" ? "浅色" : "深色") + "主题", "success");
  }

  function setRefresh(ms) {
    QT.state.refreshMs = Number(ms);
    localStorage.setItem("qt.refresh_ms", String(ms));
    startPolling();
    QT.ui.toast("刷新频率已设为 " + (ms / 1000) + " 秒", "success");
  }

  // ------------------------------------------------------------------ events
  function bind() {
    document.addEventListener("click", function (e) {
      const el = e.target.closest("[data-action]");
      if (!el) return;
      const action = el.getAttribute("data-action");
      if (action === "close-modal") return; // handled by modal
      if (action === "retry") { loadSnapshot(); return; }
      if (action === "set-symbol") {
        QT.state.symbol = el.getAttribute("data-symbol");
        QT.state.candles = null;
        if (QT.state.page === "market") loadCandles(true);
        else render();
        return;
      }
      if (action === "set-tf") {
        QT.state.tf = el.getAttribute("data-tf");
        QT.state.candles = null;
        loadCandles(true);
        return;
      }
      if (action === "set-side") {
        QT.state.ticket.side = el.getAttribute("data-side");
        invalidatePreview();
        render();
        return;
      }
      if (action === "reconnect-live") { QT.realtime.restart(); QT.ui.toast("正在重新连接实时通道", "info"); return; }
      if (action === "logout") { logoutSession(); return; }
      if (action === "show-auth") {
        if (!QT.state.auth.user) showLogin();
        else if (!QT.state.auth.unlocked) showUnlock();
        else showAccount();
        return;
      }
      if (action === "preview-order") { previewOrder(); return; }
      if (action === "submit-order") { if (requireAuth()) submitOrder(); return; }
      if (action === "modify-order") { modifyOrder(el.getAttribute("data-id")); return; }
      if (action === "partial-close") { partialClose(el.getAttribute("data-id")); return; }
      if (action === "close-position") { if (requireAuth()) closePosition(el.getAttribute("data-id")); return; }
      if (action === "flatten-all") { if (requireAuth()) flattenAll(); return; }
      if (action === "strategy") { if (requireAuth()) strategyAction(el.getAttribute("data-id"), el.getAttribute("data-op")); return; }
      if (action === "kill-switch") { if (requireRisk()) killSwitch(); return; }
      if (action === "reset-demo") { if (requireRisk()) resetDemo(); return; }
      if (action === "ack-alert") {
        if (!requireLogin()) return;
        QTApi.ackAlert(el.getAttribute("data-id")).then(async () => {
          QT.ui.toast("告警已确认", "success");
          await loadSnapshot();
        }).catch(err => QT.ui.toast("确认失败：" + err.message, "error"));
        return;
      }
      if (action === "export-audit") { exportAudit(); return; }
      if (action === "audit-prev") {
        const a = QT.state.auditData;
        a.offset = Math.max(0, a.offset - a.limit);
        loadAudit(false);
        return;
      }
      if (action === "audit-next") {
        const a = QT.state.auditData;
        if (a.offset + a.limit < a.total) { a.offset += a.limit; loadAudit(false); }
        return;
      }
      if (action === "audit-refresh") { loadAudit(false); return; }
      if (action === "audit-detail") { showAuditDetail(el.getAttribute("data-id")); return; }
      if (action === "set-theme") { setTheme(el.getAttribute("data-theme")); return; }
    });

    document.addEventListener("change", function (e) {
      const t = e.target;
      if (t.matches("[data-ticket]")) {
        const key = t.getAttribute("data-ticket");
        if (key === "symbol") {
          QT.state.ticket.symbol = t.value;
          const d = defaults(t.value);
          QT.state.ticket.price = QT.state.ticket.type === "limit" ? d.price : "";
          QT.state.ticket.sl = d.sl;
          QT.state.ticket.tp = d.tp;
          QT.state.candles = null;
          QT.state.lastPreview = null;
          render();
          return;
        }
        QT.state.ticket[key] = t.value;
        QT.state.lastPreview = null;
        invalidatePreview();
        if (key === "type") render();
        return;
      }
      if (t.matches('[data-setting="refresh"]')) { setRefresh(t.value); return; }
      if (t.matches('[data-filter="logs-action"]')) {
        QT.state.logsFilter.action = t.value;
        loadAudit(true);
        return;
      }
    });

    document.addEventListener("input", function (e) {
      const t = e.target;
      if (t.matches("[data-ticket]")) {
        QT.state.ticket[t.getAttribute("data-ticket")] = t.value;
        QT.state.lastPreview = null;
        invalidatePreview();
        return;
      }
      if (t.matches('[data-filter="logs-q"]')) {
        QT.state.logsFilter.q = t.value;
        clearTimeout(logsTimer);
        logsTimer = setTimeout(() => loadAudit(true), 250);
        return;
      }
      if (t.matches('[data-action="toggle-indicator"]')) {
        // handled by change; input fires first for checkboxes
        return;
      }
    });

    document.addEventListener("change", function (e) {
      const t = e.target;
      if (t.matches('[data-action="toggle-indicator"]')) {
        QT.state.indicators[t.getAttribute("data-ind")] = t.checked;
        const el = document.getElementById("marketChart");
        if (el && QT.state.candles) {
          QT.chart.candles(el, QT.state.candles, {
            light: QT.state.theme === "light",
            showEma20: QT.state.indicators.ema20,
            showEma50: QT.state.indicators.ema50,
            showBB: QT.state.indicators.bb
          });
        }
      }
    });

    window.addEventListener("hashchange", route);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") QT.ui.closeModal();
    });
    const menuBtn = document.getElementById("menuBtn");
    if (menuBtn) menuBtn.addEventListener("click", () => document.body.classList.toggle("nav-open"));
    document.querySelectorAll("#nav a").forEach(a => a.addEventListener("click", () => document.body.classList.remove("nav-open")));
    const refreshBtn = document.getElementById("refreshBtn");
    if (refreshBtn) refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      await loadSnapshot();
      if (QT.state.page === "market") await loadCandles(true);
      refreshBtn.disabled = false;
      QT.ui.toast("已刷新", "success");
    });
    const killBtn = document.getElementById("killBtn");
    if (killBtn) killBtn.addEventListener("click", killSwitch);
    const mobileEmergency = document.getElementById("mobileEmergency");
    if (mobileEmergency) mobileEmergency.addEventListener("click", () => { if (requireAuth()) flattenAll(); });
    const authBtn = document.getElementById("authBtn");
    if (authBtn) authBtn.addEventListener("click", () => {
      if (QT.state.auth.offline) { QT.ui.toast("离线演示模式：操作仅影响本地", "warn"); return; }
      if (!QT.state.auth.user) showLogin();
      else if (QT.state.auth.role === "viewer") showAccount();
      else if (!QT.state.auth.unlocked) showUnlock();
      else showAccount();
    });
  }

  function clock() {
    const el = document.getElementById("clock");
    if (!el) return;
    const d = new Date();
    const p = n => String(n).padStart(2, "0");
    el.textContent = p(d.getUTCHours()) + ":" + p(d.getUTCMinutes()) + ":" + p(d.getUTCSeconds()) + " UTC";
  }

  async function init() {
    document.body.classList.toggle("light", QT.state.theme === "light");
    bind();
    clock();
    setInterval(clock, 1000);
    await restoreAuth();
    QT.state.loading = true;
    route();
    await loadSnapshot();
    connectLive();
    startPolling();
    if (QT.state.page === "market") loadCandles();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
