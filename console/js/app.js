/* Application shell: routing, data refresh, actions and event binding. */
(function () {
  "use strict";
  const QT = window.QT;
  const F = QT.fmt;
  let pollTimer = null;
  let candleReq = 0;
  let logsTimer = null;
  let appLogsTimer = null;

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
      authBtn.textContent = a.offline ? "本地模式" : !a.user ? "登录" : (a.role === "viewer" || a.role === "approver") ? "账户" : !a.unlocked ? "解锁交易" : "账户";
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
    if (ver) ver.textContent = "v" + (s ? s.meta.version : "0.42.0") + " · SIM";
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
      if (!QT.state.auditIntegrity) {
        QTApi.auditVerify().then(integrity => {
          QT.state.auditIntegrity = integrity;
          if (QT.state.page === "logs") render();
        }).catch(() => {});
      }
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

  async function loadLedger(force) {
    const data = QT.state.ledgerData;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      const [summary, fills] = await Promise.all([
        QTApi.ledgerSummary(),
        QTApi.ledgerFills({ limit: 8 })
      ]);
      data.summary = summary;
      data.fills = fills.items || [];
      if (!data.verify) {
        try { data.verify = await QTApi.ledgerVerify(); } catch (e) { /* keep unverified badge */ }
      }
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "logs") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      QT.ui.toast("交易账本加载失败：" + e.message, "error");
      if (QT.state.page === "logs") render();
    }
  }
  async function loadArchives(force) {
    const data = QT.state.archiveData;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      const res = await QTApi.auditArchives();
      data.items = res.items || [];
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "logs") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
    }
  }
  QT.loadArchives = loadArchives;

  async function loadOmsAudit(force) {
    const data = QT.state.omsAudit;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      data.summary = await QTApi.omsAuditSummary({ limit: 100 });
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "logs") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      if (QT.state.page === "logs") render();
      QT.ui.toast("OMS 审计加载失败：" + e.message, "error");
    }
  }
  QT.loadOmsAudit = loadOmsAudit;

  async function loadAppLogs(force) {
    const data = QT.state.appLogs;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      if (!data.schema) {
        try { data.schema = await QTApi.logsSchema(); } catch (e) { /* keep optional schema */ }
      }
      const res = await QTApi.logs({
        limit: data.limit,
        offset: data.offset,
        level: data.level,
        q: data.q
      });
      data.items = res.items || [];
      data.total = res.total || 0;
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "logs") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      if (QT.state.page === "logs") render();
      QT.ui.toast("结构化日志加载失败：" + e.message, "error");
    }
  }
  QT.loadAppLogs = loadAppLogs;

  async function loadReport(force) {
    const data = QT.state.reportData;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      data.report = await QTApi.dailyReport();
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "logs" || QT.state.page === "settings") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      QT.ui.toast("日报加载失败：" + e.message, "error");
    }
  }
  QT.loadReport = loadReport;

  async function sendReport() {
    try {
      const res = await QTApi.sendDailyReport();
      QT.ui.toast("日报已发送 · 送达 " + (res.deliveries || []).length + " 个通道", "success");
      await loadReport(true);
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("日报发送失败：" + e.message, "error");
    }
  }

  async function checkRecovery() {
    try {
      const res = await QTApi.recoveryCheck();
      QT.ui.toast(res.ok ? "恢复检查通过 · " + res.restore_seconds + "s" : "恢复检查失败", res.ok ? "success" : "error");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("恢复检查失败：" + e.message, "error");
    }
  }

  async function runDisasterDrill(scenario) {
    try {
      const res = await QTApi.runDrill(scenario);
      QT.ui.toast("灾备演练 " + res.drill.title + "：" + res.drill.status, res.drill.ok ? "success" : "error");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("灾备演练失败：" + e.message, "error");
    }
  }

  async function loadFreeze(force) {
    const data = QT.state.freezeData;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      data.manifest = await QTApi.freezeStatus();
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "settings") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      QT.ui.toast("冻结清单加载失败：" + e.message, "error");
    }
  }
  QT.loadFreeze = loadFreeze;

  async function loadGovernance(force) {
    const data = QT.state.governance;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      data.board = await QTApi.governanceBoard();
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "governance") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      QT.ui.toast("治理看板加载失败：" + e.message, "error");
    }
  }
  QT.loadGovernance = loadGovernance;

  async function loadDataPlatform(force) {
    const data = QT.state.dataPlatform;
    if (data.loading) return;
    if (data.loaded && !force) return;
    data.loading = true;
    try {
      data.overview = await QTApi.dataOverview();
      data.loaded = true;
      data.loading = false;
      if (QT.state.page === "settings") render();
    } catch (e) {
      data.loading = false;
      data.loaded = true;
      QT.ui.toast("数据平台加载失败：" + e.message, "error");
    }
  }
  QT.loadDataPlatform = loadDataPlatform;

  async function generateData() {
    try {
      const res = await QTApi.generateData();
      QT.ui.toast("SIM 数据已生成：" + res.dataset.rows + " 行", "success");
      await loadDataPlatform(true);
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("生成数据失败：" + e.message, "error");
    }
  }

  async function rebuildCosts() {
    try {
      const res = await QTApi.rebuildCosts();
      QT.ui.toast("成本数据已入库：" + res.costs.rows + " 个品种", "success");
      await loadDataPlatform(true);
    } catch (e) {
      QT.ui.toast("成本入库失败：" + e.message, "error");
    }
  }

  async function freezeDeployment() {
    try {
      const res = await QTApi.freezeDeployment();
      QT.ui.toast(res.manifest.ready ? "模拟盘部署已冻结" : "冻结检查未通过", res.manifest.ready ? "success" : "error");
      await loadFreeze(true);
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("冻结失败：" + e.message, "error");
    }
  }

  async function runRiskDrill(scenario) {
    try {
      const res = await QTApi.runRiskDrill(scenario);
      QT.ui.toast("风控演练 " + res.drill.title + "：" + res.drill.status, res.drill.ok ? "success" : "error");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("风控演练失败：" + e.message, "error");
    }
  }

  async function resetRiskBreakers() {
    try {
      await QTApi.resetBreakers();
      QT.ui.toast("账户级熔断已复位", "success");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("熔断复位失败：" + e.message, "error");
    }
  }

  async function replayRiskDecision(decisionId) {    try {
      const res = await QTApi.replayRiskDecision(decisionId);
      const diffs = (res.diffs || []).map(d => '<div class="check-row fail"><span class="check-icon">×</span><span>' + F.esc(d.rule) + " · " + F.esc(d.original) + " → " + F.esc(d.replay) + "</span></div>").join("");
      QT.ui.modal({
        title: "风控决策回放 · " + F.esc(decisionId),
        body: '<div class="info-list two">' +
          '<div><span>原始结果</span><b class="' + (res.original.ok ? "pos" : "neg") + '">' + (res.original.ok ? "通过" : "拒绝") + "</b></div>" +
          '<div><span>回放结果</span><b class="' + (res.replay.ok ? "pos" : "neg") + '">' + (res.replay.ok ? "通过" : "拒绝") + "</b></div>" +
          '<div><span>一致性</span><b class="' + (res.same_result ? "pos" : "neg") + '">' + (res.same_result ? "一致" : "存在差异") + "</b></div>" +
          '<div><span>审计 ID</span><b class="mono tiny">' + F.esc(res.original.audit_id || "—") + "</b></div>" +
        "</div>" + (diffs || '<div class="check-row pass"><span class="check-icon">✓</span><span>规则结果与原始决策一致</span></div>'),
        confirmText: "关闭",
        onConfirm: async () => {}
      });
    } catch (e) {
      QT.ui.toast("风控回放失败：" + e.message, "error");
    }
  }

  async function syncAccount() {
    try {
      const res = await QTApi.accountSyncNow();
      QT.ui.toast(
        res.ok ? "账户同步完成，偏差 " + F.pct(res.drift_pct) : "账户同步偏差 " + F.pct(res.drift_pct) + "，已暂停下单",
        res.ok ? "success" : "error"
      );
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("账户同步失败：" + e.message, "error");
    }
  }

  async function sendTestAlert() {
    try {
      const res = await QTApi.testAlert("P1");
      const delivery = res.alert && res.alert.delivery ? res.alert.delivery : {};
      QT.ui.toast(
        "测试告警已发送 · 送达 " + (delivery.delivered || 0) + " · 跳过 " + (delivery.skipped || 0),
        delivery.ok ? "success" : "error"
      );
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("测试告警失败：" + e.message, "error");
    }
  }

  async function showAlertRunbook(alertId) {
    if (!alertId) return;
    let res;
    try {
      res = await QTApi.alertRunbook(alertId);
    } catch (e) {
      QT.ui.toast("Runbook 加载失败：" + e.message, "error");
      return;
    }
    const alert = res.alert || {};
    const runbook = res.runbook;
    if (!runbook) {
      QT.ui.toast("该告警暂无匹配 Runbook", "warn");
      return;
    }
    const steps = (runbook.steps || []).map((step, index) =>
      '<div class="check-row pass"><span class="check-icon">' + (index + 1) + "</span><span><b>" + F.esc(step.action) + "</b><br><span class=\"small muted\">验证：" + F.esc(step.verify) + "</span></span></div>"
    ).join("");
    QT.ui.modal({
      title: "Runbook 处置 · " + F.esc(alert.title || alertId),
      body:
        '<div class="confirm-grid">' +
          '<div><span>告警级别</span><b>' + F.esc(alert.level || "—") + "</b></div>" +
          '<div><span>Runbook</span><b class="mono">' + F.esc(runbook.id) + "</b></div>" +
          '<div><span>负责人</span><b>' + F.esc(runbook.owner || "—") + "</b></div>" +
          '<div><span>复核时限</span><b>' + F.esc(runbook.review_minutes || "—") + " 分钟</b></div>" +
        "</div>" +
        '<div class="hint">' + F.esc(runbook.title) + "</div>" +
        steps +
        '<label class="modal-label">回滚策略</label><div class="small">' + F.esc(runbook.rollback || "—") + "</div>" +
        '<label class="modal-label" style="margin-top:10px">升级策略</label><div class="small">' + F.esc(runbook.escalation || "—") + "</div>" +
        '<div class="security-actions"><button class="btn tiny ghost" data-action="runbook-drill" data-id="' + F.esc(runbook.id) + '" ' + (QT.auth.canRisk() ? "" : "disabled") + '>记录演练</button></div>',
      confirmText: "关闭",
      onConfirm: async () => {}
    });
  }

  async function drillRunbook(runbookId) {
    try {
      const res = await QTApi.drillRunbook(runbookId);
      QT.ui.toast("Runbook 演练已记录：" + res.drill.title, "success");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("Runbook 演练失败：" + e.message, "error");
    }
  }

  async function archiveAudit() {
    const yesterday = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
    try {
      const res = await QTApi.archiveAudit(yesterday);
      QT.ui.toast("已归档 " + res.manifest.date + " · " + res.manifest.count + " 条", "success");
      await loadArchives(true);
    } catch (e) {
      QT.ui.toast("归档失败：" + e.message, "error");
    }
  }

  async function verifyArchive(day) {
    try {
      const res = await QTApi.verifyAuditArchive(day);
      QT.ui.modal({
        title: "归档校验 · " + day,
        body: '<div class="confirm-grid">' +
          '<div><span>结果</span><b class="' + (res.ok ? "pos" : "neg") + '">' + (res.ok ? "校验通过" : "校验失败") + "</b></div>" +
          '<div><span>事件数</span><b>' + F.esc(res.count == null ? "—" : res.count) + "</b></div>" +
          "</div>" +
          '<label class="modal-label">SHA-256</label><pre class="audit-json">' + F.esc(res.sha256 || "—") + "</pre>" +
          (res.ok ? "" : '<div class="modal-warn">' + F.esc(res.reason || "未知原因") + "</div>"),
        confirmText: "关闭",
        onConfirm: async () => {}
      });
    } catch (e) {
      QT.ui.toast("归档校验失败：" + e.message, "error");
    }
  }

  QT.loadLedger = loadLedger;

  async function verifyLedger() {
    try {
      const res = await QTApi.ledgerVerify();
      QT.state.ledgerData.verify = res;
      render();
      QT.ui.toast(
        res.ok ? "账本与快照一致（订单 " + res.orders_checked + " / 持仓 " + res.positions_checked + "）" : "账本存在差异：" + (res.diffs || []).length + " 项",
        res.ok ? "success" : "error"
      );
    } catch (e) {
      QT.ui.toast("账本核对失败：" + e.message, "error");
    }
  }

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

  async function checkReconcile() {
    try {
      const r = await QTApi.reconcile();
      if (!r.ok) {
        const count = (r.diffs || []).length;
        QT.ui.toast("对账差异 " + count + " 项，已暂停新订单；请在设置页核对或重置", "error");
      }
      return r;
    } catch (e) {
      return null;
    }
  }
  QT.checkReconcile = checkReconcile;

  async function runReconcile() {
    try {
      const r = await QTApi.runReconcile();
      QT.ui.toast(r.ok ? "对账通过" : "对账差异 " + (r.diffs || []).length + " 项", r.ok ? "success" : "error");
      await loadSnapshot();
    } catch (e) {
      QT.ui.toast("对账失败：" + e.message, "error");
    }
  }

  function drawMarketChart() {
    const el = document.getElementById("marketChart");
    if (!el || !QT.state.candles) return;
    const view = QT.state.chartView;
    QT.chart.candles(el, QT.state.candles, {
      light: QT.state.theme === "light",
      showEma20: QT.state.indicators.ema20,
      showEma50: QT.state.indicators.ema50,
      showBB: QT.state.indicators.bb,
      showVolume: QT.state.indicators.volume,
      showATR: QT.state.indicators.atr,
      showADX: QT.state.indicators.adx,
      zoom: view.zoom,
      offset: view.offset,
      onZoom: (zoom, offset) => {
        QT.state.chartView = { zoom: zoom, offset: offset };
        drawMarketChart();
      },
      onPan: (offset) => {
        QT.state.chartView.offset = offset;
        drawMarketChart();
      }
    });
  }
  QT.drawMarketChart = drawMarketChart;
  QT.resetChartView = () => { QT.state.chartView = { zoom: 1, offset: 0 }; };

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
      body: '<div class="modal-warn">演示账号：<b>trader / risk / viewer / approver</b>，密码 <b>demo1234</b>。密码通过后需要 TOTP 动态码。</div>' +
        '<label class="modal-label">用户名</label><input id="loginUser" class="input" value="trader" autocomplete="username">' +
        '<label class="modal-label" style="margin-top:8px">密码</label><input id="loginPass" class="input" type="password" value="demo1234" autocomplete="current-password">' +
        '<div class="hint" style="margin-top:8px">trader 可下单；risk 可申请 Kill Switch；approver 负责第二人复核；viewer 只读。生产环境使用真实密码哈希与 TOTP。</div>',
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
        if (res.role === "trader" || res.role === "risk") setTimeout(showUnlock, 250);
      }
    });
    bindDemoCode("totpLoginDemo", "totpLoginCode", p.username);
  }

  function showUnlock() {
    if (!QT.state.auth.user) { showLogin(); return; }
    if (QT.state.auth.role === "viewer") { QT.ui.toast("viewer 为只读角色，不能解锁交易", "warn"); return; }
    if (QT.state.auth.role === "approver") { QT.ui.toast("approver 无需解锁交易，请直接复核申请", "info"); return; }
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
        '<div><span>交易模式</span><b>' + (a.role === "approver" ? "复核角色 · 无需交易解锁" : a.unlocked ? "已解锁" : "只读") + '</b></div>' +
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

  function cancelOrder(id) {
    if (!requireAuth()) return;
    const s = QT.state.snapshot;
    const order = s && (s.orders || []).find(x => x.id === id);
    if (!order) return;
    const filled = Number(order.filled_qty != null ? order.filled_qty : (order.status === "FILLED" ? order.qty : 0));
    const remaining = Math.max(0, Number(order.qty) - filled);
    confirmModal(
      "撤销订单",
      "<p>将撤销 <b>" + F.esc(order.id) + "</b> 的剩余 " + remaining.toFixed(2) + " 手；已成交 " + filled.toFixed(2) + " 手对应的持仓保留。</p>",
      "确认撤单",
      true,
      "",
      async () => {
        const r = await QTApi.cancelOrder(id);
        QT.ui.toast("订单已撤销：" + r.order.id, "success");
        await loadSnapshot();
      }
    );
  }

  function modifyOrder(id) {
    if (!requireAuth()) return;
    const s = QT.state.snapshot;
    const o = s && s.orders.find(x => x.id === id);
    if (!o) return;
    const filled = Number(o.filled_qty != null ? o.filled_qty : (o.status === "FILLED" ? o.qty : 0));
    const remaining = Math.max(0, Number(o.qty) - filled);
    QT.ui.modal({
      title: filled > 0 ? "修改限价单（部分成交）" : "修改限价单",
      body: '<div class="note">' + (filled > 0 ? "已成交 " + filled.toFixed(2) + "，剩余 " + remaining.toFixed(2) + "；总手数不能小于已成交量。" : "仅 NEW/PARTIALLY_FILLED 状态可改单。") + "修改后仍需通过风控检查。</div>" +
        '<label class="modal-label">限价</label><input id="modPrice" class="input" type="number" step="0.00001" value="' + o.price + '">' +
        '<div class="confirm-grid" style="margin-top:8px">' +
          '<div><span>止损 SL</span><input id="modSl" class="input" type="number" step="0.00001" value="' + (o.sl == null ? "" : o.sl) + '"></div>' +
          '<div><span>止盈 TP</span><input id="modTp" class="input" type="number" step="0.00001" value="' + (o.tp == null ? "" : o.tp) + '"></div>' +
        '</div>' +
        '<label class="modal-label" style="margin-top:8px">总手数</label><input id="modQty" class="input" type="number" step="0.01" min="' + filled + '" value="' + o.qty + '">',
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
      checkReconcile();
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
        checkReconcile();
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
    const pending = ((s && s.approvals) || []).find(x => x.status === "PENDING" && x.action === "FLATTEN_ALL");
    if (pending) {
      navigate("risk");
      QT.ui.toast("已有一键全平待复核 " + pending.id + "，请由第二人复核", "warn");
      return;
    }
    confirmModal(
      "申请一键全平复核",
      "<p>将申请平掉全部 <b>" + n + "</b> 笔持仓。提交后需由 <b>第二名</b> approver/risk 用户复核，申请 10 分钟内有效；复核通过后才执行。</p>",
      "提交复核申请",
      true,
      "FLATTEN",
      async () => {
        const r = await QTApi.flattenAll();
        QT.ui.toast("已创建全平复核申请 " + r.approval.id + "，等待第二人批准", "warn");
        await loadSnapshot();
      }
    );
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

  function requestKillSwitch() {
    QT.ui.modal({
      title: "申请 Kill Switch 复核",
      danger: true,
      body: '<div class="modal-warn">Kill Switch 会停止所有策略、平掉全部持仓。提交后需由 <b>第二名</b> approver/risk 用户复核，申请 10 分钟内有效。</div>' +
        '<label class="modal-label">申请原因</label><input id="killReason" class="input" placeholder="例如：异常行情 / 经纪商断线 / 人工复核">' +
        '<div class="hint" style="margin-top:8px">申请人不能复核自己的请求；复核时需要 APPROVE 确认与 TOTP 动态码。</div>',
      confirmText: "提交复核申请",
      requireText: "KILL",
      onConfirm: async () => {
        const reason = (document.getElementById("killReason") || {}).value || "console manual kill switch";
        const r = await QTApi.requestApproval({ action: "KILL_SWITCH", confirm: "KILL", reason: reason });
        QT.ui.toast("已创建复核申请 " + r.approval.id + "，等待第二人批准", "warn");
        await loadSnapshot();
      }
    });
  }

  function approveApproval(id) {
    const s = QT.state.snapshot;
    const item = s && (s.approvals || []).find(x => x.id === id);
    if (!item) { QT.ui.toast("未找到复核申请", "warn"); return; }
    const isFlatten = item.action === "FLATTEN_ALL";
    const label = isFlatten ? "一键全平" : "Kill Switch";
    QT.ui.modal({
      title: "复核并执行" + label,
      danger: true,
      body: '<div class="modal-warn">申请人 <b>' + F.esc(item.requested_by) + '</b>；操作：<b>' + label + '</b>；原因：' + F.esc(item.reason || "—") + '</div>' +
        '<div class="note">' + (isFlatten ? "复核通过后将立即平掉全部持仓。" : "复核通过后将立即停止所有策略、平掉全部持仓。") + '并写入审批与审计记录。</div>' +
        '<label class="modal-label">TOTP 动态码</label><input id="approvalCode" class="input" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="000000">' +
        '<button class="btn tiny ghost" id="approvalDemo" type="button" style="margin-top:8px">获取演示码</button>' +
        '<div class="hint" style="margin-top:8px">需要输入 <b>APPROVE</b> 确认；申请人不能复核自己的请求。</div>',
      confirmText: "复核通过并执行",
      requireText: "APPROVE",
      onConfirm: async () => {
        const code = (document.getElementById("approvalCode") || {}).value || "";
        const r = await QTApi.approveApproval(id, { confirm: "APPROVE", code: code, reason: "console second-person review" });
        QT.ui.toast("复核通过，" + label + " 已执行（平仓 " + ((r.result && r.result.closed) || (r.approval && r.approval.result && r.approval.result.closed) || 0) + " 笔）", "warn");
        await loadSnapshot();
      }
    });
    bindDemoCode("approvalDemo", "approvalCode", QT.state.auth.user);
  }

  function rejectApproval(id) {
    QT.ui.modal({
      title: "驳回复核申请",
      body: '<label class="modal-label">驳回原因</label><input id="rejectReason" class="input" placeholder="例如：原因不充分 / 等待进一步确认">',
      confirmText: "确认驳回",
      onConfirm: async () => {
        const reason = (document.getElementById("rejectReason") || {}).value || "console reject";
        await QTApi.rejectApproval(id, { reason: reason });
        QT.ui.toast("已驳回复核申请", "success");
        await loadSnapshot();
      }
    });
  }

  function killSwitch() {
    if (QT.state.auth.role === "approver") {
      navigate("risk");
      QT.ui.toast("请在风险中心复核待处理申请", "info");
      return;
    }
    if (!QT.auth.canRisk()) {
      QT.ui.toast("Kill Switch 需要 risk 申请 + approver/risk 第二人复核", "warn");
      return;
    }
    const pending = ((QT.state.snapshot && QT.state.snapshot.approvals) || []).find(a => a.status === "PENDING" && a.action === "KILL_SWITCH");
    if (pending) {
      navigate("risk");
      QT.ui.toast("已有待复核申请 " + pending.id + "，请由第二人复核", "warn");
      return;
    }
    requestKillSwitch();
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

  function auditJson(value) {
    if (value == null) return "—";
    try { return JSON.stringify(value, null, 2); } catch (e) { return String(value); }
  }

  function compactJson(value) {
    if (value == null) return "—";
    let text;
    try { text = JSON.stringify(value); } catch (e) { text = String(value); }
    return text.length > 160 ? text.slice(0, 157) + "…" : text;
  }

  async function showAuditDetail(id) {
    let item = QT.state.auditData.items.find(x => x.id === id);
    try {
      const detail = await QTApi.auditDetail(id);
      if (detail) item = detail;
    } catch (e) { /* keep the list item when detail fails */ }
    if (!item) { QT.ui.toast("未找到审计事件", "warn"); return; }
    const shortHash = h => (h ? String(h).slice(0, 16) + "…" : "—");
    const body = '<div class="confirm-grid">' +
      '<div><span>序号</span><b class="mono">#' + F.esc(item.seq == null ? "—" : item.seq) + "</b></div>" +
      '<div><span>时间</span><b>' + F.esc(item.ts) + "</b></div>" +
      '<div><span>动作</span><b>' + F.esc(item.action) + "</b></div>" +
      '<div><span>实体</span><b>' + F.esc(item.entity) + "</b></div>" +
      '<div><span>操作者</span><b>' + F.esc(item.actor || "—") + "</b></div>" +
      '<div><span>来源 IP</span><b class="mono">' + F.esc(item.ip || "—") + "</b></div>" +
      '<div><span>请求 ID</span><b class="mono">' + F.esc(item.request_id || "—") + "</b></div>" +
      '<div><span>审计链</span><b class="mono" title="' + F.esc(item.hash || "") + '">' + F.esc(shortHash(item.hash)) + "</b></div>" +
      "</div>" +
      '<div class="audit-diff">' +
        '<div><label class="modal-label">Before</label><pre class="audit-json">' + F.esc(auditJson(item.before)) + "</pre></div>" +
        '<div><label class="modal-label">After</label><pre class="audit-json">' + F.esc(auditJson(item.after)) + "</pre></div>" +
      "</div>" +
      '<div class="hint mono">prev ' + F.esc(shortHash(item.prev_hash)) + "</div>" +
      (item.entity
        ? '<div class="security-actions"><button class="btn tiny ghost" data-action="audit-replay" data-entity="' + F.esc(item.entity) + '">回放该实体</button></div>'
        : "");
    QT.ui.modal({
      title: "审计事件详情",
      body: body,
      confirmText: "关闭",
      onConfirm: async () => {}
    });
  }

  async function showAuditReplay(entity) {
    if (!entity) return;
    let res;
    try {
      res = await QTApi.auditReplay({ entity: entity, limit: 200 });
    } catch (e) {
      QT.ui.toast("回放加载失败：" + e.message, "error");
      return;
    }
    const items = res.items || [];
    const timeline = items.length
      ? items.map(it => '<div class="audit-replay-item">' +
          '<div class="audit-replay-head"><b>' + F.esc(it.action) + '</b><span class="mono small">#' + F.esc(it.seq == null ? "—" : it.seq) + " · " + F.esc(F.ts(it.ts)) + "</span></div>" +
          '<div class="small">' + F.esc(it.detail) + "</div>" +
          '<div class="audit-replay-diff"><span>before ' + F.esc(compactJson(it.before)) + "</span><span>after " + F.esc(compactJson(it.after)) + "</span></div>" +
        "</div>").join("")
      : '<div class="empty">该实体暂无审计事件。</div>';
    QT.ui.modal({
      title: "操作回放 · " + entity,
      body: '<div class="hint">共 ' + (res.total || items.length) + " 条，按审计链顺序展示 before → after。</div>" + timeline,
      confirmText: "关闭",
      onConfirm: async () => {}
    });
  }

  async function showOrderReplay(orderId) {
    if (!orderId) return;
    let res;
    try {
      res = await QTApi.orderReplay(orderId);
    } catch (e) {
      QT.ui.toast("OMS 回放加载失败：" + e.message, "error");
      return;
    }
    const order = res.order || {};
    const checks = (res.checks || []).map(c =>
      '<div class="check-row ' + (c.ok ? "pass" : "fail") + '"><span class="check-icon">' + (c.ok ? "✓" : "×") + "</span><span>" + F.esc(c.label) + " · " + F.esc(c.detail) + "</span></div>"
    ).join("");
    const timeline = (res.timeline || []).length
      ? res.timeline.map(t =>
          '<div class="audit-replay-item">' +
            '<div class="audit-replay-head"><b>' + F.esc(t.action) + '</b><span class="mono small">' +
              (t.seq == null ? "" : "#" + F.esc(t.seq) + " · ") + F.esc(F.ts(t.ts)) + " · " + F.esc(t.kind) +
            "</span></div>" +
            '<div class="small">' + F.esc(t.detail || "") + (t.actor ? ' · <span class="mono tiny">' + F.esc(t.actor) + "</span>" : "") + "</div>" +
            (t.before != null || t.after != null
              ? '<div class="audit-replay-diff"><span>before ' + F.esc(compactJson(t.before)) + "</span><span>after " + F.esc(compactJson(t.after)) + "</span></div>"
              : "") +
          "</div>"
        ).join("")
      : '<div class="empty">暂无事件。</div>';
    const counts = res.counts || {};
    QT.ui.modal({
      title: "OMS 全链路回放 · " + F.esc(orderId),
      body:
        '<div class="confirm-grid">' +
          '<div><span>订单</span><b class="mono">' + F.esc(order.symbol || "—") + " · " + F.esc(order.side || "") + " " + F.esc(order.qty == null ? "" : order.qty) + "</b></div>" +
          '<div><span>状态</span><b><span class="badge ' + (res.complete ? "ok" : "warn") + '">' + F.esc(order.status || "—") + "</span></b></div>" +
          '<div><span>回放结果</span><b class="' + (res.complete ? "pos" : "neg") + '">' + (res.complete ? "完整" : "缺口 " + (res.missing || []).length + " 项") + "</b></div>" +
          '<div><span>事件 / 成交</span><b>' + F.esc(counts.events == null ? "—" : counts.events) + " / " + F.esc(counts.fills == null ? "—" : counts.fills) + "</b></div>" +
          '<div><span>持仓 / 审计</span><b>' + F.esc(counts.positions == null ? "—" : counts.positions) + " / " + F.esc(counts.audits == null ? "—" : counts.audits) + "</b></div>" +
          '<div><span>哈希链</span><b class="' + ((res.chain && res.chain.ok) ? "pos" : "neg") + '">' + ((res.chain && res.chain.ok) ? "完整" : "异常") + "</b></div>" +
        "</div>" +
        (res.complete ? "" : '<div class="modal-warn">缺失：' + F.esc((res.missing || []).join("、")) + "</div>") +
        checks +
        '<label class="modal-label">决策时间线</label>' +
        timeline,
      confirmText: "关闭",
      onConfirm: async () => {}
    });
  }

  async function verifyAudit() {
    try {
      const res = await QTApi.auditVerify();
      QT.state.auditIntegrity = res;
      render();
      const ok = !!res.ok;
      const body = '<div class="confirm-grid">' +
        '<div><span>结果</span><b class="' + (ok ? "pos" : "neg") + '">' + (ok ? "链完整" : "链损坏") + "</b></div>" +
        '<div><span>已校验</span><b>' + F.esc(res.checked) + " / " + F.esc(res.total) + "</b></div>" +
        '<div><span>链头序号</span><b class="mono">#' + F.esc(res.head_seq || 0) + "</b></div>" +
        '<div><span>密钥来源</span><b>' + F.esc(res.key_source || "—") + "</b></div>" +
        "</div>" +
        '<label class="modal-label">链头哈希</label><pre class="audit-json">' + F.esc(res.head_hash || "—") + "</pre>" +
        (ok ? "" : '<div class="modal-warn">断点：' + F.esc(res.broken_at) + " · " + F.esc(res.reason) + "</div>");
      QT.ui.modal({ title: "审计完整性校验", body: body, confirmText: "关闭", onConfirm: async () => {} });
      QT.ui.toast(ok ? "审计链完整（" + res.checked + " 条）" : "审计链校验失败", ok ? "success" : "error");
    } catch (e) {
      QT.ui.toast("校验失败：" + e.message, "error");
    }
  }

  async function exportAudit() {
    try {
      const csv = await QTApi.auditExport({
        limit: 5000,
        action: QT.state.logsFilter.action,
        q: QT.state.logsFilter.q
      });
      QT.download("qt-audit-" + new Date().toISOString().slice(0, 10) + ".csv", csv, "text/csv;charset=utf-8");
      QT.ui.toast("审计日志已导出（含 before/after 与哈希）", "success");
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
        if (QT.resetChartView) QT.resetChartView();
        if (QT.state.page === "market") loadCandles(true);
        else render();
        return;
      }
      if (action === "set-tf") {
        QT.state.tf = el.getAttribute("data-tf");
        QT.state.candles = null;
        if (QT.resetChartView) QT.resetChartView();
        loadCandles(true);
        return;
      }
      if (action === "set-side") {
        QT.state.ticket.side = el.getAttribute("data-side");
        invalidatePreview();
        render();
        return;
      }
      if (action === "reconcile-run") { runReconcile(); return; }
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
      if (action === "cancel-order") { cancelOrder(el.getAttribute("data-id")); return; }
      if (action === "partial-close") { partialClose(el.getAttribute("data-id")); return; }
      if (action === "close-position") { if (requireAuth()) closePosition(el.getAttribute("data-id")); return; }
      if (action === "flatten-all") { if (requireAuth()) flattenAll(); return; }
      if (action === "strategy") { if (requireAuth()) strategyAction(el.getAttribute("data-id"), el.getAttribute("data-op")); return; }
      if (action === "kill-switch") { if (requireRisk()) killSwitch(); return; }
      if (action === "approval-approve") { approveApproval(el.getAttribute("data-id")); return; }
      if (action === "approval-reject") { rejectApproval(el.getAttribute("data-id")); return; }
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
      if (action === "audit-verify") { verifyAudit(); return; }
      if (action === "ledger-refresh") { QT.loadLedger(true); return; }
      if (action === "ledger-verify") { verifyLedger(); return; }
      if (action === "account-sync") { syncAccount(); return; }
      if (action === "alert-test") { sendTestAlert(); return; }
      if (action === "recovery-check") { checkRecovery(); return; }
      if (action === "report-refresh") { loadReport(true); return; }
      if (action === "report-send") { sendReport(); return; }
      if (action === "drill-run") { runDisasterDrill(el.getAttribute("data-id")); return; }
      if (action === "freeze-run") { freezeDeployment(); return; }
      if (action === "data-generate") { generateData(); return; }
      if (action === "data-costs") { rebuildCosts(); return; }
      if (action === "risk-drill-run") { runRiskDrill(el.getAttribute("data-id")); return; }
      if (action === "risk-replay") { replayRiskDecision(el.getAttribute("data-id")); return; }
      if (action === "risk-breaker-reset") { resetRiskBreakers(); return; }
      if (action === "alert-runbook") { showAlertRunbook(el.getAttribute("data-id")); return; }
      if (action === "runbook-drill") { QT.ui.closeModal(); drillRunbook(el.getAttribute("data-id")); return; }
      if (action === "app-logs-refresh") { loadAppLogs(true); return; }
      if (action === "app-logs-prev") {
        const l = QT.state.appLogs;
        l.offset = Math.max(0, l.offset - l.limit);
        loadAppLogs(false);
        return;
      }
      if (action === "app-logs-next") {
        const l = QT.state.appLogs;
        if (l.offset + l.limit < l.total) { l.offset += l.limit; loadAppLogs(false); }
        return;
      }
      if (action === "archive-audit") { archiveAudit(); return; }
      if (action === "archive-refresh") { loadArchives(true); return; }
      if (action === "archive-verify") { verifyArchive(el.getAttribute("data-day")); return; }
      if (action === "order-replay") { showOrderReplay(el.getAttribute("data-id")); return; }
      if (action === "oms-refresh") { loadOmsAudit(true); return; }
      if (action === "audit-replay") { const entity = el.getAttribute("data-entity"); QT.ui.closeModal(); showAuditReplay(entity); return; }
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
      if (t.matches('[data-filter="app-log-level"]')) {
        const l = QT.state.appLogs;
        l.level = t.value;
        l.offset = 0;
        loadAppLogs(true);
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
      if (t.matches('[data-filter="app-log-q"]')) {
        const l = QT.state.appLogs;
        l.q = t.value;
        l.offset = 0;
        clearTimeout(appLogsTimer);
        appLogsTimer = setTimeout(() => loadAppLogs(true), 250);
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
        if (QT.drawMarketChart) QT.drawMarketChart();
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
      else if (QT.state.auth.role === "viewer" || QT.state.auth.role === "approver") showAccount();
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
