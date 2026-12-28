'use client';

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BrainCircuit, ChevronDown, FolderOpen, History, Loader2, LogOut, Monitor, Paperclip, Plus,
  Send, Settings2, ShieldCheck, Smartphone, Sparkles, Trash2, Bot, KeyRound, X,
} from "lucide-react";
import {
  ApiError, api,
  type Conversation, type Message, type Session, type User,
} from "@/lib/api";

type AuthMode = "login" | "register";
type SettingsTab = "devices" | "password";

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
        await loadConversations();
      } catch (err) {
        if (!(err instanceof ApiError && (err.status === 401 || err.status === 0))) {
          setError(err instanceof Error ? err.message : "初始化失败");
        }
      } finally {
        setBooting(false);
      }
    })();
  }, [loadConversations]);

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
      await loadConversations();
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
    try {
      let id = currentId;
      if (id === null) {
        const conv = await api.createConversation();
        setConversations((prev) => [conv, ...prev]);
        id = conv.id;
        setCurrentId(conv.id);
        setMessages([]);
      }
      const out = await api.sendMessage(id, value);
      setPrompt("");
      setMessages((prev) => [...prev, out.message]);
      setNotice(out.notice);
      await loadConversations();
    } catch (err) {
      reportError(err, "消息发送失败");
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
        <div className="sideItem"><FolderOpen size={16} /><span>文件与知识库</span></div>
        <div className="sideItem"><History size={16} /><span>长期记忆</span></div>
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
              {sending && <div className="loadingRow"><Loader2 className="spin" size={16} /> 正在写入云端…</div>}
              {notice && <div className="noticeRow">{notice}</div>}
            </div>
          )}

          <div className="composerWrap">
            <div className="modelRow">
              <button className="modelSelect" type="button" disabled>
                <Sparkles size={15} />自动选择模型<ChevronDown size={14} />
              </button>
              <span className="safeLabel">本阶段未接入模型 · 消息仅云端保存</span>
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
              盐AI 开发预览版 · 对话已真实保存到 PostgreSQL · AI 回复功能待模型接入后开放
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
          </div>
        </div>
      )}
    </main>
  );
}
