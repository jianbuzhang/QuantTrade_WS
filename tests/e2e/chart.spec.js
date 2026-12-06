const { test, expect } = require("@playwright/test");

test.describe("行情、图表与指标", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/#/market");
    await page.waitForFunction(() => window.QT && window.QT.state.candles);
    await expect(page.locator("#marketChart")).toBeVisible();
  });

  test("ATR/ADX 指标与新闻倒计时可见", async ({ page }) => {
    await expect(page.locator(".chart-legend")).toContainText("ATR14");
    await expect(page.locator(".chart-legend")).toContainText("ADX14");
    const atrText = await page.locator(".lg.atr").textContent();
    const adxText = await page.locator(".lg.adx").textContent();
    expect(atrText).not.toContain("—");
    expect(adxText).not.toContain("—");

    const toggles = page.locator("label.check");
    await toggles.filter({ hasText: "ATR14" }).locator("input").check();
    await toggles.filter({ hasText: "ADX14" }).locator("input").check();
    const indicators = await page.evaluate(() => window.QT.state.indicators);
    expect(indicators.atr).toBe(true);
    expect(indicators.adx).toBe(true);
    await expect(page.locator(".chart")).toHaveCount(1);
    await expect(page.locator(".market-side")).toContainText("新闻窗口");
    await expect(page.locator(".market-side")).toContainText("UTC");
  });

  test("十字光标、滚轮缩放与拖拽平移", async ({ page }) => {
    const chart = page.locator("#marketChart");
    const box = await chart.boundingBox();
    expect(box).toBeTruthy();
    await page.mouse.move(box.x + box.width * 0.55, box.y + box.height * 0.45);
    await expect(page.locator("#chartCross")).toHaveAttribute("style", /display:block/);
    await expect(page.locator("#chartCross")).toContainText("O ");

    await page.mouse.wheel(0, -240);
    await page.waitForFunction(() => window.QT.state.chartView.zoom > 1);
    const zoom = await page.evaluate(() => window.QT.state.chartView.zoom);
    expect(zoom).toBeGreaterThan(1);

    await page.mouse.move(box.x + box.width * 0.55, box.y + box.height * 0.45);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.78, box.y + box.height * 0.45, { steps: 5 });
    await page.mouse.up();
    await page.waitForFunction(() => window.QT.state.chartView.offset > 0);
    expect(await page.evaluate(() => window.QT.state.chartView.offset)).toBeGreaterThan(0);
  });

  test("品种切换在 300ms 内完成", async ({ page }) => {
    const started = Date.now();
    await page.locator('[data-action="set-symbol"][data-symbol="EURUSD"]').first().click();
    await page.waitForFunction(
      () => window.QT.state.symbol === "EURUSD" && window.QT.state.candles && window.QT.state.candles.symbol === "EURUSD"
    );
    await page.waitForFunction(() => document.getElementById("marketChart") !== null);
    const elapsed = Date.now() - started;
    expect(elapsed).toBeLessThan(300);
    await expect(page.locator(".market-title")).toContainText("EURUSD");
  });
});
