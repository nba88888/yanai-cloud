export const theme = {
  bg: "#0b0d12",
  panel: "#141821",
  panelSoft: "#1b2130",
  border: "#242b3a",
  text: "#e8ecf3",
  textDim: "#9aa4b8",
  accent: "#4c8dff",
  ok: "#0f9d58",
  warn: "#b8860b",
  bad: "#d64545",
};

/** 真实性等级的展示口径：颜色与文案都来自后端 verdict，前端不自造新等级。 */
export const verdictStyle: Record<string, { color: string; short: string }> = {
  ok: { color: theme.ok, short: "有逐字一致引用" },
  sourced_unverified: { color: theme.warn, short: "有来源未逐字核验" },
  insufficient: { color: theme.bad, short: "证据不足/未引用" },
  unverified: { color: theme.bad, short: "含未通过核验的断言" },
  retrieval_failed: { color: theme.textDim, short: "检索失败（无证据）" },
  retrieval_timeout: { color: theme.textDim, short: "检索超时（无证据）" },
  no_retrieval_channel: { color: theme.textDim, short: "没有可检索资料" },
};

export function verdictColor(verdict: string | null | undefined): string {
  if (!verdict) return theme.textDim;
  return verdictStyle[verdict]?.color ?? theme.textDim;
}
