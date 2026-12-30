import { expect, test } from "@playwright/test";
import { gotoView, issuePairCode, registerAndEnter, registerDevice, uniqueEmail } from "./helpers";

test.describe("设备任务中心 · 桌面", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) < 1000, "桌面专属用例");

  test("未配对设备时如实显示空状态，不伪造在线设备", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("dev-empty"));
    await gotoView(page, "Windows 电脑助手");

    await expect(page.getByRole("heading", { name: "Windows 电脑助手" })).toBeVisible();
    await expect(page.locator(".devStats .statCard").first()).toContainText("0");
    await expect(page.locator(".cardHint").filter({ hasText: "还没有任何设备接入" })).toBeVisible();
    // 必须如实标注 Bridge 未接入，不能让人以为现在就能远程控制电脑
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("Windows Bridge");
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("尚未接入");
    await expect(page.getByTestId("bridge-disclaimer")).toContainText("还不能远程控制电脑");
    await expect(page.locator(".devItem")).toHaveCount(0);
    await expect(page.locator(".taskRow")).toHaveCount(0);
  });

  test("配对码接入设备，只读任务排队并由设备回执成已完成", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("dev-pair"));
    await gotoView(page, "Windows 电脑助手");

    const pair = await issuePairCode(page);
    expect(pair.code).toMatch(/^[A-Z0-9]{4}-[A-Z0-9]{4}$/);
    const device = await registerDevice(page, pair.code, "E2E 办公室机器");

    await page.getByRole("button", { name: /刷新/ }).click();
    await expect(page.locator(".devItem")).toContainText("E2E 办公室机器");
    await expect(page.locator(".devItem .devPill.ok")).toContainText("在线");

    // 只读指令（默认"查询环境"）提交后直接进队列
    await page.getByRole("button", { name: /提交并排队/ }).click();
    const row = page.locator(".taskRow").filter({ hasText: "查询环境" }).first();
    await expect(row.locator(".taskPill")).toContainText("已排队");

    // 设备端真实领取并回执
    const claim = await page.request.post("/backend/api/v1/agent/claim", {
      headers: { Authorization: `Bearer ${device.device_token}` },
    });
    expect(claim.ok()).toBeTruthy();
    const claimed = (await claim.json()).task;
    expect(claimed.kind).toBe("env");
    expect(claimed.attempts).toBe(1);

    const report = await page.request.post(`/backend/api/v1/agent/tasks/${claimed.task_uid}/result`, {
      headers: { Authorization: `Bearer ${device.device_token}` },
      data: { status: "succeeded", result: "主机名：E2E-PC\nPython 3.12", exit_code: 0 },
    });
    expect(report.ok()).toBeTruthy();

    await page.getByRole("button", { name: /刷新/ }).click();
    const done = page.locator(".taskRow").filter({ hasText: "查询环境" }).first();
    await expect(done.locator(".taskPill")).toContainText("已完成");
    await done.locator(".taskHead").click();
    await expect(done.locator(".taskPre.result")).toContainText("E2E-PC");
    await expect(done.locator(".taskKv").filter({ hasText: "执行次数" })).toContainText("1");
  });

  test("删除文件必须二次确认才下发，写类指令先进待审批", async ({ page }) => {
    await registerAndEnter(page, uniqueEmail("dev-destructive"));
    await gotoView(page, "Windows 电脑助手");
    const pair = await issuePairCode(page);
    await registerDevice(page, pair.code, "E2E 破坏性机器");
    await page.getByRole("button", { name: /刷新/ }).click();
    await expect(page.locator(".devItem")).toContainText("E2E 破坏性机器");

    await page.getByLabel("指令类型").selectOption("delete_file");
    await page.getByLabel("文件/目录路径").fill("C:\\tmp\\e2e-delete.txt");
    await page.getByRole("button", { name: /提交（需审批）/ }).click();

    const row = page.locator(".taskRow").filter({ hasText: "删除文件" }).first();
    await expect(row.locator(".taskPill")).toContainText("待审批");
    await expect(row.locator(".taskMeta")).toContainText("破坏性");

    await row.locator(".taskHead").click();
    await expect(row.locator(".taskKv").filter({ hasText: "审批有效期" })).toContainText("自动作废");

    // 第一次弹确认框：取消 → 仍是待审批
    page.once("dialog", (d) => void d.dismiss());
    await row.getByRole("button", { name: /确认并批准/ }).click();
    await expect(row.locator(".taskPill")).toContainText("待审批");

    // 第二次确认 → 进入队列
    page.once("dialog", (d) => void d.accept());
    await row.getByRole("button", { name: /确认并批准/ }).click();
    await expect(row.locator(".taskPill")).toContainText("已排队");
  });
});
