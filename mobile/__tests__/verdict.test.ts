import { theme, verdictColor, verdictStyle } from "../src/theme";

describe("真实性等级的本地展示口径", () => {
  test("七个后端等级都有颜色映射", () => {
    for (const key of [
      "ok",
      "sourced_unverified",
      "insufficient",
      "unverified",
      "retrieval_failed",
      "retrieval_timeout",
      "no_retrieval_channel",
    ]) {
      expect(verdictStyle[key]).toBeDefined();
    }
  });

  test("未知/空等级不会冒充绿色通过", () => {
    expect(verdictColor("verified")).toBe(theme.textDim);
    expect(verdictColor(null)).toBe(theme.textDim);
    expect(verdictColor("ok")).toBe(theme.ok);
  });
});
