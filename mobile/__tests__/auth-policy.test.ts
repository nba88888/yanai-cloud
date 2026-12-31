import {
  accountTitle,
  bindSuccessMessage,
  codeProblem,
  guestHint,
  isGuest,
  normalizeCode,
  parseMagicToken,
  primaryActionLabel,
  shouldPromptBiometric,
  validateEmail,
} from "../src/auth/policy";

const guestUser = { id: 1, email: null, display_name: "盐AI访客", is_guest: true, created_at: "2026-12-31T00:00:00Z" };
const memberUser = { id: 2, email: "me@example.com", display_name: "我", is_guest: false, created_at: "2026-12-31T00:00:00Z" };

describe("访客与正式账号的区分", () => {
  it("访客标记优先于邮箱判断", () => {
    expect(isGuest(guestUser)).toBe(true);
    expect(isGuest(memberUser)).toBe(false);
    expect(isGuest(null)).toBe(false);
  });

  it("老服务端没返回 is_guest 时按邮箱是否为空兜底", () => {
    expect(isGuest({ ...memberUser, is_guest: undefined, email: null })).toBe(true);
    expect(isGuest({ ...memberUser, is_guest: undefined })).toBe(false);
  });

  it("标题文案全中文且不刺激用户", () => {
    expect(accountTitle(guestUser)).toBe("访客模式");
    expect(accountTitle(memberUser)).toBe("me@example.com");
  });

  it("访客提示说明绑定不会丢数据", () => {
    const hint = guestHint(guestUser);
    expect(hint).toContain("不会丢");
    expect(guestHint(memberUser)).toBeNull();
  });
});

describe("邮箱与验证码输入", () => {
  it("合法邮箱通过", () => {
    expect(validateEmail("me@example.com")).toBeNull();
    expect(validateEmail("  me@example.com  ")).toBeNull();
  });

  it("非法邮箱给出中文原因", () => {
    expect(validateEmail("")).toContain("请填写");
    expect(validateEmail("abc")).toContain("格式");
    expect(validateEmail("a@b")).toContain("格式");
  });

  it("验证码只保留 6 位数字", () => {
    expect(normalizeCode("12 34-56")).toBe("123456");
    expect(normalizeCode("12345678")).toBe("123456");
    expect(codeProblem("")).toContain("请填写");
    expect(codeProblem("123")).toContain("6 位");
    expect(codeProblem("123456")).toBeNull();
  });
});

describe("主按钮与提示文案", () => {
  it("访客是绑定，不是注册", () => {
    expect(primaryActionLabel(true)).toContain("绑定");
    expect(primaryActionLabel(false)).toBe("登录");
  });

  it("绑定成功提示包含邮箱与保留承诺", () => {
    const msg = bindSuccessMessage("a@b.com");
    expect(msg).toContain("a@b.com");
    expect(msg).toContain("保留");
  });
});

describe("登录链接 token 解析", () => {
  it("支持 query 与 hash", () => {
    expect(parseMagicToken("yanai://auth/link?token=abcdefgh")).toBe("abcdefgh");
    expect(parseMagicToken("https://api.example.com/auth/link#token=abcdefgh")).toBe("abcdefgh");
  });

  it("非法或缺失返回 null", () => {
    expect(parseMagicToken(null)).toBeNull();
    expect(parseMagicToken("yanai://auth/link")).toBeNull();
    expect(parseMagicToken("yanai://auth/link?token=short")).toBeNull();
  });
});

describe("生物识别解锁门槛", () => {
  it("只有开启且有会话才拦截", () => {
    expect(shouldPromptBiometric(true, true)).toBe(true);
    expect(shouldPromptBiometric(true, false)).toBe(false);
    expect(shouldPromptBiometric(false, true)).toBe(false);
  });
});
