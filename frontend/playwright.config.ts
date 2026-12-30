import { defineConfig, devices } from "@playwright/test";

/**
 * 端到端测试配置（专业工作台 / 响应式 / 设备任务中心共用）。
 * 前置：后端 FastAPI（默认 8000）与前端 next start（默认 3000）都在跑，
 * 且后端处于"没有配置任何厂商 API Key、并关闭免密钥通道"的状态
 * （YANAI_DISABLE_KEYLESS=1），否则用例会真的去调公网免费通道，结果不可复现。
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  retries: 1,
  workers: 1,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://127.0.0.1:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "tablet", use: { ...devices["Desktop Chrome"], viewport: { width: 820, height: 1180 }, isMobile: false } },
    { name: "mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
  ],
});
