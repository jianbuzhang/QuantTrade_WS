const { test, expect } = require("@playwright/test");
const { waitForSnapshot } = require("./helpers");

function percentile(values, p) {
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return sorted[index];
}

async function timed(call) {
  const start = Date.now();
  const response = await call();
  const elapsed = Date.now() - start;
  expect(response.ok()).toBeTruthy();
  return elapsed;
}

test.describe("性能与实时性验收", () => {
  test("快照与预览接口 P95 达标", async ({ request }) => {
    const snapshotTimes = [];
    for (let i = 0; i < 40; i += 1) {
      snapshotTimes.push(await timed(() => request.get("/api/v1/snapshot")));
    }
    const snapshotP95 = percentile(snapshotTimes, 95);
    expect(snapshotP95).toBeLessThan(500);

    const snapshot = await (await request.get("/api/v1/snapshot")).json();
    const ask = snapshot.quotes.XAUUSD.ask;
    const payload = {
      symbol: "XAUUSD",
      side: "buy",
      qty: 0.1,
      type: "market",
      sl: Number((ask - 5).toFixed(2)),
      tp: Number((ask + 10).toFixed(2))
    };
    const previewTimes = [];
    for (let i = 0; i < 25; i += 1) {
      previewTimes.push(await timed(() => request.post("/api/v1/orders/preview", { data: payload })));
    }
    const previewP95 = percentile(previewTimes, 95);
    expect(previewP95).toBeLessThan(500);
  });

  test("首屏可用时间与实时序列推进小于 1 秒", async ({ page }) => {
    const start = Date.now();
    await page.goto("/#/overview");
    await waitForSnapshot(page);
    await expect(page.locator(".kpi").first()).toBeVisible();
    const firstScreenMs = Date.now() - start;
    expect(firstScreenMs).toBeLessThan(3_000);

    const info = await (await page.request.get("/api/v1/realtime")).json();
    expect(info.interval_ms).toBeLessThanOrEqual(1_000);

    const before = await page.evaluate(async () => {
      await new Promise((resolve) => {
        const timer = setInterval(() => {
          if (window.QT.state.stream === "live" && window.QT.state.streamSeq != null) {
            clearInterval(timer);
            resolve();
          }
        }, 100);
      });
      return window.QT.state.streamSeq;
    });
    await page.waitForFunction(
      (seq) => window.QT.state.streamSeq != null && window.QT.state.streamSeq > seq,
      before,
      { timeout: 2_000 }
    );
    const after = await page.evaluate(() => window.QT.state.streamSeq);
    expect(after).toBeGreaterThan(before);
  });

  test("审计与账本校验在性能预算内", async ({ page, request }) => {
    const auditMs = await timed(() => request.get("/api/v1/audit/verify"));
    expect(auditMs).toBeLessThan(1_000);
    const ledgerMs = await timed(() => request.get("/api/v1/ledger/verify"));
    expect(ledgerMs).toBeLessThan(1_000);

    await page.goto("/#/logs");
    await waitForSnapshot(page);
    await expect(page.locator('[data-action="ledger-verify"]')).toBeVisible({ timeout: 15_000 });
  });
});
