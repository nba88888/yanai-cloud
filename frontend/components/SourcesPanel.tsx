'use client';

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Loader2, Plus, RefreshCw, ShieldQuestion, Trash2, X } from "lucide-react";
import { api, type SourceCreateIn, type SourceItem } from "@/lib/api";

type Props = {
  open: boolean;
  onClose: () => void;
  onAuthError: (err: unknown) => boolean;
  onToast: (text: string) => void;
  /** true = 作为工作台页面内嵌渲染，而不是全屏弹层 */
  inline?: boolean;
};

const KIND_OPTIONS = [
  { id: "official", label: "官方发布" },
  { id: "paper", label: "论文/研究" },
  { id: "news", label: "新闻报道" },
  { id: "database", label: "数据库/实时数据" },
  { id: "doc", label: "本地文档" },
];

const EMPTY_DRAFT: SourceCreateIn = {
  kind: "news",
  title: "",
  publisher: "",
  url: "",
  trust_level: 3,
  valid_days: null,
};

export default function SourcesPanel({ open, onClose, onAuthError, onToast, inline = false }: Props) {
  const [items, setItems] = useState<SourceItem[]>([]);
  const [note, setNote] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<SourceCreateIn>(EMPTY_DRAFT);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      const out = await api.listSources();
      setItems(out.items);
      setNote(out.disclosure.source_status_note);
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载来源失败");
    } finally {
      setBusy(false);
    }
  }, [onAuthError]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  async function submit() {
    if (!draft.title?.trim() && !draft.url?.trim()) {
      setErr("标题和链接至少填一项");
      return;
    }
    try {
      await api.createSource({
        ...draft,
        title: draft.title?.trim() || null,
        publisher: draft.publisher?.trim() || null,
        url: draft.url?.trim() || null,
      });
      setCreating(false);
      setDraft(EMPTY_DRAFT);
      onToast("来源已登记（状态：用户登记，未核验）");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "登记失败");
    }
  }

  async function remove(id: number) {
    try {
      await api.deleteSource(id);
      onToast("已标记为停用（软删除，记录仍保留）");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "删除失败");
    }
  }

  if (!open) return null;

  return (
    <div className={inline ? "page" : "page"} role="region" aria-label="来源登记">
      <header style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <ShieldQuestion size={18} />
        <b>来源登记</b>
        <span style={{ opacity: 0.7, fontSize: 12 }}>
          系统只做登记，不做任何真实性核验；所有来源均为「用户登记，未核验」
        </span>
        <button onClick={() => void load()} disabled={busy} style={{ marginLeft: "auto" }}>
          {busy ? <Loader2 size={14} /> : <RefreshCw size={14} />} 刷新
        </button>
        <button onClick={() => setCreating((v) => !v)}>
          <Plus size={14} /> 登记来源
        </button>
        {!inline && (
          <button onClick={onClose}><X size={14} /> 关闭</button>
        )}
      </header>

      {note && (
        <p style={{ fontSize: 12, opacity: 0.75, margin: "0 0 10px" }}>
          <AlertTriangle size={12} /> {note}
        </p>
      )}
      {err && <p style={{ color: "#e5484d", fontSize: 13 }}>{err}</p>}

      {creating && (
        <div style={{ border: "1px solid rgba(127,127,127,.35)", borderRadius: 10, padding: 12, marginBottom: 12 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
              {KIND_OPTIONS.map((k) => (
                <option key={k.id} value={k.id}>{k.label}</option>
              ))}
            </select>
            <input placeholder="标题" value={draft.title ?? ""}
                   onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            <input placeholder="发布方" value={draft.publisher ?? ""}
                   onChange={(e) => setDraft({ ...draft, publisher: e.target.value })} />
            <input placeholder="https:// 链接（可留空）" value={draft.url ?? ""}
                   onChange={(e) => setDraft({ ...draft, url: e.target.value })} style={{ minWidth: 260 }} />
            <label style={{ fontSize: 12 }}>
              自评优先级（1-5，仅排序用）
              <input type="number" min={1} max={5} value={draft.trust_level ?? 3}
                     onChange={(e) => setDraft({ ...draft, trust_level: Number(e.target.value) })}
                     style={{ width: 64 }} />
            </label>
          </div>
          <div style={{ marginTop: 10, display: "flex", gap: 8 }}>
            <button onClick={() => void submit()}>提交登记</button>
            <button onClick={() => setCreating(false)}>取消</button>
          </div>
        </div>
      )}

      {items.length === 0 ? (
        <p style={{ fontSize: 13, opacity: 0.75 }}>
          还没有登记任何来源。上传的文件默认是「未登记来源」，不会被当成官方资料。
        </p>
      ) : (
        <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {items.map((item) => {
            // 软删除（status=blocked）的行仍然保留，但必须显式标灰并标注「已停用」，不能看起来像正常来源
            const blocked = item.status !== "active";
            return (
            <li key={item.id}
                style={{ border: "1px solid rgba(127,127,127,.25)", borderRadius: 10, padding: 10, marginBottom: 8,
                         opacity: blocked ? 0.55 : 1, background: blocked ? "rgba(127,127,127,.08)" : "transparent" }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <b style={{ textDecoration: blocked ? "line-through" : "none" }}>{item.title || item.url || "未命名来源"}</b>
                {blocked && (
                  <span style={{ fontSize: 12, padding: "1px 6px", borderRadius: 6, color: "#e5484d",
                                 border: "1px solid rgba(229,72,77,.5)" }}>
                    已停用（不参与检索）
                  </span>
                )}
                <span style={{ fontSize: 12, padding: "1px 6px", borderRadius: 6, background: "rgba(127,127,127,.2)" }}>
                  {item.source_status_label}
                </span>
                {item.stale && (
                  <span style={{ fontSize: 12, color: "#e5484d" }}>已过期（{item.expires_at?.slice(0, 10)}）</span>
                )}
                {item.date_unknown && <span style={{ fontSize: 12, opacity: 0.8 }}>发布日期未知</span>}
                {!item.owned && <span style={{ fontSize: 12, opacity: 0.8 }}>公共来源（只读）</span>}
              </div>
              <div style={{ fontSize: 12, opacity: 0.75, marginTop: 4 }}>
                {item.publisher || "发布方未填"} · {item.url || "无链接"} · {item.trust_level_meaning}
              </div>
              {item.owned && !blocked && (
                <button onClick={() => void remove(item.id)} style={{ marginTop: 6, fontSize: 12 }}>
                  <Trash2 size={12} /> 停用
                </button>
              )}
            </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
