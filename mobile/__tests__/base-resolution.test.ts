/**
 * release 包地址决策的自动化证据。
 *
 * 目的：证明“正式包里没有服务器地址时，不会隐式回落到 localhost/127.0.0.1”，
 * 而是返回空字符串，由首屏「配置盐AI 服务器」强制用户填写真实 HTTPS 地址。
 */
import { resolveRuntimeBase } from "../src/api/config";

describe("服务器地址决策（release 兜底）", () => {
  test("release 且既无运行时配置也无构建注入：返回空字符串，不回退回环地址", () => {
    expect(resolveRuntimeBase(null, "", false)).toBe("");
  });

  test("release 有构建注入时直接用注入值", () => {
    expect(resolveRuntimeBase(null, "https://api.example.com/", false)).toBe(
      "https://api.example.com",
    );
  });

  test("运行时配置优先级最高（用户首屏填写的地址覆盖构建注入）", () => {
    expect(
      resolveRuntimeBase("https://runtime.example.com/", "https://build.example.com", false),
    ).toBe("https://runtime.example.com");
  });

  test("开发环境才允许回环兜底，且仅作为最后一档", () => {
    expect(resolveRuntimeBase(null, "", true, () => "http://127.0.0.1:8000")).toBe(
      "http://127.0.0.1:8000",
    );
  });

  test("运行时配置存在时，即使处于开发环境也不使用兜底地址", () => {
    let called = false;
    const fallback = () => {
      called = true;
      return "http://127.0.0.1:8000";
    };
    expect(resolveRuntimeBase("https://runtime.example.com", "", true, fallback)).toBe(
      "https://runtime.example.com",
    );
    expect(called).toBe(false);
  });
});
