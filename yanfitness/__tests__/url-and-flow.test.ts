import fs from "fs";
import path from "path";

import { finishHint, healthSummary, recognizeSummary } from "../src/utils/format";
import { assertProdBase, elapsedMinutes, isLoopback, joinUrl, normalizeBase } from "../src/utils/url";

describe("服务器地址与 /yanai 子路径兼容", () => {
  it("去掉末尾斜杠，但保留子路径", () => {
    expect(normalizeBase("https://fit.example.com/yanai/")).toBe("https://fit.example.com/yanai");
    expect(joinUrl("https://fit.example.com/yanai/", "/api/v1/fitness/overview")).toBe(
      "https://fit.example.com/yanai/api/v1/fitness/overview",
    );
    expect(joinUrl("https://fit.example.com", "api/v1/fitness/overview")).toBe(
      "https://fit.example.com/api/v1/fitness/overview",
    );
  });

  it("识别回环地址", () => {
    expect(isLoopback("http://127.0.0.1:8014")).toBe(true);
    expect(isLoopback("http://localhost:8014")).toBe(true);
    expect(isLoopback("https://fit.example.com")).toBe(false);
  });

  it("正式包地址必须是公网 https，且不能带查询串", () => {
    expect(() => assertProdBase("https://fit.example.com/yanai")).not.toThrow();
    expect(() => assertProdBase("http://fit.example.com")).toThrow("https://");
    expect(() => assertProdBase("http://127.0.0.1:8014")).toThrow("回环");
    expect(() => assertProdBase("https://fit.example.com/?a=1")).toThrow("查询参数");
    expect(() => assertProdBase("")).toThrow("没有内置服务器地址");
  });

  it("训练时长按开始时间估算，至少 1 分钟", () => {
    const start = 1_700_000_000_000;
    expect(elapsedMinutes(null)).toBe(0);
    expect(elapsedMinutes(start, start + 30_000)).toBe(1);
    expect(elapsedMinutes(start, start + 42 * 60_000)).toBe(42);
    expect(finishHint(42)).toContain("42 分钟");
  });
});

describe("AI 识别与健康导入的中文说明不夸大", () => {
  it("识别摘要明确要求确认份量，并列出未入库食物", () => {
    const text = recognizeSummary(3, 2, ["神秘酱汁"]);
    expect(text).toContain("识别到 3 种食物");
    expect(text).toContain("请核对份量");
    expect(text).toContain("神秘酱汁");
  });

  it("健康导入摘要带来源口径与去重数量", () => {
    const text = healthSummary({
      imported: 4,
      skipped_duplicated: 4,
      measurements_created: 1,
      by_type: { weight_kg: 1, steps: 1 },
    });
    expect(text).toContain("已导入 4 条");
    expect(text).toContain("新增体重记录 1 条");
    expect(text).toContain("跳过重复 4 条");
  });
});

describe("YAN FITNESS 是独立 APP，不依赖盐AI 前端", () => {
  const srcRoot = path.join(__dirname, "..", "src");

  const walk = (dir: string): string[] =>
    fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const full = path.join(dir, entry.name);
      return entry.isDirectory() ? walk(full) : [full];
    });

  it("源码里没有跨工程引用盐AI 前端或 mobile 目录", () => {
    const offenders: string[] = [];
    for (const file of walk(srcRoot)) {
      const text = fs.readFileSync(file, "utf8");
      if (/from\s+["'][^"']*mobile\//.test(text) || /from\s+["'][^"']*\.\.\/mobile/.test(text)) {
        offenders.push(path.relative(srcRoot, file));
      }
    }
    expect(offenders).toEqual([]);
  });

  it("登录与账号走自己的 API 客户端，没有引用盐AI 前端页面", () => {
    const app = fs.readFileSync(path.join(__dirname, "..", "App.tsx"), "utf8");
    expect(app).toContain("./src/screens/");
    expect(app).not.toMatch(/\.\.\/mobile/);
  });
});
