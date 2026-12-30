'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, BarChart3, Bot, BrainCircuit, ChevronDown, Cpu, FolderOpen, History, KeyRound, Loader2,
  LogOut, Maximize2, MessageSquare, Minimize2, Monitor, Paperclip, Plus, Search, Send, Settings2,
  ShieldCheck, Smartphone, Sparkles, Trash2, Upload, X, Image as ImageIcon, Palette, Check,
} from "lucide-react";
import KnowledgeBase from "@/components/KnowledgeBase";
import MemoryCenter from "@/components/MemoryCenter";
import DeviceCenter from "@/components/DeviceCenter";
import SourcesPanel from "@/components/SourcesPanel";
import {
  pickRestoreConversationId,
  readConversationIdFromSearch, readStoredConversationId, safeLocalStorage,
  shouldForgetConversationOnError, withConversationId, writeStoredConversationId,
} from "@/lib/session-restore";
import {
  ApiError, api, streamChat, type PaymentRequired, type Preferences, type PreferencePatch,
  type ThemeId, type WallpaperId, type Conversation, type Message, type ModelCatalog,
  type Session, type UsageSummary, type User,
  type ConversationTruth, type EvidenceEvent, type TruthEvent,
} from "@/lib/api";

type AuthMode = "login" | "register";
type SettingsTab = "theme" | "devices" | "password" | "models";
type View = "chat" | "models" | "memory" | "kb" | "sources" | "agents" | "windows" | "stats" | "settings";

const NAV: { key: View; label: string; Icon: typeof MessageSquare }[] = [
  { key: "chat", label: "AI 对话", Icon: MessageSquare },
  { key: "models", label: "模型中心", Icon: Cpu },
  { key: "memory", label: "长期记忆", Icon: BrainCircuit },
  { key: "kb", label: "文件与知识库", Icon: FolderOpen },
  { key: "sources", label: "来源登记", Icon: ShieldCheck },
  { key: "agents", label: "智能体中心", Icon: Bot },
  { key: "windows", label: "Windows 电脑助手", Icon: Monitor },
  { key: "stats", label: "使用统计", Icon: BarChart3 },
  { key: "settings", label: "设置中心", Icon: Settings2 },
];

function fmtTime(iso: string): string {
  try {
    return new Date(iso).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return iso;
  }
}

function fmtNum(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("zh-CN");
}

