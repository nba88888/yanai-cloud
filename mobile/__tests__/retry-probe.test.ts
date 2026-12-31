/**
 * 启动连接重试逻辑的自动化证据：正式版安装包连不上时自动重试，最终失败给出中文原因。
 */
import { probeWithRetry } from "../src/api/config";

type FakeResponse = { ok: boolean; status: number; json: () => Promise<unknown> };

function failing(times: number, then: FakeResponse | Error) {
  let calls = 0;
  const fetchImpl = async (): Promise<FakeResponse> => {
    calls += 1;
    if (calls <= times) throw new Error("网络不可达");
    if (then instanceof Error) throw then;
    return then;
  };
  return { fetchImpl, calls: () => calls };
}

const okResponse: FakeResponse = { ok: true, status: 200, json: async () => ({ ok: true, status: "ok" }) };

describe("启动连接重试", () => {
  test("前两次失败、第三次成功：共尝试 3 次并回报中文失败原因", async () => {
    const { fetchImpl } = failing(2, okResponse);
    const seen: string[] = [];
    const result = await probeWithRetry("https://api.example.com", fetchImpl, {
      attempts: 3,
      sleep: async () => undefined,
      onAttempt: (info) => seen.push(`${info.attempt}/${info.total}:${info.error}`),
    });
    expect(result.ok).toBe(true);
    expect(result.attempts).toBe(3);
    expect(seen).toEqual(["1/3:网络不可达", "2/3:网络不可达"]);
  });

  test("三次全失败：判定离线，保留最后一次错误", async () => {
    const { fetchImpl } = failing(9, okResponse);
    const result = await probeWithRetry("https://api.example.com", fetchImpl, {
      attempts: 3,
      sleep: async () => undefined,
    });
    expect(result.ok).toBe(false);
    expect(result.attempts).toBe(3);
    expect(result).toMatchObject({ error: "网络不可达" });
  });

  test("服务器返回 5xx 也算失败并重试", async () => {
    const { fetchImpl } = failing(1, { ok: false, status: 503, json: async () => ({}) });
    const result = await probeWithRetry("https://api.example.com", fetchImpl, {
      attempts: 2,
      sleep: async () => undefined,
    });
    expect(result.ok).toBe(false);
    expect(result).toMatchObject({ error: "服务器返回 HTTP 503" });
  });
});
