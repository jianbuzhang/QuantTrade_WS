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
      () => request("/positions/flatten-all", { method: "POST", body: JSON.stringify({ reason: "flatten all from console" }) }),
      () => QTMock.flattenAll()
    ),
    strategyAction: (id, action) => withFallback(
      () => request("/strategies/" + encodeURIComponent(id) + "/action", { method: "POST", body: JSON.stringify({ action }) }),
      () => QTMock.strategyAction(id, action)
    ),
    killSwitch: (confirm, reason) => withFallback(
      () => request("/risk/kill-switch", { method: "POST", body: JSON.stringify({ confirm, reason }) }),
      () => QTMock.killSwitch(confirm, reason)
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
