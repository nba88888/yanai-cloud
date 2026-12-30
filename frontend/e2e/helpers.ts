import { expect, type Page } from "@playwright/test";

export const PASSWORD = "Passw0rd!2345";

export function uniqueEmail(prefix = "e2e"): string {
  const stamp = Date.now().toString(36);
  const rand = Math.floor(Math.random() * 1e6).toString(36);
  return `${prefix}.${stamp}.${rand}@example.com`;
}

/** 走真实界面注册并进入工作台（不使用任何测试后门）。 */
export async function registerAndEnter(page: Page, email = uniqueEmail()): Promise<string> {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "还没有账号？注册" })).toBeVisible();
  await page.getByRole("button", { name: "还没有账号？注册" }).click();
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel("密码").fill(PASSWORD);
  await page.getByRole("button", { name: "注册并登录" }).click();
  await expect(page.locator(".shell")).toBeVisible();
  return email;
}

/** 侧栏导航项按 aria-label 精确定位（左下角还有同名按钮，不能只用 name 匹配）。 */
export async function gotoView(page: Page, label: string): Promise<void> {
  await page.locator(`.navItem[aria-label="${label}"]`).first().click();
}

export type PairCode = { code: string; expires_at: string };

/** 在页面上点"生成配对码"，返回页面真实请求拿到的配对码。 */
export async function issuePairCode(page: Page): Promise<PairCode> {
  const [resp] = await Promise.all([
    page.waitForResponse((r) => r.url().includes("/devices/pair-code") && r.request().method() === "POST"),
    page.getByRole("button", { name: /生成配对码/ }).click(),
  ]);
  expect(resp.ok()).toBeTruthy();
  return (await resp.json()) as PairCode;
}

/** 用配对码走真实 HTTP 注册一台设备（模拟设备端 CLI，不走界面后门）。 */
export async function registerDevice(page: Page, code: string, name = "E2E 机器"): Promise<{ device_id: number; device_token: string }> {
  const res = await page.request.post("/backend/api/v1/agent/register", {
    data: {
      code,
      name,
      platform: "windows",
      agent_version: "e2e-0.2.0",
      capabilities: ["env", "read_file", "list_dir", "command"],
    },
  });
  expect(res.status()).toBe(201);
  return (await res.json()) as { device_id: number; device_token: string };
}

/** 第七阶段（专业工作台）用到的界面检查工具，与设备中心用例共用同一份 helpers。 */
export function sidebarBackground(page: Page) {
  return page.locator(".sidebar").evaluate((el) => getComputedStyle(el).backgroundColor);
}

export function noHorizontalOverflow(page: Page) {
  return page.evaluate(() => {
    const doc = document.scrollingElement || document.documentElement;
    return { scrollWidth: doc.scrollWidth, innerWidth: window.innerWidth };
  });
}
