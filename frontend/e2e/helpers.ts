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

/** 侧栏导航项。按 aria-label 精确定位：页面左下角还有同名按钮（如"设置中心"快捷入口）。 */
export async function gotoView(page: Page, label: string): Promise<void> {
  const nav = page.locator(`.navItem[aria-label="${label}"]`);
  if (await nav.count()) {
    await nav.first().click();
    return;
  }
  // 手机端导航条（底部）
  await page.getByRole("button", { name: label, exact: true }).first().click();
}

export function sidebarBackground(page: Page) {
  return page.locator(".sidebar").evaluate((el) => getComputedStyle(el).backgroundColor);
}

export function noHorizontalOverflow(page: Page) {
  return page.evaluate(() => {
    const doc = document.scrollingElement || document.documentElement;
    return { scrollWidth: doc.scrollWidth, innerWidth: window.innerWidth };
  });
}
