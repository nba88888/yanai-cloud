import {
  ApiBaseConfigError,
  assertProductionReady,
  hostOf,
  isLoopbackUrl,
  probeConnection,
  resolveApiBase,
} from "../src/api/config";
import { validateServerBase } from "../src/api/config";

describe("resolveApiBase", () => {
  it("使用 EXPO_PUBLIC_API_BASE 并去掉尾部斜杠", () => {
    const info = resolveApiBase({ EXPO_PUBLIC_API_BASE: "https://api.yanai.example.com/" });
    expect(info.baseUrl).toBe("https://api.yanai.example.com");
    expect(info.source).toBe("env");
    expect(info.isLoopback).toBe(false);
    expect(info.warning).toBeNull();
  });

  it("回环地址标记为 loopback 并给出警告", () => {
    const info = resolveApiBase({ EXPO_PUBLIC_API_BASE: "http://10.0.2.2:8000" });
    expect(info.isLoopback).toBe(true);
    expect(info.warning).toContain("回环");
  });

  it("未配置时退回本机地址并明确不是正式服务器", () => {
    const info = resolveApiBase({});
    expect(info.source).toBe("loopback-default");
    expect(info.isLoopback).toBe(true);
    expect(info.warning).toContain("不是正式服务器");
  });
});

describe("isLoopbackUrl / hostOf", () => {
  it("识别常见回环写法", () => {
    expect(isLoopbackUrl("http://localhost:8000")).toBe(true);
    expect(isLoopbackUrl("http://127.0.0.1")).toBe(true);
    expect(isLoopbackUrl("http://10.0.2.2:8000")).toBe(true);
    expect(isLoopbackUrl("http://[::1]:8000")).toBe(true);
    expect(isLoopbackUrl("https://app.localhost")).toBe(true);
  });

  it("内网段也算不可达（正式包同样拒绝）", () => {
    // 192.168/172.16/10 段手机连不上公网，按"不可用地址"处理
    expect(isLoopbackUrl("http://192.168.1.20:8000")).toBe(true);
    expect(isLoopbackUrl("http://172.20.0.5:8000")).toBe(true);
    expect(isLoopbackUrl("http://10.1.2.3:8000")).toBe(true);
  });

  it("公网域名不算回环", () => {
    expect(isLoopbackUrl("https://api.yanai-cloud.cn")).toBe(false);
    expect(hostOf("https://api.yanai-cloud.cn:443/v1")).toBe("api.yanai-cloud.cn");
  });
});

describe("assertProductionReady", () => {
  it("release 构建使用回环地址直接报错", () => {
    const info = resolveApiBase({});
    expect(() => assertProductionReady(info, false)).toThrow(ApiBaseConfigError);
  });

  it("release 构建有正式地址时通过，dev 允许回环", () => {
    const prod = resolveApiBase({ EXPO_PUBLIC_API_BASE: "https://api.yanai.example.com" });
    expect(() => assertProductionReady(prod, false)).not.toThrow();
    expect(() => assertProductionReady(resolveApiBase({}), true)).not.toThrow();
  });
});

describe("probeConnection", () => {
  const okFetch = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ status: "ok" }),
  });

  it("成功时返回延迟与状态", async () => {
    const result = await probeConnection("https://api.yanai.example.com/", okFetch);
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.status).toBe("ok");
      expect(result.latencyMs).toBeGreaterThanOrEqual(0);
    }
  });

  it("非 2xx 时返回错误信息", async () => {
    const result = await probeConnection("https://api.yanai.example.com", async () => ({
      ok: false,
      status: 502,
      json: async () => ({}),
    }));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("502");
  });

  it("超时会中止请求并报告超时", async () => {
    const slowFetch = (_url: string, init?: { signal?: AbortSignal }) =>
      new Promise<never>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
      });
    const result = await probeConnection("https://api.yanai.example.com", slowFetch, 30);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("超时");
  });
});

describe("运行时服务器配置", () => {
  it("接受正式 https 地址并规范化", () => {
    expect(validateServerBase(" https://ai.example.com/ ")).toBe("https://ai.example.com");
  });

  it("拒绝回环地址与非法协议", () => {
    expect(() => validateServerBase("http://127.0.0.1:8000")).toThrow(ApiBaseConfigError);
    expect(() => validateServerBase("http://localhost:8000")).toThrow(ApiBaseConfigError);
    expect(() => validateServerBase("ftp://ai.example.com")).toThrow(ApiBaseConfigError);
    expect(() => validateServerBase("")).toThrow(ApiBaseConfigError);
  });
});
