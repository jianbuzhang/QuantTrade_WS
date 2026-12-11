/* API client with automatic offline fallback to QTMock. */
(function () {
  "use strict";
  const BASE = "/api/v1";
  let online = false;

  function token() {
    try { return sessionStorage.getItem("qt.token") || ""; } catch (e) { return ""; }
  }
  function setToken(value) {
    try { if (value) sessionStorage.setItem("qt.token", value); else sessionStorage.removeItem("qt.token"); } catch (e) {}
  }
  function authHeaders() {
    const t = token();
    return t ? { Authorization: "Bearer " + t } : {};
  }

  function isOffline() {
    return location.protocol === "file:" || !online;
  }

  async function request(path, options) {
    if (location.protocol === "file:") {
      online = false;
      const e = new Error("offline");
      e.offline = true;
      throw e;
    }
    const opts = Object.assign({}, options || {});
    opts.headers = Object.assign({ "Content-Type": "application/json" }, authHeaders(), (options && options.headers) || {});
    let res;
    try {
      res = await fetch(BASE + path, opts);
    } catch (e) {
      online = false;
      const err = new Error("无法连接 BFF，已切换到离线演示模式");
      err.offline = true;
      throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      const detail = data && data.detail;
      const message = typeof detail === "string" ? detail : (detail && detail.message) || ("HTTP " + res.status);
      const err = new Error(message);
      err.http = true;
      err.status = res.status;
      err.detail = detail;
      online = true;
      throw err;
    }
    online = true;
    return data;
  }

  async function requestText(path, options) {
    if (location.protocol === "file:") {
      online = false;
      const e = new Error("offline");
      e.offline = true;
      throw e;
    }
    const opts = Object.assign({}, options || {});
    opts.headers = Object.assign({}, authHeaders(), (options && options.headers) || {});
    let res;
    try {
      res = await fetch(BASE + path, opts);
    } catch (e) {
      online = false;
      const err = new Error("无法连接 BFF，已切换到离线演示模式");
      err.offline = true;
      throw err;
    }
    if (!res.ok) {
      const err = new Error("HTTP " + res.status);
      err.http = true;
      err.status = res.status;
      online = true;
      throw err;
    }
    online = true;
    return res.text();
  }

  function mockAuditItems() {
    return (QTMock.auditQuery({ limit: 500 }).items) || [];
  }

  function csvCell(value) {
    return '"' + String(value == null ? "" : value).replace(/"/g, '""') + '"';
  }

  function mockAuditCsv(params) {
    const items = mockAuditItems();
    const rows = [["seq", "id", "ts", "actor", "ip", "action", "entity", "detail", "request_id", "before", "after", "prev_hash", "hash"]]
      .concat(items.map(a => [a.seq || "", a.id, a.ts, a.actor, a.ip || "", a.action, a.entity, a.detail, a.request_id, "", "", "", ""]));
    return "\ufeff" + rows.map(r => r.map(csvCell).join(",")).join("\r\n");
  }

  async function withFallback(call, fallback) {
    try {
      return await call();
    } catch (e) {
      if (e.http) throw e;
      return fallback();
    }
  }

  window.QTApi = {
    token,
    setToken,
    isOnline: () => online,
    login: (username, password) => request("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
    verifyTotp: (preToken, code) => request("/auth/totp", { method: "POST", body: JSON.stringify({ pre_token: preToken, code }) }),
    totpPreview: (username) => request("/auth/totp-preview?username=" + encodeURIComponent(username)),
    me: () => request("/auth/me"),
    unlock: (code) => request("/auth/unlock", { method: "POST", body: JSON.stringify({ code }) }),
    logout: () => request("/auth/logout", { method: "POST" }),
    mode: () => (online ? "api" : "offline"),
    snapshot: () => withFallback(() => request("/snapshot"), () => QTMock.snapshot()),
    audit: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/audit" + (qs ? "?" + qs : "")),
        () => QTMock.auditQuery(params || {})
      );
    },
    auditDetail: (id) => withFallback(
      () => request("/audit/" + encodeURIComponent(id)),
      () => mockAuditItems().find(x => x.id === id) || null
    ),
    auditVerify: () => withFallback(
      () => request("/audit/verify"),
      () => {
        const items = mockAuditItems();
        return { ok: true, checked: items.length, total: items.length, broken_at: null, reason: null, head_seq: items.length, head_hash: null, key_source: "offline" };
      }
    ),
    auditReplay: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/audit/replay" + (qs ? "?" + qs : "")),
        () => {
          let items = mockAuditItems();
          if (params && params.entity) items = items.filter(x => x.entity === params.entity);
          if (params && params.action && params.action !== "all") items = items.filter(x => String(x.action).indexOf(params.action) === 0);
          items = items.slice().reverse();
          return { entity: params && params.entity || null, action: params && params.action || "all", total: items.length, items: items };
        }
      );
    },
    auditExport: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => requestText("/audit/export" + (qs ? "?" + qs : "")),
        () => mockAuditCsv(params || {})
      );
    },
    omsAuditSummary: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/oms/audit/summary" + (qs ? "?" + qs : "")),
        () => QTMock.omsAuditSummary()
      );
    },
    orderReplay: (id) => withFallback(
      () => request("/oms/orders/" + encodeURIComponent(id) + "/replay"),
      () => QTMock.orderReplay(id)
    ),
    accountSync: () => withFallback(
      () => request("/account/sync"),
      () => QTMock.accountSync()
    ),
    accountSyncNow: () => withFallback(
      () => request("/account/sync", { method: "POST" }),
      () => QTMock.accountSyncNow()
    ),
    logs: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/logs" + (qs ? "?" + qs : "")),
        () => QTMock.logs(params || {})
      );
    },
    logsSchema: () => withFallback(
      () => request("/logs/schema"),
      () => QTMock.logsSchema()
    ),
    alertDispatch: () => withFallback(
      () => request("/alerts/dispatch"),
      () => QTMock.alertDispatch()
    ),
    testAlert: (level) => withFallback(
      () => request("/alerts/test?level=" + encodeURIComponent(level || "P1"), { method: "POST" }),
      () => QTMock.testAlert(level || "P1")
    ),
    runbooks: () => withFallback(
      () => request("/runbooks"),
      () => QTMock.runbooks()
    ),
    runbookCoverage: () => withFallback(
      () => request("/runbooks/coverage"),
      () => QTMock.runbookCoverage()
    ),
    alertRunbook: (id) => withFallback(
      () => request("/alerts/" + encodeURIComponent(id) + "/runbook"),
      () => QTMock.alertRunbook(id)
    ),
    drillRunbook: (id) => withFallback(
      () => request("/runbooks/" + encodeURIComponent(id) + "/drill", { method: "POST" }),
      () => QTMock.drillRunbook(id)
    ),
    idempotencySummary: () => withFallback(
      () => request("/idempotency"),
      () => QTMock.idempotencySummary()
    ),
    recovery: () => withFallback(
      () => request("/recovery"),
      () => QTMock.recovery()
    ),
    recoveryCheck: () => withFallback(
      () => request("/recovery/check", { method: "POST" }),
      () => QTMock.recovery()
    ),
    drills: () => withFallback(
      () => request("/drills"),
      () => QTMock.drills()
    ),
    runDrill: (scenario) => withFallback(
      () => request("/drills/" + encodeURIComponent(scenario), { method: "POST" }),
      () => QTMock.runDrill(scenario)
    ),
    dailyReport: (date) => withFallback(
      () => request("/reports/daily" + (date ? "?date=" + encodeURIComponent(date) : "")),
      () => QTMock.dailyReport(date)
    ),
    sendDailyReport: (date) => withFallback(
      () => request("/reports/daily/send" + (date ? "?date=" + encodeURIComponent(date) : ""), { method: "POST" }),
      () => QTMock.sendDailyReport(date)
    ),
    riskDecisions: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/risk/decisions" + (qs ? "?" + qs : "")),
        () => QTMock.riskDecisions(params || {})
      );
    },
    replayRiskDecision: (id) => withFallback(
      () => request("/risk/decisions/" + encodeURIComponent(id) + "/replay", { method: "POST" }),
      () => QTMock.replayRiskDecision(id)
    ),
    riskDrills: () => withFallback(
      () => request("/risk/drills"),
      () => QTMock.riskDrills()
    ),
    runRiskDrill: (scenario) => withFallback(
      () => request("/risk/drills/" + encodeURIComponent(scenario), { method: "POST" }),
      () => QTMock.runRiskDrill(scenario)
    ),
    governanceBoard: () => withFallback(
      () => request("/governance/board"),
      () => QTMock.governanceBoard()
    ),
    freezeStatus: () => withFallback(
      () => request("/deployment/freeze"),
      () => QTMock.freezeStatus()
    ),
    freezeDeployment: () => withFallback(
      () => request("/deployment/freeze", { method: "POST" }),
      () => QTMock.freezeDeployment()
    ),
    riskParameters: () => withFallback(
      () => request("/risk/parameters"),
      () => QTMock.riskParameters()
    ),
    positionSize: (payload) => withFallback(
      () => request("/risk/position-size", { method: "POST", body: JSON.stringify(payload) }),
      () => QTMock.positionSize(payload)
    ),
    resetBreakers: () => withFallback(
      () => request("/risk/breakers/reset", { method: "POST" }),
      () => QTMock.resetBreakers()
    ),
    dataOverview: () => withFallback(
      () => request("/data/overview"),
      () => QTMock.dataOverview()
    ),
    generateData: () => withFallback(
      () => request("/data/generate?symbol=XAUUSD&timeframe=M1", { method: "POST" }),
      () => QTMock.generateData()
    ),
    rebuildCosts: () => withFallback(
      () => request("/data/costs/rebuild", { method: "POST" }),
      () => QTMock.rebuildCosts()
    ),
    auditArchives: () => withFallback(
      () => request("/audit/archives"),
      () => ({ items: [] })
    ),
    archiveAudit: (date) => withFallback(
      () => request("/audit/archive" + (date ? "?date=" + encodeURIComponent(date) : ""), { method: "POST" }),
      () => ({ manifest: { date: date || "offline", count: 0 } })
    ),
    verifyAuditArchive: (date) => withFallback(
      () => request("/audit/archives/" + encodeURIComponent(date) + "/verify"),
      () => ({ ok: true, date: date, count: 0, reason: null })
    ),
    ledgerDaily: (date) => withFallback(
      () => request("/ledger/daily" + (date ? "?date=" + encodeURIComponent(date) : "")),
      () => ({ date: date || "", schema_version: 0, orders_created: 0, orders_filled: 0, fills: 0, closed_qty: 0, realized: 0, positions_opened: 0, positions_closed: 0 })
    ),
    reconcile: () => withFallback(
      () => request("/reconcile"),
      () => ({ ok: true, source: "offline", checked_at: null, orders_checked: 0, positions_checked: 0, audit_ok: true, schema_version: 0, diffs: [] })
    ),
    runReconcile: () => withFallback(
      () => request("/reconcile/run", { method: "POST" }),
      () => ({ ok: true, source: "offline", diffs: [] })
    ),
    ledgerSummary: () => withFallback(
      () => request("/ledger/summary"),
      () => {
        const snap = QTMock.snapshot();
        const byStatus = {};
        snap.orders.forEach(o => { byStatus[o.status] = (byStatus[o.status] || 0) + 1; });
        return {
          mode: "offline",
          orders: { total: snap.orders.length, by_status: byStatus },
          fills: { total: 0, by_kind: {}, realized: 0, closed_qty: 0 },
          positions: { total: snap.positions.length, open: snap.positions.length, closed: 0, by_status: { OPEN: snap.positions.length } },
          counts: { orders: snap.orders.length, fills: 0, positions: snap.positions.length, order_events: 0 }
        };
      }
    ),
    ledgerVerify: () => withFallback(
      () => request("/ledger/verify"),
      () => ({ ok: true, orders_checked: 0, positions_checked: 0, diffs: [], counts: { orders: 0, fills: 0, positions: 0, order_events: 0 } })
    ),
    ledgerOrders: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/ledger/orders" + (qs ? "?" + qs : "")),
        () => ({ items: [], total: 0, limit: 50, offset: 0 })
      );
    },
    ledgerFills: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/ledger/fills" + (qs ? "?" + qs : "")),
        () => ({ items: [], total: 0, limit: 50, offset: 0 })
      );
    },
    ledgerPositions: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/ledger/positions" + (qs ? "?" + qs : "")),
        () => ({ items: [], total: 0, limit: 50, offset: 0 })
      );
    },
    candles: (symbol, tf) => withFallback(
      () => request("/candles?symbol=" + encodeURIComponent(symbol) + "&tf=" + encodeURIComponent(tf)),
      () => QTMock.candles(symbol, tf, 90)
    ),
    preview: (payload) => withFallback(
      () => request("/orders/preview", { method: "POST", body: JSON.stringify(payload) }),
      () => QTMock.preview(payload)
    ),
    place: (payload) => withFallback(
      () => request("/orders", { method: "POST", body: JSON.stringify(payload) }),
      () => QTMock.place(payload)
    ),
    cancelOrder: (id) => withFallback(
      () => request("/orders/" + encodeURIComponent(id) + "/cancel", { method: "POST" }),
      () => QTMock.cancelOrder(id)
    ),
    modifyOrder: (id, payload) => withFallback(
      () => request("/orders/" + encodeURIComponent(id) + "/modify", { method: "POST", body: JSON.stringify(payload) }),
      () => QTMock.modifyOrder(id, payload)
    ),
    closePosition: (id, qty) => withFallback(
      () => request("/positions/" + encodeURIComponent(id) + "/close", { method: "POST", body: JSON.stringify({ reason: "manual close from console", qty: qty == null ? null : Number(qty) }) }),
      () => QTMock.closePosition(id, qty)
    ),
    flattenAll: () => withFallback(
      () => request("/positions/flatten-all", { method: "POST", body: JSON.stringify({ confirm: "FLATTEN", reason: "flatten all from console" }) }),
      () => ({ approval: { id: "APR-OFFLINE-FLATTEN", action: "FLATTEN_ALL", status: "PENDING" }, message: "离线演示：已创建全平复核申请" })
    ),
    strategyAction: (id, action) => withFallback(
      () => request("/strategies/" + encodeURIComponent(id) + "/action", { method: "POST", body: JSON.stringify({ action }) }),
      () => QTMock.strategyAction(id, action)
    ),
    killSwitch: (confirm, reason) => withFallback(
      () => request("/risk/kill-switch", { method: "POST", body: JSON.stringify({ confirm, reason }) }),
      () => QTMock.killSwitch(confirm, reason)
    ),
    requestApproval: (payload) => withFallback(
      () => request("/approvals", { method: "POST", body: JSON.stringify(payload) }),
      () => ({ approval: { id: "APR-OFFLINE", action: payload.action || "KILL_SWITCH", status: "PENDING", requested_by: "offline", reason: payload.reason || "" }, message: "离线演示：已创建复核申请" })
    ),
    approvals: (params) => {
      const qs = new URLSearchParams(params || {}).toString();
      return withFallback(
        () => request("/approvals" + (qs ? "?" + qs : "")),
        () => ({ items: [] })
      );
    },
    approveApproval: (id, payload) => withFallback(
      () => request("/approvals/" + encodeURIComponent(id) + "/approve", { method: "POST", body: JSON.stringify(payload) }),
      () => ({ approval: { id: id, status: "EXECUTED", decided_by: "offline" }, message: "离线演示：已复核执行", result: QTMock.killSwitch("KILL", "offline approval") })
    ),
    rejectApproval: (id, payload) => withFallback(
      () => request("/approvals/" + encodeURIComponent(id) + "/reject", { method: "POST", body: JSON.stringify(payload) }),
      () => ({ approval: { id: id, status: "REJECTED" }, message: "离线演示：已驳回" })
    ),
    ackAlert: (id) => withFallback(
      () => request("/alerts/" + encodeURIComponent(id) + "/ack", { method: "POST" }),
      () => QTMock.ackAlert(id)
    ),
    reset: () => withFallback(
      () => request("/demo/reset", { method: "POST" }),
      () => QTMock.resetDemo()
    )
  };
})();
