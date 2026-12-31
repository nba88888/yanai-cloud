import {
  consentSummary,
  deleteConfirmPhrase,
  goalLabel,
  metricText,
  nutritionHint,
  parseGrams,
  parseWeight,
  setSummary,
  videoAnalysisNote,
  weekRangeText,
} from "../src/utils/format";

describe("YAN FITNESS 展示与校验逻辑", () => {
  it("目标名称全部是简体中文", () => {
    expect(goalLabel("lose_fat")).toBe("减脂");
    expect(goalLabel("build_muscle")).toBe("增肌");
    expect(goalLabel(null)).toBe("维持");
  });

  it("空数据显示破折号而不是 0", () => {
    expect(metricText(null, "kg")).toBe("—");
    expect(metricText(80.54, "kg")).toBe("80.5kg");
  });

  it("营养提示能区分超出、差蛋白和正常三种状态", () => {
    expect(nutritionHint(-350, 10, "lose_fat")).toContain("超出目标 350 千卡");
    expect(nutritionHint(500, 60, "build_muscle")).toContain("蛋白质");
    expect(nutritionHint(100, 5, "maintain")).toContain("节奏不错");
  });

  it("训练日的增肌提示不会让人饿着", () => {
    expect(nutritionHint(900, 10, "build_muscle")).toContain("不要饿着");
    expect(nutritionHint(900, 10, "lose_fat")).toContain("蔬菜");
  });

  it("体重校验拒绝明显不合理的输入", () => {
    expect(parseWeight("80.5")).toEqual({ ok: true, value: 80.5 });
    expect(parseWeight("80,5")).toEqual({ ok: true, value: 80.5 });
    expect(parseWeight("")).toMatchObject({ ok: false });
    expect(parseWeight("5")).toMatchObject({ ok: false, message: expect.stringContaining("25-300") });
    expect(parseWeight("500")).toMatchObject({ ok: false });
  });

  it("份量校验拒绝 0 和超大值", () => {
    expect(parseGrams("150")).toEqual({ ok: true, value: 150 });
    expect(parseGrams("0")).toMatchObject({ ok: false });
    expect(parseGrams("5000")).toMatchObject({ ok: false });
  });

  it("授权提示明确说授权后才能保存", () => {
    expect(consentSummary(false)).toContain("尚未授权");
    expect(consentSummary(true)).toContain("随时撤回");
  });

  it("删除口令与后端约定一致", () => {
    expect(deleteConfirmPhrase()).toBe("删除我的健身饮食数据");
  });

  it("组记录格式对自重也友好", () => {
    expect(setSummary(60, 10)).toBe("60kg × 10 次");
    expect(setSummary(null, 12)).toBe("自重 × 12 次");
  });

  it("周区间与视频说明不含英文承诺", () => {
    expect(weekRangeText("2026-01-05", "2026-01-11")).toBe("2026-01-05 至 2026-01-11");
    expect(videoAnalysisNote()).toContain("尚未接入");
  });
});
