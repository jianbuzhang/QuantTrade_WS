const { test, expect } = require("@playwright/test");
const { apiLogin, apiUnlock, resetDemo, uiLogin } = require("./helpers");

test.describe.configure({ mode: "serial" });

test.beforeEach(async () => {
  await resetDemo();
});

test.afterAll(async () => {
  await resetDemo();
});

async function placeCrossedLimit(request, token, clientOrderId) {
  const snap = await (await request.get("/api/v1/snapshot")).json();
  const price = Number((snap.quotes.XAUUSD.ask + 20).toFixed(2));
  const res = await request.post("/api/v1/orders", {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      symbol: "XAUUSD",
      side: "buy",
      qty: 0.5,
      type: "limit",
      price,
      sl: Number((price - 5).toFixed(2)),
      tp: Number((price + 10).toFixed(2)),
      client_order_id: clientOrderId,
      reason: "playwright partial fill"
    }
  });
  expect(res.status()).toBe(201);
  return (await res.json()).order;
}

async function waitPartial(page, orderId) {
  await page.waitForFunction(
    (id) => {
      const order = (window.QT.state.snapshot.orders || []).find((o) => o.id === id);
      return order && order.status === "PARTIALLY_FILLED" && Number(order.filled_qty) > 0;
    },
    orderId,
    { timeout: 15_000 }
  );
}

test.describe("部分成交与撤改", () => {
  test("部分成交展示、撤销剩余与持仓保留", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    const { token, code } = await apiLogin(request, "trader");
    await apiUnlock(request, token, code);
    const order = await placeCrossedLimit(request, token, "E2E-PARTIAL-CANCEL");

    await waitPartial(page, order.id);
    const row = page.locator("tr", { hasText: order.id }).first();
    const rowText = await row.textContent();
    expect(rowText).toMatch(/\d+\.\d\d \/ \d+\.\d\d/);
    await row.locator('[data-action="cancel-order"]').click();
    await expect(page.locator("#modalConfirmBtn")).toBeVisible();
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(
      (id) => {
        const item = (window.QT.state.snapshot.orders || []).find((o) => o.id === id);
        return item && item.status === "CANCELED";
      },
      order.id
    );

    const snapshot = await page.evaluate(() => window.QT.state.snapshot);
    const canceled = snapshot.orders.find((o) => o.id === order.id);
    expect(Number(canceled.filled_qty)).toBeGreaterThan(0);
    expect(Number(canceled.filled_qty)).toBeLessThan(0.5);
    expect(snapshot.positions.some((p) => p.symbol === "XAUUSD")).toBe(true);
    const verify = await (await request.get("/api/v1/ledger/verify")).json();
    expect(verify.ok).toBe(true);
  });

  test("部分成交后改单，剩余数量继续成交", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    const { token, code } = await apiLogin(request, "trader");
    await apiUnlock(request, token, code);
    const order = await placeCrossedLimit(request, token, "E2E-PARTIAL-MODIFY");
    await waitPartial(page, order.id);

    const row = page.locator("tr", { hasText: order.id }).first();
    await row.locator('[data-action="modify-order"]').click();
    await expect(page.locator(".modal-head h3")).toContainText("部分成交");
    await expect(page.locator(".modal-body")).toContainText("已成交");
    await page.locator("#modSl").fill(String(Number((order.price - 7).toFixed(2))));
    await page.locator("#modalConfirmBtn").click();

    await page.waitForFunction(
      (id) => {
        const item = (window.QT.state.snapshot.orders || []).find((o) => o.id === id);
        return item && item.status === "FILLED" && Number(item.filled_qty) === 0.5;
      },
      order.id,
      { timeout: 15_000 }
    );
    const verify = await (await request.get("/api/v1/ledger/verify")).json();
    expect(verify.ok).toBe(true);
  });
});
