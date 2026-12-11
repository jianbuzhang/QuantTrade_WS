/* Shared state, formatting and UI helpers. */
(function () {
  "use strict";
  const QT = window.QT = window.QT || {};

  const savedTheme = localStorage.getItem("qt.theme") || "dark";
  const savedRefresh = parseInt(localStorage.getItem("qt.refresh_ms") || "2000", 10);

  QT.state = {
    snapshot: null,
    page: "overview",
    symbol: "XAUUSD",
    tf: "H1",
    indicators: { ema20: true, ema50: true, bb: true, volume: true, atr: false, adx: false },
    chartView: { zoom: 1, offset: 0 },
    ticket: { symbol: "XAUUSD", side: "buy", qty: 0.5, type: "market", price: "", sl: "2638.00", tp: "2665.00", deviation: 0.3 },
    lastPreview: null,
    previewing: false,
    submitting: false,
    apiOnline: false,
    loading: true,
    error: null,
    refreshMs: Number.isFinite(savedRefresh) ? savedRefresh : 2000,
    theme: savedTheme,
    lastRefresh: null,
    stream: "off",
    transport: "",
    streamSeq: null,
    streamRevision: null,
    streamReconnects: 0,
    wsLatencyMs: null,
    candles: null,
    logsFilter: { q: "", action: "all" },
    auditData: { items: [], total: 0, limit: 25, offset: 0, loading: false, loaded: false },
    auditIntegrity: null,
    ledgerData: { summary: null, fills: [], verify: null, loading: false, loaded: false },
    omsAudit: { summary: null, loading: false, loaded: false },
    appLogs: { items: [], total: 0, limit: 30, offset: 0, level: "all", q: "", schema: null, loading: false, loaded: false },
    reportData: { report: null, loading: false, loaded: false },
    freezeData: { manifest: null, loading: false, loaded: false },
    dataPlatform: { overview: null, loading: false, loaded: false },
    governance: { board: null, loading: false, loaded: false },
    archiveData: { items: [], loading: false, loaded: false },
    modal: null,
    auth: { token: "", user: null, role: null, name: null, unlocked: false, offline: false, ready: false, expiresAt: null, preauth: null }
  };

  QT.auth = {
    canTrade() {
      return QT.state.auth.offline || QT.state.auth.unlocked;
    },
    canRisk() {
      return QT.state.auth.offline || (QT.state.auth.role === "risk" && QT.state.auth.unlocked);
    },
    canApprove() {
      const a = QT.state.auth;
      return a.role === "approver" || (a.role === "risk" && a.unlocked);
    },
    isLoggedIn() {
      return !!QT.state.auth.user;
    },
    label() {
      const a = QT.state.auth;
      if (a.offline) return "离线演示";
      if (!a.user) return "只读";
      if (a.role === "viewer") return "viewer · 只读";
      if (a.role === "approver") return "approver · 复核";
      return a.role + (a.unlocked ? " · 交易中" : " · 未解锁");
    }
  };

  QT.pages = [
    { id: "overview", label: "总览", icon: "▦", title: "总览驾驶舱", sub: "净值、盈亏、持仓、策略与通讯一屏总览" },
    { id: "flow", label: "业务流", icon: "⌗", title: "系统业务流", sub: "全局架构、端到端业务流与实时节点状态" },
    { id: "market", label: "行情", icon: "⌁", title: "行情与图表", sub: "四品种自选、多周期 K 线、指标与点差" },
    { id: "account", label: "账户", icon: "▤", title: "账户与持仓", sub: "保证金、净敞口、相关性与持仓明细" },
    { id: "trade", label: "交易", icon: "⇄", title: "订单与交易", sub: "手动下单、风险预览、订单簿与一键全平" },
    { id: "strategies", label: "策略", icon: "◈", title: "策略中心", sub: "运行状态、最近信号、参数版本与干预" },
    { id: "risk", label: "风险", icon: "⚠", title: "风险中心", sub: "限额使用、风险桶、熔断与 Kill Switch" },
    { id: "connectivity", label: "通讯", icon: "⌘", title: "通讯与执行质量", sub: "网关心跳、Tick 年龄、延迟、拒单与滑点" },
    { id: "logs", label: "日志", icon: "▥", title: "监控与审计", sub: "结构化日志、告警与操作回放" },
    { id: "settings", label: "设置", icon: "⚙", title: "设置与系统", sub: "主题、刷新频率、模块状态与文档入口" },
    { id: "governance", label: "治理", icon: "▦", title: "迭代治理看板", sub: "任务实现、风险登记、ADR 与发布状态" }
  ];

  const fmt = {
    esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); },
    num(v, d) {
      if (v == null || Number.isNaN(Number(v))) return "—";
      const n = Number(v);
      return n.toLocaleString("en-US", { minimumFractionDigits: d == null ? 2 : d, maximumFractionDigits: d == null ? 2 : d });
    },
    money(v, withSign) {
      if (v == null || Number.isNaN(Number(v))) return "—";
      const n = Number(v);
      const sign = withSign && n > 0 ? "+" : "";
      return sign + (n < 0 ? "-" : "") + "$" + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    },
    pct(v, d) {
      if (v == null || Number.isNaN(Number(v))) return "—";
      return Number(v).toFixed(d == null ? 2 : d) + "%";
    },
    price(v, digits) {
      if (v == null || Number.isNaN(Number(v))) return "—";
      return Number(v).toLocaleString("en-US", { minimumFractionDigits: digits == null ? 2 : digits, maximumFractionDigits: digits == null ? 2 : digits });
    },
    cls(v) { return Number(v) > 0 ? "pos" : Number(v) < 0 ? "neg" : "flat"; },
    sign(v) { return Number(v) > 0 ? "+" : ""; },
    ts(iso) { if (!iso) return "—"; const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleTimeString("zh-CN", { hour12: false }); },
    date(iso) { if (!iso) return "—"; const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString("zh-CN", { hour12: false }); },
    ago(iso) {
      if (!iso) return "—";
      const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
      if (s < 60) return s + " 秒前";
      if (s < 3600) return Math.floor(s / 60) + " 分钟前";
      return Math.floor(s / 3600) + " 小时前";
    },
    priceDigits(symbol) {
      return symbol === "XAUUSD" ? 2 : 5;
    }
  };

  const ui = {
    toast(message, type) {
      const root = document.getElementById("toastRoot");
      if (!root) return;
      const el = document.createElement("div");
      el.className = "toast " + (type || "info");
      el.innerHTML = '<span class="toast-dot"></span><span>' + fmt.esc(message) + "</span>";
      root.appendChild(el);
      setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 250); }, 3600);
    },
    closeModal() {
      const root = document.getElementById("modalRoot");
      if (root) root.innerHTML = "";
      QT.state.modal = null;
    },
    modal(opts) {
      const root = document.getElementById("modalRoot");
      if (!root) return;
      const danger = !!opts.danger;
      const requireText = opts.requireText || "";
      root.innerHTML =
        '<div class="modal-backdrop" data-action="close-modal">' +
          '<div class="modal" role="dialog" aria-modal="true" data-stop="1">' +
            '<div class="modal-head"><h3>' + fmt.esc(opts.title) + '</h3><button class="icon-btn" data-action="close-modal" aria-label="关闭">×</button></div>' +
            '<div class="modal-body">' + (opts.body || "") + "</div>" +
            (requireText
              ? '<div class="modal-field"><label>输入 <b>' + fmt.esc(requireText) + '</b> 确认</label><input id="modalConfirmInput" autocomplete="off" placeholder="' + fmt.esc(requireText) + '"></div>'
              : "") +
            '<div class="modal-actions">' +
              '<button class="btn ghost" data-action="close-modal">取消</button>' +
              '<button class="btn ' + (danger ? "danger" : "primary") + '" id="modalConfirmBtn" ' + (requireText ? "disabled" : "") + ">" + fmt.esc(opts.confirmText || "确认") + "</button>" +
            "</div>" +
          "</div>" +
        "</div>";
      QT.state.modal = opts;
      const input = document.getElementById("modalConfirmInput");
      const btn = document.getElementById("modalConfirmBtn");
      if (input && btn) {
        input.focus();
        input.addEventListener("input", () => { btn.disabled = input.value.trim().toUpperCase() !== requireText.toUpperCase(); });
        input.addEventListener("keydown", e => { if (e.key === "Enter" && !btn.disabled) btn.click(); });
      }
      if (btn) {
        btn.addEventListener("click", async () => {
          if (btn.disabled) return;
          btn.disabled = true;
          btn.textContent = "处理中…";
          try {
            await opts.onConfirm();
            ui.closeModal();
          } catch (err) {
            btn.disabled = false;
            btn.textContent = opts.confirmText || "确认";
            ui.toast(err.message || "操作失败", "error");
          }
        });
      }
      root.querySelectorAll('[data-action="close-modal"]').forEach(el => {
        el.addEventListener("click", e => { if (e.target === el || el.tagName === "BUTTON") ui.closeModal(); });
      });
    }
  };

  function download(filename, text, mime) {
    const blob = new Blob([text], { type: mime || "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  QT.fmt = fmt;
  QT.ui = ui;
  QT.download = download;
})();
