import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { beforeAll, describe, expect, it } from "vitest";

let QT;

beforeAll(() => {
  const storage = {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {}
  };
  const sandbox = {
    window: {},
    localStorage: storage,
    document: {},
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Date,
    Math,
    Number,
    String,
    isNaN,
    URL
  };
  sandbox.window.localStorage = storage;
  vm.createContext(sandbox);
  const source = fs.readFileSync(path.resolve(process.cwd(), "console/js/core.js"), "utf8");
  vm.runInContext(source, sandbox, { filename: "console/js/core.js" });
  QT = sandbox.window.QT;
});

describe("console formatting helpers", () => {
  it("formats money with sign and currency", () => {
    expect(QT.fmt.money(1234.5, true)).toBe("+$1,234.50");
    expect(QT.fmt.money(-12.3)).toBe("-$12.30");
    expect(QT.fmt.money(null)).toBe("—");
  });

  it("formats percentages, prices and numbers", () => {
    expect(QT.fmt.pct(1.234, 2)).toBe("1.23%");
    expect(QT.fmt.pct(null)).toBe("—");
    expect(QT.fmt.price(2648.2, 2)).toBe("2,648.20");
    expect(QT.fmt.num(0.5, 2)).toBe("0.50");
    expect(QT.fmt.num("bad")).toBe("—");
  });

  it("classifies PnL and escapes HTML", () => {
    expect(QT.fmt.cls(1)).toBe("pos");
    expect(QT.fmt.cls(-1)).toBe("neg");
    expect(QT.fmt.cls(0)).toBe("flat");
    expect(QT.fmt.esc('<b a="x">&\'')).toBe("&lt;b a=&quot;x&quot;&gt;&amp;&#39;");
    expect(QT.fmt.priceDigits("XAUUSD")).toBe(2);
  });

  it("maps roles to readable labels", () => {
    const auth = QT.state.auth;
    auth.offline = false;
    auth.user = null;
    expect(QT.auth.label()).toBe("只读");
    auth.user = "viewer";
    auth.role = "viewer";
    expect(QT.auth.label()).toBe("viewer · 只读");
    auth.user = "trader";
    auth.role = "trader";
    auth.unlocked = false;
    expect(QT.auth.label()).toBe("trader · 未解锁");
    auth.unlocked = true;
    expect(QT.auth.label()).toBe("trader · 交易中");
    auth.offline = true;
    expect(QT.auth.label()).toBe("离线演示");
  });

  it("declares exactly ten unique console pages", () => {
    expect(QT.pages).toHaveLength(10);
    expect(new Set(QT.pages.map((page) => page.id)).size).toBe(10);
  });
});
