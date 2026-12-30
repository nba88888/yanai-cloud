import { expect, test } from "@playwright/test";
import { gotoView, noHorizontalOverflow, registerAndEnter, sidebarBackground, uniqueEmail } from "./helpers";

test.describe("专业工作台 · 桌面", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) < 1000, "桌面专属用例");

  test("注册后进入工作台，导航与页面都是真实数据", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("desk"));

    // 欢迎页只在没有打开对话时出现
    await expect(page.getByRole("heading", { name: "让全球 AI，成为你的工作伙伴。" })).toBeVisible();
    await expect(page.locator(".topbarLeft")).toContainText("云端工作台");

    // 模型中心：模型数量与"未连接"标记必须和 /api/v1/models 的真实返回一致
    const catalog = await page.request.get("/backend/api/v1/models").then((r) => r.json());
    await gotoView(page, "模型中心");
    await expect(page.getByRole("heading", { name: "模型中心" })).toBeVisible();
    await expect(page.locator(".grid2 > .card")).not.toHaveCount(0);
    expect(
      await page.locator(".grid2 > .card").count(),
      "模型卡片数量不应少于目录里的模型数",
    ).toBeGreaterThanOrEqual(catalog.total_count);
    await expect(page.locator(".topbar .pageTag")).toContainText(
      catalog.configured_count === 0 ? "无模型 Key" : "已连接",
    );
    await expect(page.locator(".grid2 .pillMuted")).toHaveCount(catalog.total_count - catalog.configured_count);

    // 使用统计：新账号没有任何真实调用
    await gotoView(page, "使用统计");
    await expect(page.getByRole("heading", { name: "使用统计" })).toBeVisible();
    await expect(page.locator(".statCard").first()).toContainText("0");
    await expect(page.locator(".page").last()).toContainText("还没有真实调用记录");

    // 智能体中心 / Windows 助手必须明确标注未实现，不能伪装
    await gotoView(page, "智能体中心");
    await expect(page.locator(".placeholderCard")).toContainText("智能体运行时尚未实现");
    await expect(page.getByText("未接入 · 如实标注").first()).toBeVisible();
    // 第八阶段之后"Windows 电脑助手"是真实设备中心：必须如实标注 Bridge 未接入、不能控制电脑
    await gotoView(page, "Windows 电脑助手");
    await expect(page.getByRole("heading", { name: "Windows 电脑助手" })).toBeVisible();
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("尚未接入");
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("不能远程控制电脑");
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("可控制电脑=false");
    await expect(page.locator(".devItem")).toHaveCount(0);

    // 设置中心四个标签都在
    await gotoView(page, "设置中心");
    await expect(page.getByRole("heading", { name: "设置中心" })).toBeVisible();
    for (const tab of ["外观与壁纸", "登录设备", "修改密码", "模型与用量"]) {
      await expect(page.getByRole("button", { name: tab })).toBeVisible();
    }
  });

  test("四套主题真正改变外观，并跨刷新持久化", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("theme"));
    await gotoView(page, "设置中心");

    const before = await sidebarBackground(page);
    const swatches: { label: string; theme: string }[] = [
      { label: "切换到高级玻璃质感", theme: "glass" },
      { label: "切换到未来蓝", theme: "future-blue" },
      { label: "切换到简约银白", theme: "silver" },
      { label: "切换到深空科技", theme: "deep-space" },
    ];
    const seen = new Set<string>([before]);
    for (const s of swatches) {
      await page.getByRole("button", { name: s.label }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", s.theme);
      const color = await sidebarBackground(page);
      seen.add(color);
    }
    expect(seen.size, "四套主题至少要产生不同的实际配色").toBeGreaterThan(1);

    // 换成浅色主题后刷新：服务端保存的主题仍然生效
    await page.getByRole("button", { name: "切换到简约银白" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "silver");
    await page.reload();
    await expect(page.locator(".shell")).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "silver");
  });

  test("壁纸与侧栏收起状态保存到账号，刷新后仍生效", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("wall"));
    await gotoView(page, "设置中心");

    await page.getByRole("button", { name: "使用壁纸 极光弧线" }).click();
    await expect(page.locator(".appBackdrop")).toHaveClass(/wall-aurora/);

    await page.getByRole("button", { name: "使用壁纸 网格地平线" }).click();
    await expect(page.locator(".appBackdrop")).toHaveClass(/wall-grid/);

    // 亮度滑杆：键盘调整也必须落库（回归：原来只在鼠标松开时保存）
    const brightness = page.locator(".sliderRow input[type=range]").first();
    await brightness.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.locator(".sliderRow output").first()).toHaveText("101%");

    await page.getByRole("button", { name: "收起侧栏" }).click();
    await expect(page.locator(".sidebar")).toHaveClass(/collapsed/);

    await page.reload();
    await expect(page.locator(".shell")).toBeVisible();
    await expect(page.locator(".appBackdrop")).toHaveClass(/wall-grid/);
    await expect(page.locator(".sidebar")).toHaveClass(/collapsed/);
    await page.getByRole("button", { name: "展开侧栏" }).click();
    await expect(page.locator(".sidebar")).not.toHaveClass(/collapsed/);
  });

  test("没有模型 Key 时发送消息：如实保存到云端，不伪造回复", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("chat"));
    await expect(page.locator(".safeLabel")).toContainText("未配置模型 Key");

    const text = "端到端测试：这条消息应当被真实保存到云端。";
    await page.getByPlaceholder("向盐AI提问，或描述你要完成的工作……").fill(text);
    await page.getByRole("button", { name: "发送" }).click();

    await expect(page.locator(".message.user").last()).toContainText("端到端测试");
    await expect(page.locator(".noticeRow")).toContainText("没有配置任何厂商 API Key");
    // 不能出现假装成功的 AI 回复
    await expect(page.locator(".message.assistant")).toHaveCount(0);

    // 刷新后从云端重新加载：打开侧栏里那条对话，消息必须来自服务端而不是前端内存
    await page.reload();
    await expect(page.locator(".shell")).toBeVisible();
    await page.locator(".convItem", { hasText: "端到端测试" }).first().click();
    await expect(page.locator(".message.user").last()).toContainText("端到端测试");
  });

  test("退出登录后不残留上一个账号的用量与主题", async ({ page }) => {
    const first = uniqueEmail("switch");
    await registerAndEnter(page, first);
    await gotoView(page, "设置中心");
    await page.getByRole("button", { name: "切换到简约银白" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "silver");

    await page.getByRole("button", { name: "退出登录" }).click();
    await expect(page.locator("h1", { hasText: "登录盐AI" })).toBeVisible();
    // 退出后主题回到默认，避免下一位使用者看到别人的配色
    await expect(page.locator("html")).toHaveAttribute("data-theme", "deep-space");

    const second = uniqueEmail("switch2");
    await page.getByRole("button", { name: "还没有账号？注册" }).click();
    await page.getByLabel("邮箱").fill(second);
    await page.getByLabel("密码").fill("Passw0rd!2345");
    await page.getByRole("button", { name: "注册并登录" }).click();
    await expect(page.locator(".shell")).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "deep-space");
    await gotoView(page, "使用统计");
    await expect(page.locator(".statCard").first()).toContainText("0");
  });

  test("桌面布局没有横向溢出", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("layout"));
    const size = await noHorizontalOverflow(page);
    expect(size.scrollWidth).toBeLessThanOrEqual(size.innerWidth + 1);
  });
});
