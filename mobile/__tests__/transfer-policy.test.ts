import {
  CLAIM_POLL_INTERVAL_MS,
  countdownText,
  normalizeTransferCode,
  parseTransferPayload,
  transferCodeProblem,
  transferFailureText,
} from "../src/auth/transfer";

describe("跨设备迁移口令归一化", () => {
  it("接受手输的小写与空格", () => {
    expect(normalizeTransferCode("abcd efgh")).toBe("ABCD-EFGH");
    expect(normalizeTransferCode("ABCD-EFGH")).toBe("ABCD-EFGH");
    expect(normalizeTransferCode(" abcdefgh ")).toBe("ABCD-EFGH");
  });

  it("拒绝长度不对或含 0/1/I/O 的口令", () => {
    expect(normalizeTransferCode("ABC")).toBe("");
    expect(normalizeTransferCode("ABCD-EFGI")).toBe("");
    expect(normalizeTransferCode("ABCD-EFG0")).toBe("");
    expect(normalizeTransferCode("")).toBe("");
    expect(normalizeTransferCode(null)).toBe("");
  });

  it("给出可照着改的中文提示", () => {
    expect(transferCodeProblem("")).toContain("8 位口令");
    expect(transferCodeProblem("ABCD-EFGI")).toContain("不含 0、1、I、O");
    expect(transferCodeProblem("ABCD-EFGH")).toBeNull();
  });
});

describe("二维码内容解析", () => {
  it("支持完整链接与裸口令两种形式", () => {
    expect(parseTransferPayload("yanai://device-transfer?code=ABCD-EFGH")).toBe("ABCD-EFGH");
    expect(parseTransferPayload("https://x.test/t?code=ABCDEFGH")).toBe("ABCD-EFGH");
    expect(parseTransferPayload("ABCD-EFGH")).toBe("ABCD-EFGH");
  });

  it("无关二维码不返回口令", () => {
    expect(parseTransferPayload("https://example.com/hello")).toBe("");
    expect(parseTransferPayload("随便一段文字")).toBe("");
    expect(parseTransferPayload("")).toBe("");
  });
});

describe("倒计时文案", () => {
  it("按剩余秒数给出中文", () => {
    expect(countdownText(299)).toBe("还剩 4 分 59 秒");
    expect(countdownText(59)).toBe("还剩 59 秒");
    expect(countdownText(0)).toBe("口令已过期");
    expect(countdownText(-5)).toBe("口令已过期");
    expect(countdownText(Number.NaN)).toBe("口令有效期未知");
  });
});

describe("错误翻译", () => {
  it("过期与重复使用要提示重新生成", () => {
    expect(transferFailureText(410).expired).toBe(true);
    expect(transferFailureText(410).message).toContain("重新生成");
    expect(transferFailureText(404).message).toContain("重新生成");
    expect(transferFailureText(403).message).toContain("重新生成");
  });

  it("未批准（409）不要求重新生成，只提示等待旧设备", () => {
    const failure = transferFailureText(409);
    expect(failure.expired).toBe(true);
    expect(failure.message).toContain("还没有批准");
  });

  it("网络失败与服务器错误要可重试", () => {
    expect(transferFailureText(0).retryable).toBe(true);
    expect(transferFailureText(0).message).toContain("网络");
    expect(transferFailureText(500, "后端炸了").message).toBe("后端炸了");
    expect(transferFailureText(500, "后端炸了").retryable).toBe(true);
  });

  it("未登录旧设备要明确说需要先登录", () => {
    expect(transferFailureText(401).message).toContain("先登录");
  });

  it("轮询间隔是固定且合理的", () => {
    expect(CLAIM_POLL_INTERVAL_MS).toBe(2000);
  });
});
