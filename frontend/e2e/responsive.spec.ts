import { expect, test } from "@playwright/test";
import { gotoView, noHorizontalOverflow, registerAndEnter, uniqueEmail } from "./helpers";

test.describe("专业工作台 · 手机与平板", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) >= 1000, "小屏专属用例");

  test("底部导航可用，页面不横向溢出", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("mobile"));
    await expect(page.locator(".shell")).toBeVisible();

    const nav = page.locator(".sidebar");
    const box = await nav.boundingBox();
    const size = await page.evaluate(() => ({ h: window.innerHeight, w: window.innerWidth }));
    expect(box).not.toBeNull();
    if (size.w <= 720) {
      // 手机（<=720px）：侧栏变成贴底的导航条，高度约 62px
      expect(box!.y + box!.height).toBeGreaterThan(size.h - 4);
      expect(box!.height).toBeLessThanOrEqual(70);
    } else {
      // 平板（721–999px）：侧栏仍是左侧竖栏，不压住内容
      expect(box!.height).toBeLessThanOrEqual(size.h);
      expect(box!.width).toBeLessThanOrEqual(size.w * 0.45);
    }

    const overflow = await noHorizontalOverflow(page);
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.innerWidth + 1);

    // 导航切换在手机上依然真实可用
    await gotoView(page, "模型中心");
    await expect(page.getByRole("heading", { name: "模型中心" })).toBeVisible();
    await gotoView(page, "智能体中心");
    await expect(page.locator(".placeholderCard")).toContainText("尚未实现");
    await gotoView(page, "设置中心");
    await page.getByRole("button", { name: "外观与壁纸" }).click();
    await page.getByRole("button", { name: "切换到未来蓝" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "future-blue");

    // 底部导航不能盖住输入区：滚到输入框仍然可点
    await gotoView(page, "AI 对话");
    const composer = page.getByPlaceholder("向盐AI提问，或描述你要完成的工作……");
    await composer.scrollIntoViewIfNeeded();
    await expect(composer).toBeVisible();
    await composer.fill("手机端输入验证");
    await expect(page.getByRole("button", { name: "发送" })).toBeEnabled();

    const after = await noHorizontalOverflow(page);
    expect(after.scrollWidth).toBeLessThanOrEqual(after.innerWidth + 1);
  });

  test("平板：统计卡片两列排布，内容不重叠", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("tablet"));
    await gotoView(page, "使用统计");
    await expect(page.getByRole("heading", { name: "使用统计" })).toBeVisible();

    const width = page.viewportSize()!.width;
    const columns = await page.locator(".grid4").first().evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(" ").length);
    if (width <= 1080) {
      expect(columns, "平板宽度下统计卡片应为 2 列").toBe(2);
    }

    const topbar = await page.locator(".topbar").boundingBox();
    const content = await page.locator(".content").boundingBox();
    expect(topbar!.y + topbar!.height).toBeLessThanOrEqual(content!.y + 1);
  });
});
