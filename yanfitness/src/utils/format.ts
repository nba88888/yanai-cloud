/** 纯展示/校验逻辑，单独放这里以便被 Jest 直接测试（不依赖 React Native 运行时）。 */

export const GOAL_LABELS: Record<string, string> = {
  lose_fat: "减脂",
  maintain: "维持",
  build_muscle: "增肌",
};

export const ACTIVITY_LABELS: Record<string, string> = {
  sedentary: "久坐",
  light: "轻度活动",
  moderate: "中等活动",
  high: "高强度活动",
};

export const SEX_LABELS: Record<string, string> = { male: "男", female: "女", other: "未填写" };

export const MEAL_LABELS: Record<string, string> = {
  breakfast: "早餐",
  lunch: "午餐",
  dinner: "晚餐",
  snack: "加餐",
};

export function goalLabel(goal: string | null | undefined): string {
  return GOAL_LABELS[goal ?? ""] ?? "维持";
}

export function metricText(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${Math.round(value * 10) / 10}${unit}`;
}

/** 今天的营养进度：先看热量，再看蛋白，给出可直接执行的一句提示。 */
export function nutritionHint(
  remainingKcal: number,
  remainingProtein: number,
  goal: string,
): string {
  if (remainingKcal < -200) return `今天已超出目标 ${Math.abs(Math.round(remainingKcal))} 千卡，接下来只喝水或无糖茶。`;
  if (remainingKcal < 0) return "今天基本吃到目标了，剩下只补水即可。";
  if (remainingProtein > 20) return `还差约 ${Math.round(remainingProtein)}g 蛋白质，可以补一份鸡胸肉或希腊酸奶。`;
  if (remainingKcal > 600 && goal === "build_muscle") return "距离目标还有不少，增肌期不要饿着，加一份主食和蛋白。";
  if (remainingKcal > 600 && goal === "lose_fat") return "还有余量，晚餐优先吃蔬菜和蛋白，主食控制在手掌大小。";
  return "今天节奏不错，按计划吃完即可。";
}

/** 体重输入校验：真人不可能填 0 或 300，超出明确提示。 */
export function parseWeight(raw: string): { ok: true; value: number } | { ok: false; message: string } {
  const value = Number((raw || "").replace(",", ".").trim());
  if (!raw || Number.isNaN(value)) return { ok: false, message: "请输入体重数字" };
  if (value < 25 || value > 300) return { ok: false, message: "体重需在 25-300 公斤之间" };
  return { ok: true, value: Math.round(value * 10) / 10 };
}

export function parseGrams(raw: string): { ok: true; value: number } | { ok: false; message: string } {
  const value = Number((raw || "").trim());
  if (!raw || Number.isNaN(value)) return { ok: false, message: "请输入份量（克）" };
  if (value <= 0 || value > 3000) return { ok: false, message: "份量需在 1-3000 克之间" };
  return { ok: true, value };
}

export function weekRangeText(start: string, end: string): string {
  return `${start} 至 ${end}`;
}

export function consentSummary(consent: boolean): string {
  return consent
    ? "已授权保存健康数据。你可以随时撤回授权、导出或删除全部数据。"
    : "尚未授权。授权后才会保存体重、体脂、围度、训练与饮食记录；不授权也能浏览动作库。";
}

export function deleteConfirmPhrase(): string {
  return "删除我的健身饮食数据";
}

export function setSummary(weight: number | null, reps: number | null): string {
  const w = weight === null ? "自重" : `${Math.round(weight * 10) / 10}kg`;
  return `${w} × ${reps ?? 0} 次`;
}

/** 训练录像页的定位说明：做到了什么、没有做什么，都写清楚。 */
/** 结束训练时的提示：没填时长就用开始时间估算，并说明会重算营养目标。 */
export function finishHint(minutes: number): string {
  if (minutes <= 0) return "还没开始训练。";
  return `已练约 ${minutes} 分钟；结束后会按实际时长与强度重算今天的营养目标。`;
}

/** AI 识别结果的中文摘要：明确"只是候选，要你确认份量"。 */
export function recognizeSummary(total: number, matched: number, unmatched: string[]): string {
  const parts = [`识别到 ${total} 种食物，已填入 ${matched} 种，请核对份量后再估算。`];
  if (unmatched.length) parts.push(`不在内置食物库、需要你手动选等价食物：${unmatched.join("、")}。`);
  return parts.join(" ");
}

/** Apple 健康导入结果的中文摘要。 */
export function healthSummary(res: {
  imported: number;
  skipped_duplicated: number;
  measurements_created: number;
  by_type: Record<string, number>;
}): string {
  const types = Object.entries(res.by_type)
    .map(([k, v]) => `${k} ${v} 条`)
    .join("、");
  return `已导入 ${res.imported} 条（${types || "无"}），新增体重记录 ${res.measurements_created} 条，跳过重复 ${res.skipped_duplicated} 条。`;
}

export function videoAnalysisNote(): string {
  return "当前版本可以拍摄并回看训练视频，配合动作要点与常见错误自查；AI 自动姿态识别需要端上姿态模型，尚未接入，不做假演示。";
}
