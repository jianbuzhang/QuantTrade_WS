const { test, expect } = require("@playwright/test");
const { auth, apiLogin, resetDemo, uiLogin } = require("./helpers");

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  await resetDemo();
});

test.afterAll(async () => {
  await resetDemo();
});

test.describe("关键交易路径", () => {
  test("登录解锁 → 预览 → 下单 → 账本落库", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    const { token } = await apiLogin(request, "trader");

    const before = await page.evaluate(() => (window.QT.state.snapshot.orders || []).length);
    await page.locator('[data-action="preview-order"]').click();
    await page.waitForFunction(() => window.QT.state.lastPreview && window.QT.state.lastPreview.ok);
    await expect(page.locator('[data-action="submit-order"]')).toBeEnabled();
    await page.locator('[data-action="submit-order"]').click();
    await expect(page.locator("#modalConfirmBtn")).toBeVisible();
    if (await page.locator("#modalConfirmInput").count()) {
      await page.locator("#modalConfirmInput").fill("CONFIRM");
    }
    await page.locator("#modalConfirmBtn").click();

    await page.waitForFunction(
      (n) => (window.QT.state.snapshot.orders || []).length > n,
      before,
      { timeout: 15_000 }
    );

    const verify = await request.get("/api/v1/ledger/verify");
    expect(verify.ok()).toBeTruthy();
    const ledger = await verify.json();
    expect(ledger.ok).toBe(true);

    const orders = await (await request.get("/api/v1/ledger/orders?limit=10")).json();
    const newest = orders.items.find((row) => row.source === "MANUAL" && row.status === "FILLED");
    expect(newest).toBeTruthy();
    const fills = await (await request.get("/api/v1/ledger/fills?limit=20")).json();
    expect(fills.items.some((row) => row.order_id === newest.id && row.kind === "OPEN")).toBe(true);

    const audit = await request.get(`/api/v1/audit?action=ORDER&limit=10`);
    const auditBody = await audit.json();
    const orderAudit = auditBody.items.find((row) => row.entity === newest.id);
    expect(orderAudit.actor).toBe("trader");
    expect(orderAudit.ip).toBeTruthy();
    expect(orderAudit.hash).toBeTruthy();
    expect(token).toBeTruthy();
  });

  test("改单 → 部分平仓 → 成交与持仓账本更新", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    const { token } = await apiLogin(request, "trader");

    const limitOrder = await page.evaluate(() =>
      (window.QT.state.snapshot.orders || []).find((o) => o.status === "NEW")
    );
    expect(limitOrder).toBeTruthy();
    const newPrice = Number((limitOrder.price - 1).toFixed(2));
    await page.locator('[data-action="modify-order"]').first().click();
    await expect(page.locator("#modPrice")).toBeVisible();
    await page.locator("#modPrice").fill(String(newPrice));
    await page.locator("#modSl").fill(String(Number((newPrice - 5).toFixed(2))));
    await page.locator("#modTp").fill(String(Number((newPrice + 10).toFixed(2))));
    await page.locator("#modQty").fill("0.2");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(
      (id) => {
        const order = (window.QT.state.snapshot.orders || []).find((o) => o.id === id);
        return order && Number(order.qty) === 0.2;
      },
      limitOrder.id,
      { timeout: 15_000 }
    );

    await page.goto("/#/account");
    const position = await page.evaluate(() => window.QT.state.snapshot.positions[0]);
    expect(position).toBeTruthy();
    await page.locator('[data-action="partial-close"]').first().click();
    await expect(page.locator("#partialQty")).toBeVisible();
    await page.locator("#partialQty").fill("0.05");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(
      ([id, qty]) => {
        const row = (window.QT.state.snapshot.positions || []).find((p) => p.id === id);
        return !row || Number(row.qty) < Number(qty);
      },
      [position.id, position.qty],
      { timeout: 15_000 }
    );

    const fills = await (await request.get("/api/v1/ledger/fills?limit=20")).json();
    expect(fills.items.some((row) => row.position_id === position.id && row.kind === "PARTIAL_CLOSE")).toBe(true);
    const verify = await (await request.get("/api/v1/ledger/verify")).json();
    expect(verify.ok).toBe(true);
    expect((await request.get("/api/v1/ledger/verify")).ok()).toBeTruthy();
    expect(token).toBeTruthy();
  });

  test("审计详情、实体回放与完整性校验", async ({ page, request }) => {
    await page.goto("/#/logs");
    await uiLogin(page, request, "trader");
    await page.waitForFunction(() => window.QT.state.auditData && window.QT.state.auditData.loaded);
    await expect(page.locator('[data-action="ledger-verify"]')).toBeVisible();
    await expect(page.locator(".badge", { hasText: "账本一致" })).toBeVisible({ timeout: 15_000 });

    const orderRow = page.locator("tr", { hasText: "ORDER_FILLED" }).first();
    await orderRow.locator('[data-action="audit-detail"]').click();
    await expect(page.locator(".audit-diff")).toBeVisible();
    await expect(page.locator(".modal-body")).toContainText("来源 IP");
    await expect(page.locator(".modal-body")).toContainText("Before");
    await expect(page.locator(".modal-body")).toContainText("After");

    await page.locator('[data-action="audit-replay"]').first().click();
    await expect(page.locator(".modal-head h3")).toContainText("操作回放");
    await page.keyboard.press("Escape");
    await expect(page.locator(".modal")).toHaveCount(0);

    await page.locator('[data-action="audit-verify"]').click();
    await page.waitForFunction(() => window.QT.state.auditIntegrity);
    const integrity = await page.evaluate(() => window.QT.state.auditIntegrity);
    expect(integrity.ok).toBe(true);
    await page.keyboard.press("Escape");
  });

  test("一键全平提交后进入第二人复核", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    await page.locator('[data-action="flatten-all"]').first().click();
    await expect(page.locator("#modalConfirmInput")).toBeVisible();
    await page.locator("#modalConfirmInput").fill("FLATTEN");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(() =>
      (window.QT.state.snapshot.approvals || []).some(
        (a) => a.action === "FLATTEN_ALL" && a.status === "PENDING"
      )
    );
    const approval = await page.evaluate(() =>
      window.QT.state.snapshot.approvals.find((a) => a.action === "FLATTEN_ALL")
    );
    expect(approval.requested_by).toBe("trader");
    // Still open until a second user approves.
    expect((await page.evaluate(() => window.QT.state.snapshot.positions)).length).toBeGreaterThan(0);
  });
});
