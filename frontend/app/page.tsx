'use client';

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BrainCircuit, ChevronDown, FolderOpen, History, Loader2, LogOut, Monitor, Paperclip, Plus,
  Send, Settings2, ShieldCheck, Smartphone, Sparkles, Trash2, Bot, KeyRound, X, Cpu, Activity,
} from "lucide-react";
import KnowledgeBase from "@/components/KnowledgeBase";
import MemoryCenter from "@/components/MemoryCenter";
import {
  ApiError, api, streamChat, type PaymentRequired,
  type Conversation, type Message, type ModelCatalog, type Session, type UsageSummary, type User,
} from "@/lib/api";

type AuthMode = "login" | "register";
type SettingsTab = "devices" | "password" | "models";

function fmtTime(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return iso;
  }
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
  const [notice, setNotice] = useState<string | null>(null);
  const [loadingConv, setLoadingConv] = useState(false);
  const [sending, setSending] = useState(false);
  const [prompt, setPrompt] = useState("");

  // 第四阶段：模型选择与流式输出
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [modelSlug, setModelSlug] = useState("auto");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [streamText, setStreamText] = useState<string | null>(null);
  const [streamModel, setStreamModel] = useState<string | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [kbOpen, setKbOpen] = useState(false);
  const [paidAsk, setPaidAsk] = useState<PaymentRequired | null>(null);
  const paidResolver = useRef<((ok: boolean) => void) | null>(null);

  // 设置中心：设备管理 / 修改密码
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [tab, setTab] = useState<SettingsTab>("devices");
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionsBusy, setSessionsBusy] = useState(false);
  const [sessionsMsg, setSessionsMsg] = useState<string | null>(null);
  const [pwdCurrent, setPwdCurrent] = useState("");
  const [pwdNew, setPwdNew] = useState("");
  const [pwdBusy, setPwdBusy] = useState(false);
  const [pwdMsg, setPwdMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const messagesRef = useRef<HTMLDivElement | null>(null);

  const resetSessionState = useCallback((message?: string) => {
    setUser(null);
    setConversations([]);
    setMessages([]);
    setCurrentId(null);
    setNotice(null);
    setSessions([]);
    setSettingsOpen(false);
    if (message) setError(message);
  }, []);

  const handleAuthError = useCallback((err: unknown) => {
    if (err instanceof ApiError && err.status === 401) {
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

  // 刷新页面后靠 HttpOnly cookie 恢复登录态，不再读 localStorage
  useEffect(() => {
    (async () => {
      try {
        const me = await api.me();
        setUser(me);
        await Promise.all([loadConversations(), loadCatalog()]);
      } catch (err) {
        if (!(err instanceof ApiError && (err.status === 401 || err.status === 0))) {
          setError(err instanceof Error ? err.message : "初始化失败");
        }
      } finally {
        setBooting(false);
      }
    })();
  }, [loadCatalog, loadConversations]);

  useEffect(() => {
    messagesRef.current?.scrollTo({ top: messagesRef.current.scrollHeight });
  }, [messages, sending]);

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
      await Promise.all([loadConversations(), loadCatalog()]);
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
    resetSessionState();
  }

  async function openConversation(id: number) {
    setCurrentId(id);
    setNotice(null);
    setLoadingConv(true);
    setError(null);
    try {
      const detail = await api.getConversation(id);
      setMessages(detail.messages);
    } catch (err) {
      reportError(err, "加载对话内容失败");
      setMessages([]);
    } finally {
      setLoadingConv(false);
    }
  }

  async function createConversation() {
    setError(null);
    try {
      const conv = await api.createConversation();
      setConversations((prev) => [conv, ...prev]);
      setCurrentId(conv.id);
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

      // 没有任何已配置 Key 的厂商时，如实退回"只存云端"，不假装有回复
      if (!catalog || catalog.configured_count === 0) {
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

      for (let attempt = 0; attempt < 2; attempt++) {
        acc = "";
        failure = null;
        setStreamText("");
        await streamChat(id, value, modelSlug, {
          onMeta: (meta) => {
            setStreamModel(meta.label);
            const usedMem = meta.memory_used?.length ?? 0;
            const extra = usedMem > 0 ? `已调用 ${usedMem} 条长期记忆` : "本次未命中长期记忆";
            setNotice(`${extra}${meta.notice ? " · " + meta.notice : ""}`);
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
      await Promise.all([loadConversations(), loadUsage()]);
    } catch (err) {
      reportError(err, "消息发送失败");
      setStreamText(null);
    } finally {
      setSending(false);
    }
  }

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
    setSettingsOpen(true);
    setSessionsMsg(null);
    setPwdMsg(null);
    if (initial === "devices") loadSessions();
  }

  async function revokeSession(target: Session) {
    setSessionsMsg(null);
    try {
      const res = await api.revokeSession(target.id);
      if (target.current) {
        resetSessionState("当前设备已退出，请重新登录。");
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
      resetSessionState("全部设备已退出，请重新登录。");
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

  if (booting) {
    return (
      <main className="bootScreen">
        <Loader2 className="spin" size={22} />
        <span>正在连接盐AI云端服务…</span>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="authScreen">
        <form className="authCard" onSubmit={submitAuth}>
          <div className="brand authBrand">
            <div className="brandIcon"><BrainCircuit size={22} /></div>
            <div><b>盐AI</b><small>YAN AI WORKSPACE</small></div>
          </div>
          <h1>{authMode === "login" ? "登录盐AI" : "创建盐AI账号"}</h1>
          <p className="authHint">
            {authMode === "login" ? "用你的邮箱登录，对话与消息都保存在云端。" : "注册后即可在任意设备上继续你的对话。"}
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

  return (
    <main className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brandIcon"><BrainCircuit size={22} /></div><div><b>盐AI</b><small>YAN AI WORKSPACE</small></div></div>
        <button className="newChat" onClick={createConversation}><Plus size={17} /><span>新建对话</span></button>
        <div className="sideLabel">最近对话</div>
        <div className="convList">
          {conversations.length === 0 && <div className="convEmpty">暂无对话</div>}
          {conversations.map((c) => (
            <div key={c.id} className={`convItem ${currentId === c.id ? "active" : ""}`}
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
        <div className="sideLabel">工作空间</div>
        <div className="sideItem"><Sparkles size={16} /><span>AI 助手</span></div>
        <div className={`sideItem ${kbOpen ? "active" : ""}`} role="button" tabIndex={0}
             onClick={() => setKbOpen(true)}
             onKeyDown={(e) => { if (e.key === "Enter") setKbOpen(true); }}>
          <FolderOpen size={16} /><span>文件与知识库</span>
        </div>
        <div className={`sideItem ${memoryOpen ? "active" : ""}`} role="button" tabIndex={0}
             onClick={() => setMemoryOpen(true)}
             onKeyDown={(e) => { if (e.key === "Enter") setMemoryOpen(true); }}>
          <History size={16} /><span>长期记忆</span>
        </div>
        <div className="sideItem"><Bot size={16} /><span>智能体</span></div>
        <div className="sideBottom">
          <button className="settingsButton" onClick={() => openSettings("devices")} aria-label="账号与设备管理">
            <Settings2 size={17} />
          </button>
          <span className="accountMail">{user.email}</span>
          <button className="logoutButton" onClick={logout} aria-label="退出登录"><LogOut size={15} /></button>
        </div>
      </aside>

      <section className="main">
        <header className="topbar">
          <div><span className="onlineDot" /> 云端工作台 · PostgreSQL 已接入 · 会话 Server 端可撤销</div>
          <button className="profile" onClick={() => openSettings("devices")}>{user.display_name}</button>
        </header>

        <div className="content">
          {error && <div className="errorBar contentError">{error}</div>}

          {currentId === null ? (
            <div className="welcome">
              <div className="spark"><Sparkles size={24} /></div>
              <h1>让全球 AI，成为你的工作伙伴。</h1>
              <p>一个入口，连接多种顶尖模型。你的对话与消息，已经真实保存在云端数据库。</p>
              <div className="featureGrid">
                <div><b>多模型协作</b><span>模型接入将在下一阶段开放</span></div>
                <div><b>云端保存</b><span>对话与消息存于 PostgreSQL</span></div>
                <div><b>会话安全</b><span>设备可远程退出，最多 5 台同时在线</span></div>
              </div>
            </div>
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
                </div>
              ))}
              {streamText !== null && streamText !== "" && (
                <div className="message assistant streaming">
                  <b>盐AI{streamModel ? ` · ${streamModel}` : ""}</b>
                  <p>{streamText}<span className="caret" /></p>
                </div>
              )}
              {sending && streamText === null && (
                <div className="loadingRow"><Loader2 className="spin" size={16} /> 正在写入云端…</div>
              )}
              {notice && <div className="noticeRow">{notice}</div>}
            </div>
          )}

          <div className="composerWrap">
            <div className="modelRow">
              <div className="modelPickWrap">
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
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                  }
                }}
                placeholder="向盐AI提问，或描述你要完成的工作……"
                disabled={sending}
              />
              <div className="composerActions">
                <button className="iconButton" aria-label="上传文件" type="button" disabled><Paperclip size={18} /></button>
                <button className="sendButton" onClick={sendMessage} disabled={sending || !prompt.trim()} aria-label="发送">
                  {sending ? <Loader2 className="spin" size={16} /> : <Send size={17} />}
                </button>
              </div>
            </div>
            <div className="disclaimer">
              盐AI 开发预览版 · 对话已真实保存到 PostgreSQL · 已接入统一模型适配层（未配置 Key 的模型明确显示未连接）
            </div>
          </div>
        </div>
      </section>

      {settingsOpen && (
        <div className="modalMask" onClick={() => setSettingsOpen(false)}>
          <div className="modalCard" onClick={(e) => e.stopPropagation()}>
            <div className="modalHead">
              <b>账号与安全</b>
              <button className="iconButton" onClick={() => setSettingsOpen(false)} aria-label="关闭"><X size={16} /></button>
            </div>
            <div className="modalTabs">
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

            {tab === "devices" && (
              <div className="modalBody">
                <p className="modalHint">
                  同时最多 5 台设备在线。退出后该设备需要重新登录，已被撤销的令牌会立刻失效。
                </p>
                {sessionsMsg && <div className="inlineMsg">{sessionsMsg}</div>}
                {sessionsBusy ? (
                  <div className="loadingRow"><Loader2 className="spin" size={16} /> 读取设备列表…</div>
                ) : (
                  <ul className="deviceList">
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
              <form className="modalBody" onSubmit={submitPassword}>
                <p className="modalHint">修改成功后会自动退出其他所有设备，只保留当前这台。</p>
                {pwdMsg && <div className={pwdMsg.ok ? "inlineMsg ok" : "inlineMsg"}>{pwdMsg.text}</div>}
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
                <button className="primaryButton" type="submit" disabled={pwdBusy}>
                  {pwdBusy ? <Loader2 className="spin" size={16} /> : null}
                  {pwdBusy ? "提交中…" : "修改密码并退出其他设备"}
                </button>
              </form>
            )}

            {tab === "models" && (
              <div className="modalBody">
                <p className="modalHint">
                  已连接 {catalog?.configured_count ?? 0} / {catalog?.total_count ?? 0} 个模型。
                  Key 只存在服务端环境变量，前端拿不到；未连接的模型不会发起任何请求。
                </p>
                <ul className="deviceList">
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
                          <span>{u.calls} 次 · 输入 {u.prompt_tokens} / 输出 {u.completion_tokens} tokens
                            {u.avg_latency_ms ? ` · 平均 ${u.avg_latency_ms}ms` : ""}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="modalHint">还没有真实调用记录。未配置 Key 时不会产生任何用量。</p>
                  )}
                  <p className="modalHint">{usage?.cost_note ?? "费用按厂商价目表计算，平台不内置价格表。"}</p>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      <KnowledgeBase
        open={kbOpen}
        onClose={() => setKbOpen(false)}
        onAuthError={handleAuthError}
        onToast={(text) => setNotice(text)}
        catalog={catalog}
      />

      <MemoryCenter
        open={memoryOpen}
        onClose={() => setMemoryOpen(false)}
        onAuthError={handleAuthError}
        onToast={(text) => setNotice(text)}
      />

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
              <button className="ghostButton" onClick={() => { paidResolver.current?.(false); paidResolver.current = null; }}>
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
