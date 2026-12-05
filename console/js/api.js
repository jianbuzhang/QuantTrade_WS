/* API client with automatic offline fallback to QTMock. */
(function () {
  "use strict";
  const BASE = "/api/v1";
  let online = false;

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
    const opts = Object.assign({ headers: { "Content-Type": "application/json" } }, options || {});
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
    isOnline: () => online,
    mode: () => (online ? "api" : "offline"),
    snapshot: () => withFallback(() => request("/snapshot"), () => QTMock.snapshot()),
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
    closePosition: (id) => withFallback(
      () => request("/positions/" + encodeURIComponent(id) + "/close", { method: "POST", body: JSON.stringify({ reason: "manual close from console" }) }),
      () => QTMock.closePosition(id)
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
