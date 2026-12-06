const { test, expect } = require("@playwright/test");
const { resetDemo, uiLogin, previewCode } = require("./helpers");

test.describe.configure({ mode: "serial" });

test.beforeEach(async () => {
  await resetDemo();
});

test.afterAll(async () => {
  await resetDemo();
});

test.describe("Kill Switch 双人复核", () => {
  test("risk 申请 → approver 复核 → Kill Switch 执行", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "risk");
    await expect(page.locator("#authBadge")).toContainText("risk · 交易中");

    await page.locator('[data-action="kill-switch"]').click();
    await expect(page.locator("#killReason")).toBeVisible();
    await page.locator("#killReason").fill("playwright dual approval");
    await page.locator("#modalConfirmInput").fill("KILL");
    await page.locator("#modalConfirmBtn").click();
    await page.waitForFunction(() => (window.QT.state.snapshot.approvals || []).some((a) => a.status === "PENDING"));

    const approval = await page.evaluate(() => window.QT.state.snapshot.approvals.find((a) => a.status === "PENDING"));
    expect(approval.requested_by).toBe("risk");
    await expect(page.locator(".kill-card")).toContainText("等待复核");

    // Log out risk, log in as approver in the same page.
    await page.locator("#authBtn").click();
    await expect(page.locator("#modalConfirmBtn")).toContainText("退出登录");
    await page.locator("#modalConfirmBtn").click();
    await expect(page.locator("#authBadge")).toContainText("只读");

    await uiLogin(page, request, "approver");
    await expect(page.locator("#authBadge")).toContainText("approver · 复核");
    await page.goto("/#/risk");
    await expect(page.locator('[data-action="approval-approve"]').first()).toBeVisible();

    await page.locator('[data-action="approval-approve"]').first().click();
    await expect(page.locator("#approvalCode")).toBeVisible();
    const code = await previewCode(request, "approver");
    await page.locator("#approvalCode").fill(code);
    await page.locator("#modalConfirmInput").fill("APPROVE");
    await page.locator("#modalConfirmBtn").click();

    await page.waitForFunction(() => window.QT.state.snapshot.risk.kill_switch === true);
    const snapshot = await page.evaluate(() => window.QT.state.snapshot);
    const executed = snapshot.approvals.find((a) => a.id === approval.id);
    expect(executed.status).toBe("EXECUTED");
    expect(executed.decided_by).toBe("approver");
    await expect(page.locator(".kill-status")).toContainText("已触发");
  });

  test("申请人不能复核自己的申请", async ({ page, request }) => {
    await page.goto("/#/risk");
    await uiLogin(page, request, "risk");
    const approval = await page.evaluate(() => (window.QT.state.snapshot.approvals || []).find((a) => a.status === "PENDING"));
    if (!approval) {
      await page.locator('[data-action="kill-switch"]').click();
      await page.locator("#killReason").fill("self review attempt");
      await page.locator("#modalConfirmInput").fill("KILL");
      await page.locator("#modalConfirmBtn").click();
      await page.waitForFunction(() => (window.QT.state.snapshot.approvals || []).some((a) => a.status === "PENDING"));
    }
    // The requester is risk and canApprove() is true, but the row must not offer review for own request.
    await expect(page.locator('[data-action="approval-approve"]')).toHaveCount(0);
    await expect(page.locator(".badge", { hasText: "待复核" }).first()).toBeVisible();
  });
});
