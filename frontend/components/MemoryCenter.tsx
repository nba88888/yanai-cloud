'use client';

import { useCallback, useEffect, useState } from "react";
import {
  BrainCircuit, Check, ChevronRight, Loader2, Merge, Pencil, Plus, Search, ShieldAlert, Trash2, X,
} from "lucide-react";
import { api, type MemoryItem, type MemorySettingsResult, type MemoryCategory } from "@/lib/api";

type Props = {
  open: boolean;
  onClose: () => void;
  onAuthError: (err: unknown) => boolean;
  onToast: (text: string) => void;
  /** true = 作为工作台页面内嵌渲染，而不是全屏弹层 */
  inline?: boolean;
};

const STATUS_LABEL: Record<string, string> = {
  active: "已启用", pending_consent: "待你授权", archived: "已归档",
};
const SOURCE_LABEL: Record<string, string> = {
  auto: "对话自动识别", manual: "手动添加", merged: "合并而来",
};

export default function MemoryCenter({ open, onClose, onAuthError, onToast, inline = false }: Props) {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [counts, setCounts] = useState<Partial<Record<MemoryCategory, number>>>({});
  const [pendingCount, setPendingCount] = useState(0);
  const [config, setConfig] = useState<MemorySettingsResult | null>(null);
  const [category, setCategory] = useState<"all" | "pending_consent" | MemoryCategory>("all");
  const [keyword, setKeyword] = useState("");
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<(MemoryItem & { source?: { excerpt: string | null } }) | null>(null);
  const [editing, setEditing] = useState<{ title: string; content: string } | null>(null);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState({ category: "core" as MemoryCategory, title: "", content: "" });
  const [selected, setSelected] = useState<number[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async (cat = category, kw = keyword) => {
    setBusy(true);
    setErr(null);
    try {
      const status = cat === "pending_consent" ? "pending_consent" : "active";
      const params: Record<string, string> = { status };
      if (cat !== "all" && cat !== "pending_consent") params.category = cat;
      if (kw.trim()) params.q = kw.trim();
      const out = await api.listMemories(params);
      setItems(out.memories);
      setCounts(out.counts_by_category);
      setPendingCount(out.pending_consent);
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载记忆失败");
    } finally {
      setBusy(false);
    }
  }, [category, keyword, onAuthError]);

  useEffect(() => {
    if (!open) return;
    (async () => {
      try {
        setConfig(await api.memorySettings());
      } catch (e) {
        if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载记忆设置失败");
      }
      await load();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => load(), 260);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keyword, category]);

  async function toggleAuto(next: boolean) {
    try {
      const s = await api.updateMemorySettings({ auto_memory_enabled: next });
      setConfig((prev) => (prev ? { ...prev, settings: s } : prev));
      onToast(next ? "已开启自动记忆：之后的对话会自动识别长期记忆" : "已关闭自动记忆：新对话不再自动保存记忆");
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "切换失败");
    }
  }

  async function openDetail(id: number) {
    try {
      setDetail(await api.getMemory(id));
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载详情失败");
    }
  }

  async function saveEdit() {
    if (!detail || !editing) return;
    try {
      const out = await api.updateMemory(detail.id, { title: editing.title, content: editing.content });
      setDetail({ ...detail, ...out });
      setEditing(null);
      onToast("记忆已更新");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "保存失败");
    }
  }

  async function remove(id: number) {
    try {
      await api.deleteMemory(id);
      if (detail?.id === id) setDetail(null);
      setSelected((prev) => prev.filter((x) => x !== id));
      onToast("记忆已从数据库删除");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "删除失败");
    }
  }

  async function approve(id: number) {
    try {
      await api.approveMemory(id);
      onToast("已授权保存这条敏感记忆，之后会参与检索");
      if (detail?.id === id) setDetail(null);
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "授权失败");
    }
  }

  async function reject(id: number) {
    try {
      await api.rejectMemory(id);
      onToast("已拒绝，这条内容不会被保存");
      if (detail?.id === id) setDetail(null);
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "操作失败");
    }
  }

  async function mergeSelected() {
    if (selected.length < 2) return;
    try {
      await api.mergeMemories(selected, selected[0]);
      setSelected([]);
      onToast(`已合并 ${selected.length} 条记忆`);
      setDetail(null);
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "合并失败");
    }
  }

  async function create() {
    if (!draft.title.trim() || !draft.content.trim()) {
      setErr("标题和内容都要填");
      return;
    }
    try {
      await api.createMemory({ category: draft.category, title: draft.title.trim(), content: draft.content.trim() });
      setCreating(false);
      setDraft({ category: "core", title: "", content: "" });
      onToast("记忆已保存到数据库");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "新建失败");
    }
  }

  if (!open) return null;

  const chips: { key: "all" | "pending_consent" | MemoryCategory; label: string; n: number }[] = [
    { key: "all", label: "全部", n: Object.values(counts).reduce((a, b) => a + (b ?? 0), 0) },
    ...(config?.categories ?? []).map((c) => ({ key: c.key as MemoryCategory, label: c.label, n: counts[c.key] ?? 0 })),
  ];

  return (
    <div className={inline ? "memInline" : "memOverlay"} role="dialog" aria-label="长期记忆中心">
      <div className="memPanel">
        <header className="memHead">
          <div className="memTitleIcon"><BrainCircuit size={19} /></div>
          <div className="memTitles">
            <b>长期记忆中心</b>
            <small>记忆真实保存在 PostgreSQL，可按分类检索、编辑、合并与删除</small>
          </div>
          <label className="memSwitch" title="关闭后新对话不再自动抽取记忆">
            <input type="checkbox" checked={config?.settings.auto_memory_enabled ?? true}
                   onChange={(e) => toggleAuto(e.target.checked)} />
            <span>自动记忆 {config?.settings.auto_memory_enabled ? "已开启" : "已关闭"}</span>
          </label>
          <button className="memIconBtn" onClick={() => { setCreating(true); setErr(null); }} aria-label="手动新增记忆"><Plus size={16} /></button>
          {!inline && <button className="memIconBtn" onClick={onClose} aria-label="关闭"><X size={17} /></button>}
        </header>

        <div className="memBody">
          <aside className="memFilters">
            <div className="memSearch">
              <Search size={14} />
              <input value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="搜索记忆标题或内容" />
            </div>
            <button className={`memChip ${category === "pending_consent" ? "on warn" : "warn"}`}
                    onClick={() => setCategory("pending_consent")}>
              <ShieldAlert size={13} /> 待授权 <i>{pendingCount}</i>
            </button>
            {chips.map((c) => (
              <button key={c.key} className={`memChip ${category === c.key ? "on" : ""}`}
                      onClick={() => setCategory(c.key)}>
                {c.label}<i>{c.n}</i>
              </button>
            ))}
            <div className="memFilterNote">
              敏感信息（手机号、密码、证件等）不会自动保存；未授权的记忆不参与模型检索。
            </div>
          </aside>

          <section className="memList">
            {err && <div className="errorBar">{err}</div>}
            {selected.length >= 2 && (
              <div className="memMergeBar">
                已选 {selected.length} 条，合并到第一条（其余将删除）
                <button className="memMiniBtn" onClick={mergeSelected}><Merge size={13} /> 合并</button>
                <button className="memMiniBtn" onClick={() => setSelected([])}>取消</button>
              </div>
            )}
            {busy && items.length === 0 && <div className="memEmpty"><Loader2 className="spin" size={16} /> 加载中…</div>}
            {!busy && items.length === 0 && (
              <div className="memEmpty">
                这里还没有记忆。{config?.settings.auto_memory_enabled === false
                  ? "自动记忆目前是关闭状态，可在右上角打开。" : "多聊几句，系统会自动识别值得长期记住的信息。"}
              </div>
            )}
            {items.map((m) => (
              <article key={m.id} className={`memCard ${detail?.id === m.id ? "active" : ""}`}>
                <div className="memCardTop">
                  <span className={`memBadge ${m.category}`}>{m.category_label}</span>
                  <b className="memCardTitle">{m.title}</b>
                  <span className="memStars">{"★".repeat(m.importance)}</span>
                  <label className="memPick" title="勾选后可与其它记忆合并">
                    <input type="checkbox" checked={selected.includes(m.id)}
                           onChange={(e) => setSelected((prev) => e.target.checked ? [...prev, m.id] : prev.filter((x) => x !== m.id))} />
                  </label>
                </div>
                <p className="memCardBody">{m.content}</p>
                <div className="memCardMeta">
                  <span>{SOURCE_LABEL[m.source_type] ?? m.source_type}</span>
                  {m.source_conversation_id && <span>对话 #{m.source_conversation_id}</span>}
                  <span>更新于 {new Date(m.updated_at).toLocaleString("zh-CN", { hour12: false })}</span>
                  {m.retrieval_count > 0 && <span>被检索 {m.retrieval_count} 次</span>}
                  {m.status === "pending_consent" && <span className="memWarnText">敏感·待授权</span>}
                </div>
                <div className="memCardActions">
                  {m.status === "pending_consent" ? (
                    <>
                      <button className="memMiniBtn ok" onClick={() => approve(m.id)}><Check size={13} /> 同意保存</button>
                      <button className="memMiniBtn" onClick={() => reject(m.id)}>拒绝</button>
                    </>
                  ) : (
                    <>
                      <button className="memMiniBtn" onClick={() => openDetail(m.id)}><ChevronRight size={13} /> 详情</button>
                      <button className="memMiniBtn" onClick={() => { openDetail(m.id); setEditing({ title: m.title, content: m.content }); }}>
                        <Pencil size={13} /> 编辑
                      </button>
                      <button className="memMiniBtn danger" onClick={() => remove(m.id)}><Trash2 size={13} /> 删除</button>
                    </>
                  )}
                </div>
                {detail?.id === m.id && (
                  <div className="memDetail">
                    {editing ? (
                      <>
                        <label className="field"><span>标题</span>
                          <input value={editing.title} onChange={(e) => setEditing({ ...editing, title: e.target.value })} />
                        </label>
                        <label className="field"><span>内容</span>
                          <textarea rows={4} value={editing.content} onChange={(e) => setEditing({ ...editing, content: e.target.value })} />
                        </label>
                        <div className="memCardActions">
                          <button className="memMiniBtn ok" onClick={saveEdit}><Check size={13} /> 保存</button>
                          <button className="memMiniBtn" onClick={() => setEditing(null)}>取消</button>
                        </div>
                      </>
                    ) : (
                      <>
                        <p className="memDetailText">{detail.content}</p>
                        <dl className="memSource">
                          <dt>来源</dt><dd>{SOURCE_LABEL[detail.source_type] ?? detail.source_type}</dd>
                          <dt>来源对话</dt><dd>{detail.source_conversation_id ? `#${detail.source_conversation_id}（消息 #${detail.source_message_id}）` : "用户手动添加"}</dd>
                          <dt>原文片段</dt><dd>{detail.source?.excerpt ?? detail.source_excerpt ?? "—"}</dd>
                          <dt>创建</dt><dd>{new Date(detail.created_at).toLocaleString("zh-CN", { hour12: false })}</dd>
                          <dt>更新</dt><dd>{new Date(detail.updated_at).toLocaleString("zh-CN", { hour12: false })}</dd>
                          <dt>合并条数</dt><dd>{detail.merged_count}</dd>
                        </dl>
                      </>
                    )}
                  </div>
                )}
              </article>
            ))}
          </section>
        </div>

        {creating && (
          <div className="memCreate">
            <b>手动新增记忆</b>
            <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value as MemoryCategory })}>
              {(config?.categories ?? []).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
            </select>
            <input placeholder="标题，例如：偏好简洁回答" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            <textarea rows={3} placeholder="内容" value={draft.content} onChange={(e) => setDraft({ ...draft, content: e.target.value })} />
            <div className="memCardActions">
              <button className="memMiniBtn ok" onClick={create}><Check size={13} /> 保存</button>
              <button className="memMiniBtn" onClick={() => setCreating(false)}>取消</button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
