const { test, expect } = require("@playwright/test");

test.describe("故障恢复", () => {
  test("实时通道断开后重连，状态与序列号恢复", async ({ page, request }) => {
    const errors = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    await page.goto("/#/overview");
    await page.waitForFunction(
      () => window.QT && window.QT.state.stream === "live" && window.QT.state.streamSeq != null
    );
    const before = await page.evaluate(() => ({
      seq: window.QT.state.streamSeq,
      positions: window.QT.state.snapshot.positions.length,
      equity: window.QT.state.snapshot.account.equity
    }));

    await page.evaluate(() => window.QT.realtime.stop());
    expect(await page.evaluate(() => window.QT.state.stream)).toBe("off");

    await page.evaluate(() => window.QT.realtime.restart());
    await page.waitForFunction(
      (seq) => window.QT.state.stream === "live" && window.QT.state.streamSeq > seq,
      before.seq,
      { timeout: 15_000 }
    );
    const after = await page.evaluate(() => ({
      seq: window.QT.state.streamSeq,
      positions: window.QT.state.snapshot.positions.length,
      equity: window.QT.state.snapshot.account.equity,
      transport: window.QT.state.transport
    }));
    expect(after.positions).toBe(before.positions);
    expect(after.seq).toBeGreaterThan(before.seq);
    expect(["ws", "sse"]).toContain(after.transport);

    const reconcile = await (await request.get("/api/v1/reconcile")).json();
    expect(reconcile.ok).toBe(true);
    expect(errors).toEqual([]);
  });

  test("重连后对账接口与账本保持一致", async ({ page, request }) => {
    await page.goto("/#/overview");
    await page.waitForFunction(() => window.QT && window.QT.state.snapshot);
    await page.evaluate(() => window.QT.realtime.restart());
    await page.waitForFunction(() => window.QT.state.stream === "live", null, { timeout: 15_000 });
    const ledger = await (await request.get("/api/v1/ledger/verify")).json();
    const reconcile = await (await request.get("/api/v1/reconcile")).json();
    expect(ledger.ok).toBe(true);
    expect(reconcile.ok).toBe(true);
  });
});
