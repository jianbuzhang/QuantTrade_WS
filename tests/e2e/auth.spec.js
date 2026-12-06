const { test, expect } = require("@playwright/test");
const { apiLogin, apiUnlock, uiLogin } = require("./helpers");

const validOrder = {
  symbol: "XAUUSD",
  side: "buy",
  qty: 0.1,
  type: "market",
  sl: 2600,
  tp: 2680,
  client_order_id: "E2E-UNAUTH-1"
};

test.describe("认证与权限矩阵", () => {
  test("未登录写接口返回 401", async ({ request }) => {
    const res = await request.post("/api/v1/orders", { data: validOrder });
    expect(res.status()).toBe(401);
  });

  test("viewer 只读，不能解锁交易或下单", async ({ page, request }) => {
    const { token, code } = await apiLogin(request, "viewer");
    const unlock = await request.post("/api/v1/auth/unlock", {
      headers: { Authorization: `Bearer ${token}` },
      data: { code }
    });
    expect(unlock.status()).toBe(400);

    const order = await request.post("/api/v1/orders", {
      headers: { Authorization: `Bearer ${token}` },
      data: { ...validOrder, client_order_id: "E2E-VIEWER-1" }
    });
    expect(order.status()).toBe(403);

    await page.goto("/#/trade");
    await uiLogin(page, request, "viewer", { unlock: false });
    await expect(page.locator("#authBadge")).toContainText("viewer");
    await expect(page.locator(".readonly-banner")).toBeVisible();
    await expect(page.locator('[data-action="submit-order"]')).toBeDisabled();
  });

  test("trader 两步登录 + TOTP 交易解锁", async ({ page, request }) => {
    await page.goto("/#/trade");
    await uiLogin(page, request, "trader");
    await expect(page.locator("#authBadge")).toContainText("trader · 交易中");
    await expect(page.locator(".readonly-banner")).toHaveCount(0);
    await expect(page.locator('[data-action="preview-order"]')).toBeEnabled();
  });

  test("approver 可复核但不可交易", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "approver");
    await expect(page.locator("#authBadge")).toContainText("approver · 复核");
    await expect(page.locator('[data-action="kill-switch"]')).toBeDisabled();
    await page.goto("/#/trade");
    await expect(page.locator(".readonly-banner")).toBeVisible();
  });

  test("risk 角色可触发 Kill Switch", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "risk");
    await expect(page.locator("#authBadge")).toContainText("risk · 交易中");
    await expect(page.locator('[data-action="kill-switch"]')).toBeEnabled();
  });
});
