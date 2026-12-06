const { expect, request: apiRequest } = require("@playwright/test");

const BASE_URL = process.env.QT_E2E_BASE || `http://127.0.0.1:${process.env.QT_E2E_PORT || "8130"}`;

const auth = (token) => ({ Authorization: `Bearer ${token}` });

async function previewCode(request, username) {
  const res = await request.get(`/api/v1/auth/totp-preview?username=${username}`);
  expect(res.ok()).toBeTruthy();
  return (await res.json()).code;
}

async function apiLogin(request, username = "trader") {
  const challengeRes = await request.post("/api/v1/auth/login", {
    data: { username, password: "demo1234" }
  });
  expect(challengeRes.ok()).toBeTruthy();
  const challenge = await challengeRes.json();
  const code = await previewCode(request, username);
  const totpRes = await request.post("/api/v1/auth/totp", {
    data: { pre_token: challenge.pre_token, code }
  });
  expect(totpRes.ok()).toBeTruthy();
  const session = await totpRes.json();
  return { token: session.token, code, session };
}

async function apiUnlock(request, token, code) {
  const res = await request.post("/api/v1/auth/unlock", {
    headers: auth(token),
    data: { code }
  });
  expect(res.ok()).toBeTruthy();
  return res.json();
}

async function resetDemo() {
  const context = await apiRequest.newContext({ baseURL: BASE_URL });
  try {
    const { token, code } = await apiLogin(context, "risk");
    await apiUnlock(context, token, code);
    const res = await context.post("/api/v1/demo/reset", { headers: auth(token) });
    expect(res.ok()).toBeTruthy();
  } finally {
    await context.dispose();
  }
}

async function uiLogin(page, request, username = "trader", options = {}) {
  const needsUnlock = username === "trader" || username === "risk";
  const unlock = needsUnlock && options.unlock !== false;
  await page.locator("#authBtn").click();
  await expect(page.locator("#loginUser")).toBeVisible();
  await page.locator("#loginUser").fill(username);
  await page.locator("#loginPass").fill("demo1234");
  await page.locator("#modalConfirmBtn").click();

  await expect(page.locator("#totpLoginCode")).toBeVisible();
  await page.locator("#totpLoginCode").fill(await previewCode(request, username));
  await page.locator("#modalConfirmBtn").click();

  if (unlock) {
    await expect(page.locator("#unlockCode")).toBeVisible({ timeout: 8_000 });
    await page.locator("#unlockCode").fill(await previewCode(request, username));
    await page.locator("#modalConfirmBtn").click();
    await expect(page.locator("#authBadge")).toContainText("交易中");
  } else {
    await expect(page.locator("#authBadge")).toContainText(username);
  }
}

async function waitForSnapshot(page) {
  await page.waitForFunction(() => window.QT && window.QT.state && window.QT.state.snapshot);
}

async function orderPayload(clientOrderId) {
  const quote = await (await fetch(`${BASE_URL}/api/v1/snapshot`)).json();
  const ask = quote.quotes.XAUUSD.ask;
  return {
    symbol: "XAUUSD",
    side: "buy",
    qty: 0.1,
    type: "market",
    sl: Number((ask - 5).toFixed(2)),
    tp: Number((ask + 10).toFixed(2)),
    client_order_id: clientOrderId,
    reason: "playwright e2e"
  };
}

module.exports = {
  BASE_URL,
  auth,
  apiLogin,
  apiUnlock,
  previewCode,
  resetDemo,
  uiLogin,
  waitForSnapshot,
  orderPayload
};
