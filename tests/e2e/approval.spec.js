const { test, expect } = require("@playwright/test");
const { previewCode, resetDemo, uiLogin } = require("./helpers");

test.describe.configure({ mode: "serial" });

test.beforeEach(async () => {
  await resetDemo();
});

test.afterAll(async () => {
  await resetDemo();
});

async function logout(page) {
  await page.locator("#authBtn").click();
  await expect(page.locator("#modalConfirmBtn")).toContainText("退出登录");
  await page.locator("#modalConfirmBtn").click();
  await expect(page.locator("#authBadge")).toContainText("只读");
}

test.describe("高风险操作双人复核", () => {
  test("Kill Switch：risk 申请 → approver 复核 → 执行", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "risk");
    await expect(page.locator("#authBadge")).toContainText("risk · 交易中");

    await page.locator('[data-action="kill-switch"]').click();
    await expect(page.locator("#killReason")).toBeVisible();
    await page.locator("#killReason").fill("playwright dual approval");
    await page.locator("#modalConfirmInput").fill("KILL");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(() =>
      (window.QT.state.snapshot.approvals || []).some(
        (a) => a.action === "KILL_SWITCH" && a.status === "PENDING"
      )
    );

    const approval = await page.evaluate(() =>
      window.QT.state.snapshot.approvals.find((a) => a.action === "KILL_SWITCH")
    );
    expect(approval.requested_by).toBe("risk");
    await expect(page.locator(".kill-card")).toContainText("等待复核");

    await logout(page);
    await uiLogin(page, request, "approver");
    await expect(page.locator("#authBadge")).toContainText("approver · 复核");
    await page.goto("/#/risk");

    const row = page.locator("tr", { hasText: "Kill Switch" }).first();
    await row.locator('[data-action="approval-approve"]').click();
    await expect(page.locator("#approvalCode")).toBeVisible();
    await page.locator("#approvalCode").fill(await previewCode(request, "approver"));
    await page.locator("#modalConfirmInput").fill("APPROVE");
    await page.locator("#modalConfirmBtn").click();

    await page.waitForFunction(() => window.QT.state.snapshot.risk.kill_switch === true);
    const executed = await page.evaluate((id) =>
      window.QT.state.snapshot.approvals.find((a) => a.id === id), approval.id);
    expect(executed.status).toBe("EXECUTED");
    expect(executed.decided_by).toBe("approver");
    await expect(page.locator(".kill-status")).toContainText("已触发");
  });

  test("一键全平：trader 申请 → approver 复核 → 持仓清空", async ({ page, request }) => {
    await page.goto("/#/account");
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
    expect((await page.evaluate(() => window.QT.state.snapshot.positions)).length).toBeGreaterThan(0);

    await logout(page);
    await uiLogin(page, request, "approver");
    await page.goto("/#/risk");
    const row = page.locator("tr", { hasText: "一键全平" }).first();
    await row.locator('[data-action="approval-approve"]').click();
    await expect(page.locator(".modal-head h3")).toContainText("一键全平");
    await page.locator("#approvalCode").fill(await previewCode(request, "approver"));
    await page.locator("#modalConfirmInput").fill("APPROVE");
    await page.locator("#modalConfirmBtn").click();

    await page.waitForFunction(() => (window.QT.state.snapshot.positions || []).length === 0);
    const executed = await page.evaluate((id) =>
      window.QT.state.snapshot.approvals.find((a) => a.id === id), approval.id);
    expect(executed.status).toBe("EXECUTED");
    expect(executed.decided_by).toBe("approver");
    await expect(page.locator(".badge", { hasText: "已执行" }).first()).toBeVisible();
  });

  test("申请人不能复核自己的申请", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "risk");
    await page.locator('[data-action="kill-switch"]').click();
    await page.locator("#killReason").fill("self review attempt");
    await page.locator("#modalConfirmInput").fill("KILL");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(() =>
      (window.QT.state.snapshot.approvals || []).some(
        (a) => a.status === "PENDING"
      )
    );
    await expect(page.locator('[data-action="approval-approve"]')).toHaveCount(0);
    await expect(page.locator(".badge", { hasText: "待复核" }).first()).toBeVisible();
  });
});