export default function Home() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentId, setCurrentId] = useState<number | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  // 真实性：历史消息的证据与等级（按 message_id），以及本轮实时证据/断言
  const [truth, setTruth] = useState<Record<number, ConversationTruth["items"][number]>>({});
  const [liveEvidence, setLiveEvidence] = useState<EvidenceEvent | null>(null);
  const [liveTruth, setLiveTruth] = useState<TruthEvent | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loadingConv, setLoadingConv] = useState(false);
  // 第十阶段：刷新后自动恢复上次对话期间的占位状态，避免先闪一下欢迎页
  const [restoring, setRestoring] = useState(true);
  const [sending, setSending] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [convQuery, setConvQuery] = useState("");

  // 模型与流式
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [modelSlug, setModelSlug] = useState("auto");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [streamText, setStreamText] = useState<string | null>(null);
  const [streamModel, setStreamModel] = useState<string | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [lastUsage, setLastUsage] = useState<{ p: number | null; c: number | null; ms: number } | null>(null);
  const [paidAsk, setPaidAsk] = useState<PaymentRequired | null>(null);
  const paidResolver = useRef<((ok: boolean) => void) | null>(null);

  // 第七阶段：工作台视图与主题
  const [view, setView] = useState<View>("chat");
  const [prefs, setPrefs] = useState<Preferences | null>(null);
  const [wallBusy, setWallBusy] = useState(false);
  const [prefNote, setPrefNote] = useState<string | null>(null);
  const wallInput = useRef<HTMLInputElement | null>(null);

  // 设置中心
  const [tab, setTab] = useState<SettingsTab>("theme");
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionsBusy, setSessionsBusy] = useState(false);
  const [sessionsMsg, setSessionsMsg] = useState<string | null>(null);
  const [pwdCurrent, setPwdCurrent] = useState("");
  const [pwdNew, setPwdNew] = useState("");
  const [pwdBusy, setPwdBusy] = useState(false);
  const [pwdMsg, setPwdMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const messagesRef = useRef<HTMLDivElement | null>(null);
  // StrictMode 在开发环境会把 effect 跑两遍，用它挡掉第二次，避免重复请求/重复打开对话
  const bootstrappedRef = useRef(false);
  const pickerRef = useRef<HTMLDivElement | null>(null);

  /** 记住/清除"最后打开的对话"：localStorage 兜底 + URL 里的 ?c=<id> 为准 */
  const rememberConversation = useCallback((id: number | null) => {
    // 存储被禁用（隐私模式/企业策略）时写失败是正常的，URL 仍然记住本次选择
    writeStoredConversationId(safeLocalStorage(), id);
    try {
      const next = withConversationId(window.location.search, id);
      window.history.replaceState(
        window.history.state, "",
        `${window.location.pathname}${next}${window.location.hash}`,
      );
    } catch {
      /* 忽略 replaceState 失败 */
    }
  }, []);

  /**
   * 清空本地会话状态。
   * @param forgetConversation 是否同时清掉"记住的对话"——只有用户主动登出/被踢下线时才清；
   *                           登录过期（401）不清，否则重新登录后就丢了刚才的对话。
   */
  const resetSessionState = useCallback((message?: string, forgetConversation = false) => {
    setUser(null);
    setConversations([]);
    setMessages([]);
    setCurrentId(null);
    setNotice(null);
    setSessions([]);
    setView("chat");
    if (forgetConversation) rememberConversation(null);
    // 这些数据都属于"上一个登录账号"：必须一起清掉，否则换账号会在同一浏览器里看到别人的用量与主题
    setPrefs(null);
    setUsage(null);
    setCatalog(null);
    setLastUsage(null);
    setStreamText(null);
    setStreamModel(null);
    setPaidAsk(null);
    setPickerOpen(false);
    setConvQuery("");
    // 退出登录/登录态失效后必须回到"登录"表单，且不保留上一位使用者的邮箱与密码
    setAuthMode("login");
    setEmail("");
    setPassword("");
    document.documentElement.setAttribute("data-theme", "deep-space");
    if (message) setError(message);
  }, [rememberConversation]);

  const handleAuthError = useCallback((err: unknown) => {
    if (err instanceof ApiError && err.status === 401) {
      // 401 只清界面，保留 ?c= 与 localStorage：重新登录后还能回到原来的对话
      resetSessionState("登录状态已失效，请重新登录。");
      return true;
    }
    return false;
  }, [resetSessionState]);

  const reportError = useCallback((err: unknown, fallback: string) => {
    if (handleAuthError(err)) return;
    setError(err instanceof Error ? err.message : fallback);
  }, [handleAuthError]);

  const loadCatalog = useCallback(async () => {
    try {
      setCatalog(await api.listModels());
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        setError(err instanceof Error ? err.message : "加载模型列表失败");
      }
    }
  }, []);

  const loadUsage = useCallback(async () => {
    try {
      setUsage(await api.usageSummary());
    } catch {
      /* 用量是辅助信息，失败不打断主流程 */
    }
  }, []);

  const loadPrefs = useCallback(async () => {
    try {
      setPrefs(await api.getPreferences());
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        setPrefNote(err instanceof Error ? err.message : "加载主题设置失败");
      }
    }
  }, []);

  const loadConversations = useCallback(async () => {
    try {
      const list = await api.listConversations();
      setConversations(list);
      return list;
    } catch (err) {
      reportError(err, "加载对话列表失败");
      return [] as Conversation[];
    }
  }, [reportError]);

  useEffect(() => {
    // StrictMode 下 effect 会执行两次：第二次直接跳过，保证 /me、列表、打开对话各只发一次
    if (bootstrappedRef.current) return;
    bootstrappedRef.current = true;
    (async () => {
      try {
        const me = await api.me();
        setUser(me);
        const [list] = await Promise.all([loadConversations(), loadCatalog(), loadPrefs()]);
        // 第十阶段：刷新后按 URL ?c= > localStorage > 最新一条的顺序恢复上次对话
        const target = pickRestoreConversationId(
          list.map((c) => c.id),
          readConversationIdFromSearch(window.location.search),
          readStoredConversationId(safeLocalStorage()),
        );
        if (target !== null) await openConversation(target);
      } catch (err) {
        if (!(err instanceof ApiError && (err.status === 401 || err.status === 0))) {
          setError(err instanceof Error ? err.message : "初始化失败");
        }
      } finally {
        setRestoring(false);
        setBooting(false);
      }
    })();
  }, [loadCatalog, loadConversations, loadPrefs]);

  // 主题真正生效：写到 <html data-theme>
  useEffect(() => {
    const theme: ThemeId = prefs?.theme ?? "deep-space";
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("yanai_theme", theme);
    } catch {
      /* 浏览器禁用 localStorage 时只影响首屏防闪，不影响主题本身 */
    }
  }, [prefs?.theme]);

  useEffect(() => {
    messagesRef.current?.scrollTo({ top: messagesRef.current.scrollHeight });
  }, [messages, sending]);

  // 模型下拉：点外部或按 Esc 关闭，避免挡住输入框
  useEffect(() => {
    if (!pickerOpen) return;
    const onDown = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) setPickerOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPickerOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [pickerOpen]);

  async function submitAuth(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setAuthBusy(true);
    try {
      const out = authMode === "login"
        ? await api.login(email.trim(), password)
        : await api.register(email.trim(), password);
      setUser(out.user);
      setPassword("");
      const [list] = await Promise.all([loadConversations(), loadCatalog(), loadPrefs()]);
      const target = pickRestoreConversationId(
        list.map((c) => c.id),
        readConversationIdFromSearch(window.location.search),
        readStoredConversationId(safeLocalStorage()),
      );
      if (target !== null) await openConversation(target);
    } catch (err) {
      reportError(err, authMode === "login" ? "登录失败" : "注册失败");
    } finally {
      setAuthBusy(false);
    }
  }

  async function logout() {
    try {
      await api.logout();
    } catch {
      /* 即使请求失败也要清掉本地界面状态 */
    }
    resetSessionState(undefined, true);
  }

  async function loadTruth(conversationId: number) {
    try {
      const data = await api.conversationTruth(conversationId);
      const next: Record<number, ConversationTruth["items"][number]> = {};
      for (const item of data.items) next[item.message_id] = item;
      setTruth(next);
    } catch {
      // 真实性摘要属于增强信息：拉不到时不阻塞聊天，也不清空已有内容
    }
  }

  async function openConversation(id: number) {
    setView("chat");
    setCurrentId(id);
    rememberConversation(id);
    setNotice(null);
    setLoadingConv(true);
    setError(null);
    try {
      const detail = await api.getConversation(id);
      setMessages(detail.messages);
      void loadTruth(id);
    } catch (err) {
      const status = err instanceof ApiError ? err.status : null;
      reportError(err, "加载对话内容失败");
      setMessages([]);
      // 只有 404 说明对话真没了：清掉记住的 id，避免反复请求不存在的对话
      if (shouldForgetConversationOnError(status)) {
        rememberConversation(null);
        setCurrentId(null);
      }
      // 401/网络错误不清记忆：重新登录或恢复网络后还能回到这个对话
    } finally {
      setLoadingConv(false);
    }
  }

  async function createConversation() {
    setError(null);
    setView("chat");
    try {
      const conv = await api.createConversation();
      setConversations((prev) => [conv, ...prev]);
      setCurrentId(conv.id);
      rememberConversation(conv.id);
      setMessages([]);
      setNotice(null);
    } catch (err) {
      reportError(err, "新建对话失败");
    }
  }

  async function deleteConversation(id: number) {
    setError(null);
    try {
      await api.deleteConversation(id);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (currentId === id) {
        setCurrentId(null);
        setMessages([]);
        setNotice(null);
        rememberConversation(null);
      }
    } catch (err) {
      reportError(err, "删除对话失败");
    }
  }

  async function sendMessage() {
    const value = prompt.trim();
    if (!value || sending) return;
    setError(null);
    setSending(true);
    setStreamText(null);
    setNotice(null);
    setLastUsage(null);
    try {
      let id = currentId;
      if (id === null) {
        const conv = await api.createConversation();
        setConversations((prev) => [conv, ...prev]);
        id = conv.id;
        setCurrentId(conv.id);
        setMessages([]);
      }
      setPrompt("");

      // 目录还没拉到时先补拉一次：否则会把"有 Key"误判成"没 Key"，只存云端不回复
      let activeCatalog = catalog;
      if (!activeCatalog) {
        activeCatalog = await api.listModels();
        setCatalog(activeCatalog);
      }

      // 没有任何已配置 Key 的厂商时，如实退回"只存云端"，不假装有回复
      if (activeCatalog.configured_count === 0) {
        const out = await api.sendMessage(id, value);
        setMessages((prev) => [...prev, out.message]);
        setNotice(out.notice);
        await loadConversations();
        return;
      }

      setMessages((prev) => [...prev, {
        id: -Date.now(), conversation_id: id!, role: "user", content: value,
        model_slug: null, created_at: new Date().toISOString(),
      } as Message]);
      let acc = "";
      let failure: string | null = null;
      let confirmPaid = false;
      let maxCostUsd: number | undefined;
      let paymentAsk: PaymentRequired | null = null;

      setLiveEvidence(null);
      setLiveTruth(null);
      for (let attempt = 0; attempt < 2; attempt++) {
        acc = "";
        failure = null;
        setStreamText("");
        await streamChat(id, value, modelSlug, {
          onMeta: (meta) => {
            setStreamModel(meta.label);
            const usedMem = meta.memory_used?.length ?? 0;
            const usedKb = meta.knowledge_used?.length ?? 0;
            const parts = [usedMem > 0 ? `已调用 ${usedMem} 条长期记忆` : "本次未命中长期记忆"];
            if (usedKb > 0) parts.push(`已参考 ${usedKb} 份知识库片段`);
            setNotice(`${parts.join(" · ")}${meta.notice ? " · " + meta.notice : ""}`);
          },
          onDelta: (text) => {
            acc += text;
            setStreamText(acc);
          },
          onUsage: (u) => {
            const saved = u.memory_saved?.length ?? 0;
            const parts: string[] = [];
            if (u.prompt_tokens !== null || u.completion_tokens !== null) {
              parts.push(`本次用量：输入 ${u.prompt_tokens ?? "—"} / 输出 ${u.completion_tokens ?? "—"} tokens，耗时 ${u.latency_ms} ms`);
              setLastUsage({ p: u.prompt_tokens, c: u.completion_tokens, ms: u.latency_ms });
            }
            if (saved > 0) parts.push(`新增 ${saved} 条长期记忆`);
            if (u.memory_count) parts.push(`注入 ${u.memory_count} 条记忆`);
            if (parts.length) setNotice(parts.join(" · "));
          },
          onWarning: (message) => setNotice(message),
          onError: (message) => {
            failure = message;
            setError(message);
          },
          onEvidence: (ev) => setLiveEvidence(ev),
          onTruth: (ev) => setLiveTruth(ev),
          onPaymentRequired: (info) => { paymentAsk = info; },
          onDone: () => undefined,
        }, { confirmPaid, maxCostUsd });

        if (!paymentAsk) break;
        // 付费模型：先展示预估金额，用户明确点确认后才发起请求
        setStreamText(null);
        const info = paymentAsk as PaymentRequired;
        const ok = await new Promise<boolean>((resolve) => {
          paidResolver.current = resolve;
          setPaidAsk(info);
        });
        setPaidAsk(null);
        if (!ok) {
          setNotice(`已取消付费模型 ${info.label} 的调用，没有发出任何付费请求。`);
          setStreamText(null);
          setStreamModel(null);
          return;
        }
        confirmPaid = true;
        maxCostUsd = info.estimate.usd ?? undefined;
        paymentAsk = null;
      }
      if (failure) {
        // 已输出内容后中断：只保留这一段，不再触发第二个模型拼出混合回复
        setNotice((prev) => prev ?? "本次回答在上游中断，已保留已生成的内容。");
      }
      await Promise.all([loadConversations(), loadUsage(), loadTruth(id)]);
    } catch (err) {
      reportError(err, "消息发送失败");
      setStreamText(null);
    } finally {
      setSending(false);
    }
  }

  /* ---------------- 主题 / 壁纸 ---------------- */

  const savePrefs = useCallback(async (patch: PreferencePatch, note?: string) => {
    setPrefNote(null);
    try {
      const next = await api.updatePreferences(patch);
      setPrefs(next);
      if (note) setPrefNote(note);
    } catch (err) {
      if (!handleAuthError(err)) setPrefNote(err instanceof Error ? err.message : "保存主题设置失败");
    }
  }, [handleAuthError]);

  async function uploadWallpaper(file: File) {
    setPrefNote(null);
    setWallBusy(true);
    try {
      const next = await api.uploadWallpaper(file);
      setPrefs(next);
      setPrefNote("自定义壁纸已上传并保存到你的账号（其它设备同步生效）");
    } catch (err) {
      if (!handleAuthError(err)) setPrefNote(err instanceof Error ? err.message : "上传壁纸失败");
    } finally {
      setWallBusy(false);
      if (wallInput.current) wallInput.current.value = "";
    }
  }

  async function removeWallpaper() {
    setPrefNote(null);
    setWallBusy(true);
    try {
      const next = await api.deleteWallpaper();
      setPrefs(next);
      setPrefNote("自定义壁纸已删除，已切回官方壁纸");
    } catch (err) {
      if (!handleAuthError(err)) setPrefNote(err instanceof Error ? err.message : "删除壁纸失败");
    } finally {
      setWallBusy(false);
    }
  }

  /* ---------------- 账号安全 ---------------- */

  const loadSessions = useCallback(async () => {
    setSessionsBusy(true);
    setSessionsMsg(null);
    try {
      setSessions(await api.listSessions());
    } catch (err) {
      if (!handleAuthError(err)) setSessionsMsg(err instanceof Error ? err.message : "加载设备失败");
    } finally {
      setSessionsBusy(false);
    }
  }, [handleAuthError]);

  function openSettings(initial: SettingsTab = "devices") {
    setTab(initial);
    setView("settings");
    setSessionsMsg(null);
    setPwdMsg(null);
    if (initial === "devices") loadSessions();
    if (initial === "models") { loadCatalog(); loadUsage(); }
  }

  async function revokeSession(target: Session) {
    setSessionsMsg(null);
    try {
      const res = await api.revokeSession(target.id);
      if (target.current) {
        resetSessionState("当前设备已退出，请重新登录。", true);
        return;
      }
      setSessionsMsg(res.message);
      await loadSessions();
    } catch (err) {
      if (!handleAuthError(err)) setSessionsMsg(err instanceof Error ? err.message : "退出设备失败");
    }
  }

  async function revokeOthers() {
    setSessionsMsg(null);
    try {
      const res = await api.revokeOthers();
      setSessionsMsg(res.message);
      await loadSessions();
    } catch (err) {
      if (!handleAuthError(err)) setSessionsMsg(err instanceof Error ? err.message : "操作失败");
    }
  }

  async function revokeAll() {
    setSessionsMsg(null);
    try {
      await api.revokeAll();
      resetSessionState("全部设备已退出，请重新登录。", true);
    } catch (err) {
      if (!handleAuthError(err)) setSessionsMsg(err instanceof Error ? err.message : "操作失败");
    }
  }

  async function submitPassword(e: React.FormEvent) {
    e.preventDefault();
    setPwdMsg(null);
    setPwdBusy(true);
    try {
      const res = await api.changePassword(pwdCurrent, pwdNew);
      setPwdCurrent("");
      setPwdNew("");
      setPwdMsg({ ok: true, text: `${res.message}（已撤销 ${res.revoked_others} 个其他会话）` });
      await loadSessions();
    } catch (err) {
      setPwdMsg({ ok: false, text: err instanceof Error ? err.message : "修改密码失败" });
    } finally {
      setPwdBusy(false);
    }
  }

  /* ---------------- 派生数据 ---------------- */

  const filteredConversations = useMemo(() => {
    const q = convQuery.trim().toLowerCase();
    if (!q) return conversations;
    return conversations.filter((c) => (c.title ?? "").toLowerCase().includes(q));
  }, [conversations, convQuery]);

  const totals = useMemo(() => {
    const rows = usage?.by_model ?? [];
    return {
      calls: rows.reduce((a, r) => a + r.calls, 0),
      prompt: rows.reduce((a, r) => a + r.prompt_tokens, 0),
      completion: rows.reduce((a, r) => a + r.completion_tokens, 0),
      models: rows.length,
    };
  }, [usage]);

  const theme = prefs?.theme ?? "deep-space";
  const wallpaper: WallpaperId = prefs?.wallpaper ?? "nebula";
  const brightness = prefs?.brightness ?? 100;
  const blur = prefs?.blur ?? 0;
  const transparency = prefs?.transparency ?? 30;
  const wallClass = wallpaper === "custom" ? "" : `wall-${wallpaper}`;
  const wallStyle: React.CSSProperties = {
    filter: `blur(${(blur / 2).toFixed(1)}px) brightness(${brightness}%)`,
    opacity: Math.max(0.16, 1 - transparency / 100),
    backgroundImage: wallpaper === "custom" && prefs?.has_custom_wallpaper
      ? `url("${api.wallpaperUrl()}?v=${encodeURIComponent(prefs.updated_at)}")`
      : undefined,
  };

  const backdrop = (
    <>
      <div className={`appBackdrop ${wallClass}`} style={wallStyle} aria-hidden />
      <div className="appScrim" aria-hidden />
    </>
  );

  if (booting) {
    return (
      <main className="bootScreen">
        {backdrop}
        <Loader2 className="spin" size={22} />
        <span>正在连接盐AI云端服务…</span>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="authScreen">
        {backdrop}
        <form className="authCard" onSubmit={submitAuth}>
          <div className="brand authBrand">
            <div className="brandIcon">盐</div>
            <div className="brandText"><b>盐AI</b><small>YAN AI WORKSPACE</small></div>
          </div>
          <h1>{authMode === "login" ? "登录盐AI" : "创建盐AI账号"}</h1>
          <p className="authHint">
            {authMode === "login" ? "用你的邮箱登录，对话、记忆与文件都保存在云端。" : "注册后即可在任意设备上继续你的对话与设置。"}
          </p>
          {error && <div className="errorBar">{error}</div>}
          <label className="field">
            <span>邮箱</span>
            <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)}
                   placeholder="you@example.com" autoComplete="email" />
          </label>
          <label className="field">
            <span>密码</span>
            <input type="password" required minLength={8} value={password}
                   onChange={(e) => setPassword(e.target.value)}
                   placeholder="至少 8 位，需含字母和数字"
                   autoComplete={authMode === "login" ? "current-password" : "new-password"} />
          </label>
          <button className="primaryButton" type="submit" disabled={authBusy}>
            {authBusy ? <Loader2 className="spin" size={16} /> : null}
            {authBusy ? "处理中…" : authMode === "login" ? "登录" : "注册并登录"}
          </button>
          <button type="button" className="linkButton"
                  onClick={() => { setAuthMode(authMode === "login" ? "register" : "login"); setError(null); }}>
            {authMode === "login" ? "还没有账号？注册" : "已有账号？登录"}
          </button>
          <p className="authFoot">
            密码经 bcrypt 哈希存储；登录态保存在 HttpOnly Cookie，网页脚本读不到。
          </p>
        </form>
      </main>
    );
  }

  const collapsed = prefs?.sidebar_collapsed ?? false;

  return (
    <main className="shell">
      {backdrop}

      <aside className={`sidebar ${collapsed ? "collapsed" : ""}`}>
        <div className="brand">
          <div className="brandIcon">盐</div>
          <div className="brandText"><b>盐AI</b><small>YAN AI WORKSPACE</small></div>
        </div>
        <button className="newChat" onClick={createConversation}><Plus size={17} /><span>新建对话</span></button>

        <div className="sideLabel">工作空间</div>
        {NAV.map((item) => (
          <button key={item.key}
                  className={`navItem ${view === item.key ? "active" : ""}`}
                  onClick={() => {
                    setView(item.key);
                    if (item.key === "settings" && tab === "devices" && sessions.length === 0) loadSessions();
                  }}
                  aria-label={item.label}
                  title={item.label}>
            <item.Icon size={16} />
            <span className="navText">{item.label}</span>
            {item.key === "kb" && <span className="navBadge">文档</span>}
          </button>
        ))}

        <button className="navItem collapseBtn" onClick={() => savePrefs({ sidebar_collapsed: !collapsed })}
                aria-label={collapsed ? "展开侧栏" : "收起侧栏"} title={collapsed ? "展开侧栏" : "收起侧栏"}>
          {collapsed ? <Maximize2 size={15} /> : <Minimize2 size={15} />}
          <span className="navText">{collapsed ? "展开" : "收起"}</span>
        </button>

        {!collapsed && (
          <>
            <div className="sideLabel">最近对话</div>
            <div className="searchBox">
              <Search size={13} />
              <input value={convQuery} onChange={(e) => setConvQuery(e.target.value)}
                     placeholder="搜索对话标题" />
              {convQuery && (
                <button className="convDelete" onClick={() => setConvQuery("")} aria-label="清空搜索">
                  <X size={12} />
                </button>
              )}
            </div>
            <div className="convList">
              {filteredConversations.length === 0 && (
                <div className="convEmpty">{convQuery ? "没有匹配的对话" : "暂无对话"}</div>
              )}
              {filteredConversations.map((c) => (
                <div key={c.id} className={`convItem ${currentId === c.id && view === "chat" ? "active" : ""}`}
                     onClick={() => openConversation(c.id)}
                     role="button" tabIndex={0}
                     onKeyDown={(e) => { if (e.key === "Enter") openConversation(c.id); }}>
                  <span className="convTitle">{c.title}</span>
                  <button className="convDelete" aria-label="删除对话"
                          onClick={(e) => { e.stopPropagation(); deleteConversation(c.id); }}>
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          </>
        )}

        <div className="sideBottom">
          <button className="settingsButton" onClick={() => openSettings("theme")} aria-label="设置中心">
            <Settings2 size={17} />
          </button>
          <span className="accountMail">{user.email}</span>
          <button className="logoutButton" onClick={logout} aria-label="退出登录"><LogOut size={15} /></button>
        </div>
      </aside>

      <section className="main">
        <header className="topbar">
          <div className="topbarLeft">
            <span className="onlineDot" />
            <span>{NAV.find((n) => n.key === view)?.label ?? "AI 对话"} · 云端工作台 · PostgreSQL 已接入</span>
          </div>
          <div className="topbarRight">
            <span className="pageTag">
              {catalog && catalog.configured_count > 0
                ? `已连接 ${catalog.configured_count} 个模型`
                : "无模型 Key · 如实显示未连接"}
            </span>
            <button className="profile" onClick={() => openSettings("theme")}>{user.display_name}</button>
          </div>
        </header>

        <div className={`content ${view === "chat" ? "chatContent" : ""}`}>
          {error && <div className="errorBar contentError">{error}</div>}

          {view === "chat" && (
            <>
              {restoring ? (
                <div className="loadingRow"><Loader2 className="spin" size={16} /> 正在恢复上次对话…</div>
              ) : currentId === null && conversations.length === 0 ? (
                <div className="welcome">
                  <div className="spark"><Sparkles size={25} /></div>
                  <h1>让全球 AI，成为你的工作伙伴。</h1>
                  <p>一个入口，连接多种模型。对话、长期记忆、文件知识库与主题设置都真实保存在云端 PostgreSQL。</p>
                  <div className="featureGrid">
                    <div><b>多模型协作</b><span>{catalog ? `${catalog.configured_count} / ${catalog.total_count} 个模型已连接 Key` : "读取模型目录中…"}</span></div>
                    <div><b>长期记忆</b><span>自动识别重要信息，按问题检索注入</span></div>
                    <div><b>文件知识库</b><span>PDF / Word / Excel / TXT / MD / CSV 可上传检索</span></div>
                  </div>
                  <div className="quickRow">
                    <button className="quickChip" onClick={() => setView("memory")}>打开长期记忆</button>
                    <button className="quickChip" onClick={() => setView("kb")}>上传文档到知识库</button>
                    <button className="quickChip" onClick={() => setView("settings")}>切换主题与壁纸</button>
                  </div>
                </div>
              ) : currentId === null || loadingConv ? (
                <div className="loadingRow"><Loader2 className="spin" size={16} /> 正在打开对话…</div>
              ) : (
                <div className="messages" ref={messagesRef}>
                  {loadingConv && <div className="loadingRow"><Loader2 className="spin" size={16} /> 加载消息中…</div>}
                  {!loadingConv && messages.length === 0 && (
                    <div className="convHint">这个对话还没有消息，直接在下面输入开始。</div>
                  )}
                  {messages.map((m) => (
                    <div className={`message ${m.role}`} key={m.id}>
                      <b>{m.role === "user" ? "你" : m.role === "assistant" ? "盐AI" : "系统"}</b>
                      <p>{m.content}</p>
                      {m.role === "assistant" && truth[m.id] && (
                        <div className="truthRow" aria-label="这条回答的真实性">
                          <span className={`truthBadge ${truth[m.id].truth_verdict ?? ""}`}>{truth[m.id].verdict_label}</span>
                          {truth[m.id].evidence.map((ev) => (
                            <span className={`truthCite${ev.source_label && ev.source_label.includes("未登记") ? " stale" : ""}`}
                                  key={ev.marker} title={ev.quote}>
                              [{ev.marker}] {ev.title}
                            </span>
                          ))}
                        </div>
                      )}
                      {m.model_slug && <div className="messageMeta"><span>{m.model_slug}</span></div>}
                    </div>
                  ))}
                  {liveEvidence && (sending || liveTruth) && (
                    <div className="truthRow" aria-label="本次引用的证据">
                      <span className={`truthBadge ${liveEvidence.status === "ok" ? "sourced_unverified" : "retrieval_failed"}`}>
                        {liveEvidence.status === "ok"
                          ? `本次引用了 ${liveEvidence.items.length} 条证据`
                          : "本次回答没有证据依据"}
                      </span>
                      {liveEvidence.items.map((ev) => (
                        <span className={`truthCite${ev.stale ? " stale" : ""}`} key={ev.marker} title={ev.quote}>
                          [{ev.marker}] {ev.title}
                        </span>
                      ))}
                      {liveEvidence.note && <span className="truthNote">{liveEvidence.note}</span>}
                    </div>
                  )}
                  {streamText !== null && streamText !== "" && (
                    <div className="message assistant streaming">
                      <b>盐AI{streamModel ? ` · ${streamModel}` : ""}</b>
                      <p>{streamText}<span className="caret" /></p>
                      {liveTruth && (
                        <div className="truthRow">
                          <span className={`truthBadge ${liveTruth.verdict}`}>{liveTruth.verdict_label}</span>
                          <span className="truthNote">逐句核验 {liveTruth.claims.length} 句</span>
                        </div>
                      )}
                    </div>
                  )}
                  {sending && streamText === null && (
                    <div className="loadingRow"><Loader2 className="spin" size={16} /> 正在写入云端…</div>
                  )}
                  {lastUsage && (
                    <div className="usageChipRow" aria-label="本次调用用量">
                      <span className="usageChip">输入 {fmtNum(lastUsage.p)} tokens</span>
                      <span className="usageChip">输出 {fmtNum(lastUsage.c)} tokens</span>
                      <span className="usageChip">{lastUsage.ms} ms</span>
                      {streamModel && <span className="usageChip">{streamModel}</span>}
                    </div>
                  )}
                  {notice && <div className="noticeRow">{notice}</div>}
                </div>
              )}

              <div className="convStrip">
                {filteredConversations.slice(0, 8).map((c) => (
                  <button key={c.id} className={`convStripChip ${currentId === c.id ? "on" : ""}`}
                          onClick={() => openConversation(c.id)}>{c.title}</button>
                ))}
                <button className="convStripChip" onClick={createConversation}><Plus size={12} /> 新对话</button>
              </div>

              <div className="composerWrap">
                <div className="modelRow">
                  <div className="modelPickWrap" ref={pickerRef}>
                    <button className="modelSelect" type="button" onClick={() => setPickerOpen((v) => !v)}>
                      <Sparkles size={15} />
                      {modelSlug === "auto"
                        ? "自动选择模型"
                        : catalog?.models.find((m) => m.slug === modelSlug)?.label ?? modelSlug}
                      <ChevronDown size={14} />
                    </button>
                    {pickerOpen && (
                      <div className="modelPickList">
                        <button className={modelSlug === "auto" ? "modelItem active" : "modelItem"}
                                onClick={() => { setModelSlug("auto"); setPickerOpen(false); }}>
                          <b>自动选择</b>
                          <small>按任务类型挑一个已配置 Key 的模型</small>
                        </button>
                        {(catalog?.models ?? []).map((m) => (
                          <button key={m.slug}
                                  className={`modelItem ${modelSlug === m.slug ? "active" : ""} ${m.configured ? "" : "off"}`}
                                  disabled={!m.configured}
                                  title={m.configured ? m.label : `未配置 ${m.key_env}`}
                                  onClick={() => { setModelSlug(m.slug); setPickerOpen(false); }}>
                            <b>{m.label}{m.configured ? "" : " · 未连接"}</b>
                            <small>{m.provider_label}{m.free_tier ? " · 有免费额度" : ""}</small>
                          </button>
                        ))}
                        {catalog && catalog.configured_count === 0 && (
                          <div className="modelHint">
                            当前没有任何厂商配置 API Key，发送只会保存到云端，不会产生 AI 回复。
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                  <span className="safeLabel">
                    {catalog && catalog.configured_count > 0
                      ? `已连接 ${catalog.configured_count} 个模型 · 回复为真实流式输出`
                      : "未配置模型 Key · 消息仅云端保存"}
                  </span>
                </div>
                <div className="composer">
                  <textarea
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    onKeyDown={(e) => {
                      // 中文/日文输入法选词时的回车是"确认候选词"，不能当成发送
                      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        sendMessage();
                      }
                    }}
                    placeholder="向盐AI提问，或描述你要完成的工作……"
                    disabled={sending}
                  />
                  <div className="composerActions">
                    <button className="iconButton" aria-label="上传文件到知识库" type="button"
                            title="打开文件与知识库，上传文档"
                            onClick={() => setView("kb")}>
                      <Paperclip size={18} />
                    </button>
                    <button className="sendButton" onClick={sendMessage} disabled={sending || !prompt.trim()} aria-label="发送">
                      {sending ? <Loader2 className="spin" size={16} /> : <Send size={17} />}
                    </button>
                  </div>
                </div>
                <div className="disclaimer">
                  盐AI v0.7.0 专业工作台 · 对话、记忆、文件与主题设置均真实存储在 PostgreSQL · 未配置 Key 的模型明确显示未连接
                </div>
              </div>
            </>
          )}

          {view === "models" && (
            <div className="page">
              <div className="pageHead">
                <div className="pageTitle">
                  <h1>模型中心</h1>
                  <p>7 个厂商、8 个模型的统一适配层。Key 只存在于服务端环境变量，前端无法读取；未连接就是未连接。</p>
                </div>
                <button className="secondaryButton" style={{ maxWidth: 140 }} onClick={() => { loadCatalog(); loadUsage(); }}>
                  <Activity size={14} /> 刷新
                </button>
              </div>
              <div className="grid4">
                <div className="card statCard"><span>模型总数</span><b>{catalog?.total_count ?? "—"}</b><small>统一适配层已注册</small></div>
                <div className="card statCard"><span>已连接 Key</span><b>{catalog?.configured_count ?? "—"}</b><small>{catalog?.configured_count ? "可发起真实调用" : "当前全部未连接"}</small></div>
                <div className="card statCard"><span>真实调用次数</span><b>{totals.calls}</b><small>来自 model_usage 表</small></div>
                <div className="card statCard"><span>累计 tokens</span><b>{fmtNum(totals.prompt + totals.completion)}</b><small>输入 {fmtNum(totals.prompt)} / 输出 {fmtNum(totals.completion)}</small></div>
              </div>
              <div className="grid2">
                {(catalog?.models ?? []).map((m) => (
                  <div className="card" key={m.slug}>
                    <div className="cardHead">
                      <Cpu size={15} />
                      <b>{m.label}</b>
                      <span className={m.configured ? "pillOk" : "pillMuted"} style={{ marginLeft: "auto" }}>
                        {m.configured ? "已连接" : "未连接"}
                      </span>
                    </div>
                    <p className="cardHint">
                      {m.provider_label} · <code>{m.slug}</code><br />
                      {m.free_tier ? "有官方免费额度" : "付费模型，调用前必须确认预估费用"}<br />
                      需要环境变量：<code>{m.key_env}</code>
                      {m.note ? <><br />{m.note}</> : null}
                    </p>
                  </div>
                ))}
              </div>
              <p className="cardHint">{catalog?.note ?? "未配置任何厂商 API Key，真实厂商调用未验证。"}</p>
            </div>
          )}

          {view === "memory" && (
            <MemoryCenter
              open
              inline
              onClose={() => setView("chat")}
              onAuthError={handleAuthError}
              onToast={(text) => setNotice(text)}
            />
          )}

          {view === "kb" && (
            <KnowledgeBase
              open
              inline
              onClose={() => setView("chat")}
              onAuthError={handleAuthError}
              onToast={(text) => setNotice(text)}
              catalog={catalog}
            />
          )}

          {view === "sources" && (
            <SourcesPanel
              open
              inline
              onClose={() => setView("chat")}
              onAuthError={handleAuthError}
              onToast={(text) => setNotice(text)}
            />
          )}

          {view === "agents" && (
            <div className="page">
              <div className="pageHead">
                <div className="pageTitle">
                  <h1>智能体中心</h1>
                  <p>把沉淀下来的记忆与知识库接成可复用的角色（写作、客服、分析等）。这一版还没有接入智能体运行时。</p>
                </div>
                <span className="pageTag">未接入 · 如实标注</span>
              </div>
              <div className="placeholderCard">
                <b><Bot size={15} /> 智能体运行时尚未实现</b>
                <span className="statusPill">当前版本不可用</span>
                <p>
                  后端目前没有智能体的编排、工具调用与执行记录表，因此这一页不做假界面：没有创建按钮、没有伪造的运行结果。
                  下面列出的是本版本<strong>已经真实可用</strong>的底层能力，后续智能体会建立在它们之上。
                </p>
                <ul>
                  <li>多模型流式对话 + 付费调用确认（已在「AI 对话」可用）</li>
                  <li>六类长期记忆的自动抽取、检索与注入（已在「长期记忆」可用）</li>
                  <li>文件知识库的上传、检索、文档分析（已在「文件与知识库」可用）</li>
                </ul>
              </div>
              <div className="grid3">
                <button className="card" style={{ textAlign: "left", cursor: "pointer" }} onClick={() => setView("chat")}>
                  <div className="cardHead"><MessageSquare size={15} /><b>去用 AI 对话</b></div>
                  <p className="cardHint">真实流式输出与 token 用量记录。</p>
                </button>
                <button className="card" style={{ textAlign: "left", cursor: "pointer" }} onClick={() => setView("memory")}>
                  <div className="cardHead"><BrainCircuit size={15} /><b>去用长期记忆</b></div>
                  <p className="cardHint">查看自动识别出的记忆与待授权敏感条目。</p>
                </button>
                <button className="card" style={{ textAlign: "left", cursor: "pointer" }} onClick={() => setView("kb")}>
                  <div className="cardHead"><FolderOpen size={15} /><b>去用文件知识库</b></div>
                  <p className="cardHint">上传文档并按内容检索片段。</p>
                </button>
              </div>
            </div>
          )}

          {view === "windows" && (
            <DeviceCenter open onAuthError={handleAuthError} onToast={(text) => setNotice(text)} />
          )}

          {view === "stats" && (
            <div className="page">
              <div className="pageHead">
                <div className="pageTitle">
                  <h1>使用统计</h1>
                  <p>数据来自 model_usage 表，只统计真实发生的模型调用；未配置 Key 时这里不会有任何数字变化。</p>
                </div>
                <button className="secondaryButton" style={{ maxWidth: 140 }} onClick={loadUsage}>
                  <Activity size={14} /> 刷新
                </button>
              </div>
              <div className="grid4">
                <div className="card statCard"><span>调用次数</span><b>{totals.calls}</b><small>全部模型累计</small></div>
                <div className="card statCard"><span>输入 tokens</span><b>{fmtNum(totals.prompt)}</b><small>prompt_tokens 合计</small></div>
                <div className="card statCard"><span>输出 tokens</span><b>{fmtNum(totals.completion)}</b><small>completion_tokens 合计</small></div>
                <div className="card statCard"><span>用过的模型</span><b>{totals.models}</b><small>按模型分组</small></div>
              </div>
              <div className="card">
                <div className="cardHead"><BarChart3 size={15} /><b>按模型汇总</b></div>
                {usage && usage.by_model.length > 0 ? (
                  <ul className="usageList">
                    {usage.by_model.map((u) => (
                      <li key={u.model_slug}>
                        <b>{u.model_slug}</b>
                        <span>
                          {u.calls} 次 · 输入 {fmtNum(u.prompt_tokens)} / 输出 {fmtNum(u.completion_tokens)} tokens
                          {u.avg_latency_ms ? ` · 平均 ${u.avg_latency_ms}ms` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="cardHint">还没有真实调用记录。未配置 Key 时不会产生任何用量。</p>
                )}
                <p className="cardHint" style={{ marginTop: 10 }}>
                  {usage?.cost_note ?? "费用按厂商价目表计算，平台不内置价格表。"}
                </p>
              </div>
              <div className="card">
                <div className="cardHead"><History size={15} /><b>最近调用</b></div>
                {usage && usage.recent.length > 0 ? (
                  <ul className="deviceList">
                    {usage.recent.slice(0, 12).map((r, i) => (
                      <li className="deviceItem" key={`${r.created_at}-${i}`}>
                        <div className="deviceIcon"><Cpu size={15} /></div>
                        <div className="deviceMeta">
                          <b>{r.model_slug}{r.status !== "ok" ? ` · ${r.status}` : ""}</b>
                          <small>
                            {fmtTime(r.created_at)} · 输入 {fmtNum(r.prompt_tokens)} / 输出 {fmtNum(r.completion_tokens)}
                            {r.latency_ms ? ` · ${r.latency_ms}ms` : ""}
                            {r.fallback_from ? ` · 由 ${r.fallback_from} 切换` : ""}
                            {r.error ? ` · ${r.error}` : ""}
                          </small>
                        </div>
                        <span className={r.status === "ok" ? "pillOk" : "pillMuted"}>{r.status === "ok" ? "成功" : "失败"}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="cardHint">暂无调用记录。</p>
                )}
              </div>
            </div>
          )}

          {view === "settings" && (
            <div className="page">
              <div className="pageHead">
                <div className="pageTitle">
                  <h1>设置中心</h1>
                  <p>主题与壁纸设置保存在你的账号里（服务端），换设备登录后自动同步。</p>
                </div>
                <span className="pageTag">{user.email}</span>
              </div>

              <div className="modalTabs" style={{ padding: 0, borderBottom: "none" }}>
                <button className={tab === "theme" ? "tab active" : "tab"} onClick={() => setTab("theme")}>
                  <Palette size={14} /> 外观与壁纸
                </button>
                <button className={tab === "devices" ? "tab active" : "tab"} onClick={() => { setTab("devices"); loadSessions(); }}>
                  <Monitor size={14} /> 登录设备
                </button>
                <button className={tab === "password" ? "tab active" : "tab"} onClick={() => setTab("password")}>
                  <KeyRound size={14} /> 修改密码
                </button>
                <button className={tab === "models" ? "tab active" : "tab"}
                        onClick={() => { setTab("models"); loadCatalog(); loadUsage(); }}>
                  <Cpu size={14} /> 模型与用量
                </button>
              </div>

              {tab === "theme" && (
                <>
                  <div className="card">
                    <div className="cardHead"><Palette size={15} /><b>官方主题</b>
                      <span className="pageTag" style={{ marginLeft: "auto" }}>当前：{prefs?.themes.find((t) => t.id === theme)?.label ?? "深空科技"}</span>
                    </div>
                    <div className="themeGrid">
                      {(prefs?.themes ?? [
                        { id: "deep-space" as ThemeId, label: "深空科技", tone: "dark" as const },
                        { id: "glass" as ThemeId, label: "高级玻璃质感", tone: "dark" as const },
                        { id: "future-blue" as ThemeId, label: "未来蓝", tone: "dark" as const },
                        { id: "silver" as ThemeId, label: "简约银白", tone: "light" as const },
                      ]).map((t) => (
                        <button key={t.id}
                                className={`themeSwatch ${theme === t.id ? "on" : ""}`}
                                onClick={() => savePrefs({ theme: t.id })}
                                aria-label={`切换到${t.label}`}>
                          <i className={`swatch-${t.id}`} />
                          <span>{t.label}</span>
                          <small>{t.tone === "dark" ? "深色" : "浅色"}{theme === t.id ? " · 已启用" : ""}</small>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="card">
                    <div className="cardHead"><ImageIcon size={15} /><b>壁纸</b></div>
                    <div className="wallGrid">
                      {(prefs?.wallpapers ?? [
                        { id: "nebula" as WallpaperId, label: "星云深空" },
                        { id: "aurora" as WallpaperId, label: "极光弧线" },
                        { id: "grid" as WallpaperId, label: "网格地平线" },
                        { id: "none" as WallpaperId, label: "纯色" },
                      ]).map((w) => (
                        <button key={w.id}
                                className={`wallSwatch ${wallpaper === w.id ? "on" : ""}`}
                                onClick={() => savePrefs({ wallpaper: w.id })}
                                aria-label={`使用壁纸 ${w.label}`}>
                          <i className={`wall-${w.id === "custom" ? "none" : w.id}`} />
                          <span>{w.label}</span>
                        </button>
                      ))}
                      <button
                        className={`wallSwatch ${wallpaper === "custom" ? "on" : ""}`}
                        onClick={() => (prefs?.has_custom_wallpaper ? savePrefs({ wallpaper: "custom" }) : wallInput.current?.click())}
                        aria-label="使用自定义壁纸">
                        <i className="wall-customThumb">
                          {wallBusy ? <Loader2 className="spin" size={15} /> : <Upload size={15} />}
                        </i>
                        <span>{prefs?.has_custom_wallpaper ? "自定义壁纸" : "上传自定义"}</span>
                      </button>
                    </div>
                    <input ref={wallInput} type="file" accept=".jpg,.jpeg,.png,.webp" hidden
                           onChange={(e) => { const f = e.target.files?.[0]; if (f) uploadWallpaper(f); }} />
                    <div className="modalActions" style={{ marginTop: 12 }}>
                      <button className="secondaryButton" onClick={() => wallInput.current?.click()} disabled={wallBusy}>
                        <Upload size={14} /> 上传 / 替换壁纸（JPG / PNG / WEBP，≤8MB）
                      </button>
                      {prefs?.has_custom_wallpaper && (
                        <button className="secondaryButton danger" onClick={removeWallpaper} disabled={wallBusy}>
                          <Trash2 size={14} /> 删除自定义壁纸
                        </button>
                      )}
                    </div>
                    <p className="cardHint" style={{ marginTop: 10 }}>
                      自定义壁纸按账号隔离存放，仅本人可下载；上传时会校验扩展名、文件头与体积。
                    </p>
                  </div>

                  <div className="card">
                    <div className="cardHead"><Sparkles size={15} /><b>背景调节</b>
                      <span className="pageTag" style={{ marginLeft: "auto" }}>保证文字可读性：界面层始终带遮罩</span>
                    </div>
                    <div className="sliderRow">
                      <span>亮度</span>
                      <input type="range" min={60} max={130} value={brightness}
                             onChange={(e) => setPrefs((p) => (p ? { ...p, brightness: Number(e.target.value) } : p))}
                             onPointerUp={(e) => savePrefs({ brightness: Number((e.target as HTMLInputElement).value) })}
                             onKeyUp={(e) => savePrefs({ brightness: Number((e.target as HTMLInputElement).value) })}
                             onBlur={(e) => savePrefs({ brightness: Number((e.target as HTMLInputElement).value) })} />
                      <output>{brightness}%</output>
                    </div>
                    <div className="sliderRow">
                      <span>模糊程度</span>
                      <input type="range" min={0} max={30} value={blur}
                             onChange={(e) => setPrefs((p) => (p ? { ...p, blur: Number(e.target.value) } : p))}
                             onPointerUp={(e) => savePrefs({ blur: Number((e.target as HTMLInputElement).value) })}
                             onKeyUp={(e) => savePrefs({ blur: Number((e.target as HTMLInputElement).value) })}
                             onBlur={(e) => savePrefs({ blur: Number((e.target as HTMLInputElement).value) })} />
                      <output>{blur}</output>
                    </div>
                    <div className="sliderRow">
                      <span>透明度</span>
                      <input type="range" min={0} max={90} value={transparency}
                             onChange={(e) => setPrefs((p) => (p ? { ...p, transparency: Number(e.target.value) } : p))}
                             onPointerUp={(e) => savePrefs({ transparency: Number((e.target as HTMLInputElement).value) })}
                             onKeyUp={(e) => savePrefs({ transparency: Number((e.target as HTMLInputElement).value) })}
                             onBlur={(e) => savePrefs({ transparency: Number((e.target as HTMLInputElement).value) })} />
                      <output>{transparency}%</output>
                    </div>
                    <div className="modalActions">
                      <button className="secondaryButton"
                              onClick={() => savePrefs({ theme: "deep-space", wallpaper: "nebula", brightness: 100, blur: 0, transparency: 30 })}
                              disabled={!prefs}>
                        <Check size={14} /> 恢复默认外观
                      </button>
                    </div>
                    {prefNote && <div className="inlineMsg ok" style={{ marginTop: 10 }}>{prefNote}</div>}
                    <p className="cardHint" style={{ marginTop: 10 }}>
                      设置保存在 user_preferences 表：{prefs ? `更新于 ${fmtTime(prefs.updated_at)}` : "读取中…"}
                    </p>
                  </div>
                </>
              )}

              {tab === "devices" && (
                <div className="card">
                  <div className="cardHead"><Monitor size={15} /><b>登录设备</b></div>
                  <p className="cardHint">同时最多 5 台设备在线。退出后该设备需要重新登录，已被撤销的令牌会立刻失效。</p>
                  {sessionsMsg && <div className="inlineMsg" style={{ marginTop: 10 }}>{sessionsMsg}</div>}
                  {sessionsBusy ? (
                    <div className="loadingRow"><Loader2 className="spin" size={16} /> 读取设备列表…</div>
                  ) : (
                    <ul className="deviceList" style={{ marginTop: 10 }}>
                      {sessions.map((s) => (
                        <li key={s.id} className="deviceItem">
                          <div className="deviceIcon">
                            {s.platform && /iOS|Android/i.test(s.platform) ? <Smartphone size={16} /> : <Monitor size={16} />}
                          </div>
                          <div className="deviceMeta">
                            <b>{s.device_name}{s.current ? "（当前设备）" : ""}</b>
                            <small>
                              {s.platform || "未知平台"} · 登录于 {fmtTime(s.created_at)} · 最后活动 {fmtTime(s.last_active_at)}
                            </small>
                          </div>
                          <button className="ghostDanger" onClick={() => revokeSession(s)}>
                            {s.current ? "退出" : "远程退出"}
                          </button>
                        </li>
                      ))}
                      {sessions.length === 0 && <li className="convEmpty">暂无登录设备</li>}
                    </ul>
                  )}
                  <div className="modalActions">
                    <button className="secondaryButton" onClick={revokeOthers}><ShieldCheck size={14} /> 退出其他设备</button>
                    <button className="secondaryButton danger" onClick={revokeAll}><LogOut size={14} /> 全部设备退出</button>
                  </div>
                </div>
              )}

              {tab === "password" && (
                <form className="card" onSubmit={submitPassword}>
                  <div className="cardHead"><KeyRound size={15} /><b>修改密码</b></div>
                  <p className="cardHint">修改成功后会自动退出其他所有设备，只保留当前这台。</p>
                  {pwdMsg && <div className={pwdMsg.ok ? "inlineMsg ok" : "inlineMsg"} style={{ marginTop: 10 }}>{pwdMsg.text}</div>}
                  <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 12 }}>
                    <label className="field">
                      <span>当前密码</span>
                      <input type="password" required value={pwdCurrent} onChange={(e) => setPwdCurrent(e.target.value)}
                             autoComplete="current-password" />
                    </label>
                    <label className="field">
                      <span>新密码</span>
                      <input type="password" required minLength={8} value={pwdNew} onChange={(e) => setPwdNew(e.target.value)}
                             placeholder="至少 8 位，需含字母和数字" autoComplete="new-password" />
                    </label>
                    <button className="primaryButton" type="submit" disabled={pwdBusy} style={{ maxWidth: 320 }}>
                      {pwdBusy ? <Loader2 className="spin" size={16} /> : null}
                      {pwdBusy ? "提交中…" : "修改密码并退出其他设备"}
                    </button>
                  </div>
                </form>
              )}

              {tab === "models" && (
                <div className="card">
                  <div className="cardHead"><Cpu size={15} /><b>模型连接与用量</b></div>
                  <p className="cardHint">
                    已连接 {catalog?.configured_count ?? 0} / {catalog?.total_count ?? 0} 个模型。
                    Key 只存在服务端环境变量，前端拿不到；未连接的模型不会发起任何请求。
                  </p>
                  <ul className="deviceList" style={{ marginTop: 10 }}>
                    {(catalog?.models ?? []).map((m) => (
                      <li key={m.slug} className="deviceItem">
                        <div className="deviceIcon"><Cpu size={16} /></div>
                        <div className="deviceMeta">
                          <b>{m.label}</b>
                          <small>
                            {m.provider_label} · {m.slug}
                            {m.free_tier ? " · 有官方免费额度" : " · 付费模型默认关闭"}
                            {m.note ? ` · ${m.note}` : ""}
                          </small>
                        </div>
                        <span className={m.configured ? "pillOk" : "pillMuted"}>
                          {m.configured ? "已连接" : "未连接"}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <div className="usageBox">
                    <div className="usageHead"><Activity size={14} /> 最近用量</div>
                    {usage && usage.by_model.length > 0 ? (
                      <ul className="usageList">
                        {usage.by_model.map((u) => (
                          <li key={u.model_slug}>
                            <b>{u.model_slug}</b>
                            <span>
                              {u.calls} 次 · 输入 {fmtNum(u.prompt_tokens)} / 输出 {fmtNum(u.completion_tokens)} tokens
                              {u.avg_latency_ms ? ` · 平均 ${u.avg_latency_ms}ms` : ""}
                            </span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="cardHint">还没有真实调用记录。未配置 Key 时不会产生任何用量。</p>
                    )}
                    <p className="cardHint">{usage?.cost_note ?? "费用按厂商价目表计算，平台不内置价格表。"}</p>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      {paidAsk && (
        <div className="paidOverlay" role="dialog" aria-label="付费模型费用确认">
          <div className="paidCard">
            <h3>付费模型调用确认</h3>
            <p>{paidAsk.message}</p>
            <dl className="paidFacts">
              <dt>模型</dt><dd>{paidAsk.label}（{paidAsk.model}）</dd>
              <dt>预估输入</dt><dd>{paidAsk.estimate.input_tokens} tokens</dd>
              <dt>预估输出</dt><dd>{paidAsk.estimate.output_tokens} tokens</dd>
              <dt>预估费用</dt><dd>
                {paidAsk.estimate.available && paidAsk.estimate.usd !== null
                  ? `约 $${paidAsk.estimate.usd.toFixed(6)}（${paidAsk.estimate.note}）`
                  : `无法预估金额：${paidAsk.estimate.note}`}
              </dd>
            </dl>
            <div className="paidActions">
              <button className="ghostButton" style={{ flex: 1 }} onClick={() => { paidResolver.current?.(false); paidResolver.current = null; }}>
                取消，不产生费用
              </button>
              <button className="primaryButton" onClick={() => { paidResolver.current?.(true); paidResolver.current = null; }}>
                确认调用
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
