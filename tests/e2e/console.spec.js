const { test, expect } = require("@playwright/test");
const { uiLogin, waitForSnapshot } = require("./helpers");

test.describe("控制台 UI 与可访问性", () => {
  test("WebSocket 实时通道与设置页状态", async ({ page }) => {
    await page.goto("/#/overview");
    await waitForSnapshot(page);
    await expect(page.locator("#apiStatus")).toContainText("WebSocket 实时", { timeout: 15_000 });
    await expect(page.locator("#statusStream")).toContainText("WebSocket 实时");

    await page.goto("/#/settings");
    await expect(page.locator(".card", { hasText: "实时通道" })).toContainText("WebSocket");
    await expect(page.locator('[data-action="reconnect-live"]')).toBeVisible();
    await expect(page.locator(".card", { hasText: "启动与重连对账" })).toContainText("一致");
    await expect(page.locator(".card", { hasText: "启动与重连对账" })).toContainText("Schema");
  });

  test("执行质量面板显示每日统计", async ({ page }) => {
    await page.goto("/#/connectivity");
    await waitForSnapshot(page);
    const card = page.locator(".card", { hasText: "执行质量（今日）" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("成交率");
    await expect(card).toContainText("拒单率");
    await expect(card).toContainText("平均滑点");
    await expect(card).toContainText("延迟 P50 / P95");
  });

  test("订单台账可打开 OMS 全链路回放", async ({ page }) => {
    await page.goto("/#/trade");
    await waitForSnapshot(page);
    await page.locator('[data-action="order-replay"]').first().click();
    await expect(page.locator(".modal-head h3")).toContainText("OMS 全链路回放");
    await expect(page.locator(".modal-body")).toContainText("回放结果");
    await expect(page.locator(".modal-body")).toContainText("决策时间线");
    await expect(page.locator(".modal-body")).toContainText("哈希链");
    await expect(page.locator(".modal-body")).toContainText("完整");
    await page.keyboard.press("Escape");
    await expect(page.locator(".modal")).toHaveCount(0);
  });

  test("日志页显示 OMS 回放覆盖率", async ({ page }) => {
    await page.goto("/#/logs");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.omsAudit && window.QT.state.omsAudit.loaded);
    const card = page.locator(".card", { hasText: "OMS 审计回放" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("可完整回放");
    await expect(card).toContainText("覆盖 100.00%");
    await expect(card.locator('[data-action="order-replay"]').first()).toBeVisible();
  });

  test("账户页显示保证金同步状态", async ({ page }) => {
    await page.goto("/#/account");
    await waitForSnapshot(page);
    const card = page.locator(".card", { hasText: "账户与保证金同步" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("同步结果");
    await expect(card).toContainText("最大偏差");
    await expect(card).toContainText("立即同步");
  });

  test("日志页显示结构化 JSON 日志", async ({ page }) => {
    await page.goto("/#/logs");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.appLogs && window.QT.state.appLogs.loaded);
    const card = page.locator(".card", { hasText: "结构化日志（JSONL）" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("已脱敏");
    await expect(card).toContainText("Loki Ready");
    await expect(card.locator("tbody tr").first()).toBeVisible();
    await page.locator('[data-filter="app-log-level"]').selectOption("info");
    await page.waitForTimeout(400);
    const levels = await page.evaluate(() => window.QT.state.appLogs.items.map(item => item.level));
    expect(levels.length).toBeGreaterThan(0);
    expect(levels.every(level => level === "info")).toBeTruthy();
  });

  test("日志页显示告警分级与送达", async ({ page }) => {
    await page.goto("/#/logs");
    await waitForSnapshot(page);
    const card = page.locator(".card", { hasText: "告警分级与送达" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("P0");
    await expect(card).toContainText("P1");
    await expect(card).toContainText("通道");
    await expect(card.locator('[data-action="alert-test"]')).toBeVisible();
  });

  test("日志页显示 Runbook 覆盖与处置", async ({ page }) => {
    await page.goto("/#/logs");
    await waitForSnapshot(page);
    const card = page.locator(".card", { hasText: "Runbook 处置与演练" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("P0 覆盖");
    await expect(card).toContainText("P1 覆盖");
    await page.locator('[data-action="alert-runbook"]').first().click();
    await expect(page.locator(".modal-head h3")).toContainText("Runbook 处置");
    await expect(page.locator(".modal-body")).toContainText("回滚策略");
    await expect(page.locator(".modal-body")).toContainText("升级策略");
    await page.keyboard.press("Escape");
  });

  test("日报、灾备与恢复面板可见", async ({ page }) => {
    await page.goto("/#/logs");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.reportData && window.QT.state.reportData.loaded);
    await expect(page.locator(".card", { hasText: "每日日报与对账" })).toContainText("佣金");
    await expect(page.locator(".card", { hasText: "灾备演练" })).toContainText("场景");
    await page.goto("/#/settings");
    await waitForSnapshot(page);
    await expect(page.locator(".card", { hasText: "耗时 / 目标" })).toContainText("状态快照与恢复");
  });

  test("风控审计、演练与部署冻结面板可见", async ({ page }) => {
    await page.goto("/#/risk");
    await waitForSnapshot(page);
    await expect(page.locator(".card", { hasText: "风控审计日志" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "风控演练" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "账户级熔断" })).toBeVisible();
    await page.goto("/#/settings");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.freezeData && window.QT.state.freezeData.loaded);
    await expect(page.locator(".card", { hasText: "版本可追溯" })).toContainText("模拟盘部署冻结");
  });

  test("设置页显示数据平台状态", async ({ page }) => {
    await page.goto("/#/settings");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.dataPlatform && window.QT.state.dataPlatform.loaded);
    const card = page.locator(".card", { hasText: "数据平台（Parquet + manifest）" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("Manifest");
    await expect(card).toContainText("生成 SIM 数据");
  });

  test("治理看板显示任务、风险与 ADR", async ({ page }) => {
    await page.goto("/#/governance");
    await waitForSnapshot(page);
    await page.waitForFunction(() => window.QT.state.governance && window.QT.state.governance.loaded);
    await expect(page.locator(".card", { hasText: "任务实现进度" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "部分完成与阻断" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "周度风险登记" })).toBeVisible();
    await expect(page.locator(".card", { hasText: "ADR 与发布" })).toBeVisible();
  });

  test("11 个页面路由可切换且无 JS 错误", async ({ page }) => {
    const errors = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    const routes = ["overview", "flow", "governance", "market", "account", "trade", "strategies", "risk", "connectivity", "logs", "settings"];
    for (const route of routes) {
      await page.goto(`/#/${route}`);
      await waitForSnapshot(page);
      await expect(page.locator("#view")).not.toBeEmpty();
    }
    expect(errors).toEqual([]);
  });

  test("移动端只读视图与应急平仓入口", async ({ page, request }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/#/overview");
    await waitForSnapshot(page);
    await uiLogin(page, request, "trader");
    await expect(page.locator("#mobileEmergency")).toBeVisible();
    await expect(page.locator("#mobileEmergency")).toContainText("应急平仓");
    await expect(page.locator("body")).not.toHaveCSS("overflow-x", "scroll");
  });

  test("主题切换持久化与基础可访问性", async ({ page }) => {
    await page.goto("/#/settings");
    await waitForSnapshot(page);
    await page.locator('[data-action="set-theme"][data-theme="light"]').click();
    await expect(page.locator("body")).toHaveClass(/light/);
    await page.reload();
    await expect(page.locator("body")).toHaveClass(/light/);
    await page.locator('[data-action="set-theme"][data-theme="dark"]').click();
    await expect(page.locator("body")).not.toHaveClass(/light/);

    const navCount = await page.locator("#nav a").count();
    expect(navCount).toBeGreaterThanOrEqual(10);

    const unnamed = await page.evaluate(() =>
      Array.from(document.querySelectorAll("button"))
        .filter((button) => !(button.textContent || "").trim() && !button.getAttribute("aria-label"))
        .length
    );
    expect(unnamed).toBe(0);

    await page.locator("#authBtn").click();
    await expect(page.locator(".modal")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(".modal")).toHaveCount(0);
  });
});
