'use client';

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle, BookOpen, Check, Database, Download, FileText, Loader2, Search, Sparkles, Trash2, Upload, X,
} from "lucide-react";
import {
  analyzeKnowledgeFile, api,
  type KnowledgeFile, type KnowledgeHit, type ModelCatalog, type PaymentRequired,
} from "@/lib/api";

type Props = {
  open: boolean;
  onClose: () => void;
  onAuthError: (err: unknown) => boolean;
  onToast: (text: string) => void;
  catalog: ModelCatalog | null;
  /** true = 作为工作台页面内嵌渲染，而不是全屏弹层 */
  inline?: boolean;
};

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

const STATUS_LABEL: Record<string, string> = { ready: "可检索", pending: "解析中", failed: "解析失败" };

export default function KnowledgeBase({ open, onClose, onAuthError, onToast, catalog, inline = false }: Props) {
  const [files, setFiles] = useState<KnowledgeFile[]>([]);
  const [allowed, setAllowed] = useState<string[]>([]);
  const [maxBytes, setMaxBytes] = useState(0);
  const [detail, setDetail] = useState<KnowledgeFile | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [keyword, setKeyword] = useState("");
  const [hits, setHits] = useState<KnowledgeHit[] | null>(null);

  const [modelSlug, setModelSlug] = useState("auto");
  const [focus, setFocus] = useState("");
  const [saveToMemory, setSaveToMemory] = useState(false);
  const [analysis, setAnalysis] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeNote, setAnalyzeNote] = useState<string | null>(null);
  const [paidAsk, setPaidAsk] = useState<PaymentRequired | null>(null);
  const paidResolver = useRef<((ok: boolean) => void) | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      const out = await api.listKnowledgeFiles();
      setFiles(out.files);
      setAllowed(out.allowed_ext);
      setMaxBytes(out.max_file_bytes);
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载文件列表失败");
    } finally {
      setBusy(false);
    }
  }, [onAuthError]);

  useEffect(() => {
    if (open) {
      load();
      const defaultModel = catalog?.models.find((m) => m.configured)?.slug ?? "auto";
      setModelSlug(defaultModel);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function doUpload(list: FileList | null) {
    if (!list || list.length === 0) return;
    setErr(null);
    for (const file of Array.from(list)) {
      setUploading(file.name);
      try {
        const out = await api.uploadKnowledgeFile(file);
        onToast(out.duplicated ? `「${file.name}」之前已上传过，已复用原记录` : `「${file.name}」已上传并解析完成`);
        if (out.status === "failed") setErr(`「${file.name}」${out.error ?? "解析失败"}`);
      } catch (e) {
        if (!onAuthError(e)) setErr(e instanceof Error ? e.message : `「${file.name}」上传失败`);
      } finally {
        setUploading(null);
      }
    }
    if (fileInput.current) fileInput.current.value = "";
    await load();
  }

  async function openDetail(id: number) {
    setErr(null);
    setAnalysis(null);
    setAnalyzeNote(null);
    try {
      const out = await api.getKnowledgeFile(id);
      setDetail(out);
      if (out.analysis) setAnalysis(out.analysis);
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载文件详情失败");
    }
  }

  async function remove(id: number) {
    try {
      await api.deleteKnowledgeFile(id);
      if (detail?.id === id) setDetail(null);
      onToast("文件已删除（记录与磁盘文件都删掉了）");
      await load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "删除失败");
    }
  }

  async function doSearch() {
    if (!keyword.trim()) {
      setHits(null);
      return;
    }
    try {
      const out = await api.searchKnowledge(keyword.trim());
      setHits(out.hits);
      if (out.count === 0) onToast("知识库里没有搜到相关内容");
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "搜索失败");
    }
  }

  async function runAnalyze(id: number) {
    setErr(null);
    setAnalyzing(true);
    setAnalysis("");
    setAnalyzeNote(null);
    let acc = "";
    let confirmPaid = false;
    let maxCost: number | undefined;
    for (let attempt = 0; attempt < 2; attempt++) {
      acc = "";
      let payment: PaymentRequired | null = null;
      await analyzeKnowledgeFile(id, {
        modelSlug, focus: focus.trim() || undefined, confirmPaid, maxCostUsd: maxCost, saveToMemory,
      }, {
        onMeta: (m) => {
          setAnalyzeNote(
            `${m.label} 分析中` + (m.injection_flags && m.injection_flags.length
              ? ` · 文档里检出 ${m.injection_flags.length} 处可疑指令，已按数据处理` : "")
            + (m.notice ? ` · ${m.notice}` : ""),
          );
          if (m.injection_flags?.length) onToast(`注意：文档里检出可疑指令（${m.injection_flags.join("、")}），已隔离为数据，不会被执行`);
        },
        onDelta: (text) => {
          acc += text;
          setAnalysis(acc);
        },
        onUsage: (u) => {
          const bits = [`输入 ${u.prompt_tokens ?? "—"} / 输出 ${u.completion_tokens ?? "—"} tokens`, `耗时 ${u.latency_ms} ms`];
          if (u.memory) bits.push(`已写入长期记忆（${u.memory.action}）`);
          setAnalyzeNote(bits.join(" · "));
        },
        onWarning: (m) => setAnalyzeNote(m),
        onError: (m) => setErr(m),
        onPaymentRequired: (info) => { payment = info; },
        onDone: () => undefined,
      });
      if (!payment) break;
      const info = payment as PaymentRequired;
      const ok = await new Promise<boolean>((resolve) => {
        paidResolver.current = resolve;
        setPaidAsk(info);
      });
      setPaidAsk(null);
      if (!ok) {
        setAnalysis(null);
        setAnalyzeNote("已取消付费模型分析，没有发出付费请求。");
        setAnalyzing(false);
        return;
      }
      confirmPaid = true;
      maxCost = info.estimate.usd ?? undefined;
    }
    setAnalyzing(false);
    if (acc) {
      onToast("分析完成，结果已保存到这份文档");
      await load();
    }
  }

  if (!open) return null;

  const configured = catalog?.models.filter((m) => m.configured) ?? [];

  return (
    <div className={inline ? "kbInline" : "kbOverlay"} role="dialog" aria-label="文件知识库">
      <div className="kbPanel">
        <header className="kbHead">
          <div className="kbTitleIcon"><Database size={19} /></div>
          <div className="kbTitles">
            <b>文件知识库</b>
            <small>支持 {allowed.join(" / ") || "PDF / DOCX / XLSX / TXT / MD / CSV"}，单文件上限 {maxBytes ? fmtSize(maxBytes) : "20 MB"}</small>
          </div>
          <button className="memIconBtn" onClick={() => fileInput.current?.click()} aria-label="上传文件"><Upload size={16} /></button>
          {!inline && <button className="memIconBtn" onClick={onClose} aria-label="关闭"><X size={17} /></button>}
          <input ref={fileInput} type="file" multiple hidden
                 accept=".pdf,.docx,.xlsx,.txt,.md,.markdown,.csv"
                 onChange={(e) => doUpload(e.target.files)} />
        </header>

        <div className="kbSearchRow">
          <div className="memSearch kbSearch">
            <Search size={14} />
            <input value={keyword} onChange={(e) => setKeyword(e.target.value)}
                   onKeyDown={(e) => { if (e.key === "Enter") doSearch(); }}
                   placeholder="在文件内容里搜索（回车检索）" />
          </div>
          <button className="memMiniBtn" onClick={doSearch}>检索内容</button>
          {hits && <button className="memMiniBtn" onClick={() => { setHits(null); setKeyword(""); }}>清除结果</button>}
          {uploading && <span className="kbUploading"><Loader2 className="spin" size={13} /> 正在解析 {uploading}</span>}
        </div>

        <div className="kbBody">
          <section className="kbList">
            {err && <div className="errorBar">{err}</div>}
            {hits && (
              <div className="kbHits">
                <b>命中 {hits.length} 条片段</b>
                {hits.map((h, i) => (
                  <button key={`${h.file_id}-${h.chunk_idx}`} className="kbHit" onClick={() => openDetail(h.file_id)}>
                    <span className="kbHitFile">{h.filename} · 片段 {h.chunk_idx + 1} · 相关度 {(h.score * 100).toFixed(0)}%</span>
                    <span className="kbHitText">{h.snippet}</span>
                    <i>{i + 1}</i>
                  </button>
                ))}
              </div>
            )}
            {busy && files.length === 0 && <div className="memEmpty"><Loader2 className="spin" size={16} /> 加载中…</div>}
            {!busy && files.length === 0 && (
              <div className="memEmpty kbEmpty">
                <BookOpen size={18} />
                <span>还没有文件。点右上角上传 PDF / Word / Excel / TXT / Markdown / CSV，<br />上传后会自动抽文本、切片段，供检索与 AI 分析。</span>
              </div>
            )}
            {files.map((f) => (
              <article key={f.id} className={`kbCard ${detail?.id === f.id ? "active" : ""}`} onClick={() => openDetail(f.id)}>
                <div className="kbCardTop">
                  <FileText size={15} />
                  <b>{f.filename}</b>
                  <span className={`kbBadge ${f.status}`}>{STATUS_LABEL[f.status] ?? f.status}</span>
                  {f.injection_flags > 0 && (
                    <span className="kbBadge warn" title={f.injection_note ?? ""}>
                      <AlertTriangle size={11} /> 可疑指令 {f.injection_flags}
                    </span>
                  )}
                  {f.has_analysis && <span className="kbBadge ai"><Sparkles size={11} /> 已分析</span>}
                </div>
                <div className="kbCardMeta">
                  <span>{f.ext.replace(".", "").toUpperCase()}</span>
                  <span>{fmtSize(f.size_bytes)}</span>
                  {f.page_count ? <span>{f.page_count} 页</span> : null}
                  <span>{f.text_chars} 字符</span>
                  <span>{f.chunk_count} 片段</span>
                  <span>{new Date(f.created_at).toLocaleString("zh-CN", { hour12: false })}</span>
                </div>
                {f.error && <p className="kbErrText">{f.error}</p>}
              </article>
            ))}
          </section>

          {detail && (
            <aside className="kbDetailPane">
              <div className="kbDetailHead">
                <b>{detail.filename}</b>
                <a className="memMiniBtn" href={api.knowledgeDownloadUrl(detail.id)} download>
                  <Download size={13} /> 下载
                </a>
                <button className="memMiniBtn danger" onClick={() => remove(detail.id)}><Trash2 size={13} /> 删除</button>
              </div>
              {detail.injection_flags > 0 && (
                <div className="kbWarnBox">
                  <AlertTriangle size={14} />
                  <span>
                    文档里检出 {detail.injection_flags} 处可疑指令（{detail.injection_note}）。
                    它们只会被当作正文数据，任何情况下都不会被执行。
                  </span>
                </div>
              )}
              <div className="kbPreview">
                <b>文本预览</b>
                <pre>{detail.preview || "（没有可预览的文本）"}</pre>
              </div>

              <div className="kbAnalyze">
                <b><Sparkles size={14} /> AI 文档分析</b>
                {configured.length === 0 ? (
                  <p className="kbNoModel">
                    当前没有连接任何 AI 模型（厂商 API Key 均未配置），因此无法生成文档分析。
                    平台不会伪造分析结果——需要你在服务端 <code>.env</code> 里配置至少一个模型 Key。
                  </p>
                ) : (
                  <>
                    <div className="kbAnalyzeRow">
                      <select value={modelSlug} onChange={(e) => setModelSlug(e.target.value)}>
                        <option value="auto">自动选择（免费优先）</option>
                        {configured.map((m) => <option key={m.slug} value={m.slug}>{m.label}</option>)}
                      </select>
                      <label className="kbSaveMem">
                        <input type="checkbox" checked={saveToMemory} onChange={(e) => setSaveToMemory(e.target.checked)} />
                        分析结果写入长期记忆
                      </label>
                    </div>
                    <textarea rows={2} value={focus} onChange={(e) => setFocus(e.target.value)}
                              placeholder="想问什么？例如：总结要点 / 提取预算数据（留空则默认总结）" />
                    <button className="memMiniBtn ok" disabled={analyzing} onClick={() => runAnalyze(detail.id)}>
                      {analyzing ? <Loader2 className="spin" size={13} /> : <Sparkles size={13} />}
                      {analyzing ? "分析中…" : analysis ? "重新分析" : "开始分析"}
                    </button>
                    {analyzeNote && <p className="kbAnalyzeNote">{analyzeNote}</p>}
                    {analysis !== null && (
                      <div className="kbAnalysisOut"><pre>{analysis || "…"}</pre></div>
                    )}
                  </>
                )}
              </div>
            </aside>
          )}
        </div>

        {paidAsk && (
          <div className="paidOverlay">
            <div className="paidCard">
              <h3>付费模型文档分析确认</h3>
              <p>{paidAsk.message}</p>
              <dl className="paidFacts">
                <dt>模型</dt><dd>{paidAsk.label}（{paidAsk.model}）</dd>
                <dt>预估费用</dt><dd>
                  {paidAsk.estimate.usd !== null ? `约 $${paidAsk.estimate.usd.toFixed(6)}（${paidAsk.estimate.note}）` : "无法预估金额"}
                </dd>
              </dl>
              <div className="paidActions">
                <button className="ghostButton" onClick={() => { paidResolver.current?.(false); paidResolver.current = null; }}>取消</button>
                <button className="primaryButton" onClick={() => { paidResolver.current?.(true); paidResolver.current = null; }}>
                  <Check size={14} /> 确认分析
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
