'use client';

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, Check, ChevronDown, ChevronRight, Copy, Cpu, KeyRound, Loader2, Monitor, Play,
  RefreshCw, ShieldCheck, Trash2, X, Zap,
} from "lucide-react";
import {
  api,
  type Device, type DeviceKind, type DeviceList, type DeviceTask, type PairCode,
} from "@/lib/api";

type Props = {
  open: boolean;
  onAuthError: (err: unknown) => boolean;
  onToast: (text: string) => void;
};

const STATUS_TONE: Record<string, string> = {
  pending_approval: "warn",
  queued: "info",
  running: "info",
  succeeded: "ok",
  failed: "bad",
  canceled: "muted",
  rejected: "muted",
};

const FIELD_LABEL: Record<string, string> = {
  path: "文件/目录路径",
  command: "命令",
  content: "写入内容",
  target: "发布目标",
  summary: "发布摘要",
};

function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("zh-CN", { hour12: false });
}

export default function DeviceCenter({ open, onAuthError, onToast }: Props) {
  const [data, setData] = useState<DeviceList | null>(null);
  const [tasks, setTasks] = useState<DeviceTask[]>([]);
  const [statuses, setStatuses] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pair, setPair] = useState<PairCode | null>(null);
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);

  const [deviceId, setDeviceId] = useState<number | null>(null);
  const [kind, setKind] = useState("env");
  const [title, setTitle] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);

  const kinds: DeviceKind[] = data?.kinds ?? [];
  const currentKind = useMemo(() => kinds.find((k) => k.kind === kind) ?? null, [kinds, kind]);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [list, taskList] = await Promise.all([
        api.listDevices(),
        api.listDeviceTasks({ deviceId: deviceId ?? undefined, status: filter || undefined, limit: 40 }),
      ]);
      setData(list);
      setTasks(taskList.tasks);
      setStatuses(taskList.statuses);
      if (deviceId === null && list.devices.length > 0) setDeviceId(list.devices[0].id);
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [deviceId, filter, onAuthError]);

  useEffect(() => {
    if (open) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, filter, deviceId]);

  useEffect(() => {
    if (!currentKind) return;
    setFields((prev) => {
      const next: Record<string, string> = {};
      currentKind.required.forEach((f) => { next[f] = prev[f] ?? ""; });
      return next;
    });
  }, [currentKind]);

  const activeDevices = (data?.devices ?? []).filter((d) => !d.revoked);

  async function makePairCode() {
    try {
      setPair(await api.createPairCode());
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "生成配对码失败");
    }
  }

  async function revoke(d: Device) {
    if (!window.confirm(`撤销设备「${d.name}」？撤销后它的令牌立即失效，未执行的任务会被取消。`)) return;
    try {
      await api.revokeDevice(d.id);
      onToast("设备已撤销");
      void load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "撤销失败");
    }
  }

  async function submit() {
    if (!deviceId) return;
    const missing = currentKind?.required.find((f) => !(fields[f] || "").trim());
    if (missing) { setErr(`请填写「${FIELD_LABEL[missing] ?? missing}」`); return; }
    setSubmitting(true);
    setErr(null);
    try {
      const payload: Record<string, unknown> = {};
      currentKind?.required.forEach((f) => { payload[f] = (fields[f] || "").trim(); });
      const task = await api.submitDeviceTask(deviceId, { kind, title: title.trim() || undefined, payload });
      onToast(task.needs_approval ? "已提交，等待你审批后才会下发" : "已进入设备队列");
      setTitle("");
      setFields({});
      void load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "提交失败");
    } finally {
      setSubmitting(false);
    }
  }

  async function approve(t: DeviceTask) {
    // 破坏性指令（删除文件、发布）必须再单独确认一次，避免"顺手点批准"
    const destructive = t.risk === "destructive";
    if (destructive) {
      const what = t.kind === "delete_file" ? `删除文件「${String(t.payload?.path ?? "")}」` : "执行这条破坏性指令";
      if (!window.confirm(`确认${what}？该操作不可恢复，批准后会立即下发给设备。`)) return;
    }
    try {
      await api.approveDeviceTask(
        t.task_uid,
        destructive ? "网页审批通过（破坏性指令，已单独确认）" : "网页审批通过",
        destructive,
      );
      onToast(destructive ? "已确认并批准，任务进入设备队列" : "已批准，任务进入设备队列");
      void load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "审批失败");
    }
  }

  async function reject(t: DeviceTask) {
    try {
      await api.rejectDeviceTask(t.task_uid, "网页拒绝");
      onToast("已拒绝");
      void load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "操作失败");
    }
  }

  async function cancel(t: DeviceTask) {
    try {
      await api.cancelDeviceTask(t.task_uid);
      onToast("已取消");
      void load();
    } catch (e) {
      if (!onAuthError(e)) setErr(e instanceof Error ? e.message : "取消失败");
    }
  }

  const onlineCount = activeDevices.filter((d) => d.online).length;
  const pendingCount = activeDevices.reduce((n, d) => n + d.pending_approval, 0);

  return (
    <div className="page">
      <div className="pageHead">
        <div className="pageTitle">
          <h1>Windows 电脑助手</h1>
          <p>
            设备用一次性配对码接入（10 分钟、只用一次），平台只存设备令牌的哈希；只读指令直接排队，
            写类指令必须你在这里点批准才会下发，删除文件/发布这类破坏性指令还要再单独确认一次。
            待审批超过 {data?.approval_ttl_minutes ?? 30} 分钟会自动作废；只读任务超时最多自动重排{" "}
            {data?.max_read_attempts ?? 3} 次，写类任务不自动重试。下面的数字全部来自 device_tasks 表。
          </p>
          <p className="cardHint" data-testid="bridge-disclaimer">
            当前状态：云端协议已完成（配对、令牌、队列、审批、回执、审计都可实际运行）；
            Windows Bridge 设备端程序尚未接入（后端返回{" "}
            <code>{data?.executor?.windows_bridge ?? "not_implemented"}</code>，
            可控制电脑={String(data?.executor?.can_control_computer ?? false)}），
            所以这里现在还不能远程控制电脑 —— 只有你本机运行了设备端程序、设备显示在线之后，指令才会真的执行。
          </p>
        </div>
        <button className="secondaryButton" style={{ maxWidth: 140 }} onClick={() => void load()}>
          <RefreshCw size={14} /> 刷新
        </button>
      </div>

      {err && <div className="errorBar" onClick={() => setErr(null)}>{err}</div>}

      <div className="devStats">
        <div className="statCard"><span>已配对设备</span><b>{activeDevices.length}</b></div>
        <div className="statCard"><span>在线</span><b>{onlineCount}</b></div>
        <div className="statCard"><span>待审批</span><b>{pendingCount}</b></div>
        <div className="statCard"><span>最近任务</span><b>{tasks.length}</b></div>
      </div>

      <div className="grid2">
        <div className="card">
          <div className="cardHead"><Monitor size={15} /><b>设备</b></div>
          <p className="cardHint" data-testid="command-policy">
            命令任务只接受云端白名单里的固定动作（{Object.keys(data?.command_policy?.catalog ?? {}).join(" / ") || "加载中"}）：
            参数个数与格式逐项限制，powershell / cmd / wmic / python 这类通用解释器一律不在白名单，
            管道、重定向、变量展开和路径穿越都会被拒；白名单内的命令同样需要你批准，
            危险命令还要设备声明 dangerous_command 能力并在审批时二次确认。
          </p>
          {loading && tasks.length === 0 && <div className="loadingRow"><Loader2 size={14} className="spin" /> 正在读取…</div>}
          {!loading && activeDevices.length === 0 && (
            <p className="cardHint">
              还没有任何设备接入。生成一个配对码，在你那台 Windows 上运行设备端程序换取令牌即可。
              这里不会伪造“已连接”状态。
            </p>
          )}
          <div className="devList">
            {activeDevices.map((d) => (
              <div key={d.id} className="devItem">
                <div className="devItemTop">
                  <b><Cpu size={14} /> {d.name}</b>
                  <span className={`devPill ${d.online ? "ok" : "muted"}`}>
                    <i className={`onlineDot ${d.online ? "on" : ""}`} /> {d.online ? "在线" : "离线"}
                  </span>
                </div>
                <div className="devMeta">
                  <span>{d.platform ?? "未知平台"}</span>
                  <span>v{d.agent_version ?? "—"}</span>
                  <span>最后心跳 {when(d.last_seen_at)}</span>
                </div>
                {d.capabilities.length > 0 && (
                  <div className="devCaps">{d.capabilities.map((c) => <span key={c}>{c}</span>)}</div>
                )}
                <div className="devActions">
                  {d.pending_approval > 0 && <span className="devPill warn">{d.pending_approval} 项待审批</span>}
                  <button className="ghostDanger" onClick={() => void revoke(d)}><Trash2 size={13} /> 撤销</button>
                </div>
              </div>
            ))}
          </div>

          <button className="primaryButton" onClick={() => void makePairCode()}>
            <KeyRound size={14} /> 生成配对码
          </button>
          {pair && (
            <div className="pairBox">
              <div className="pairCode" onClick={() => { void navigator.clipboard?.writeText(pair.code); onToast("已复制配对码"); }}>
                {pair.code} <Copy size={13} />
              </div>
              <p className="cardHint">
                有效期 {pair.ttl_minutes} 分钟，只能用一次；{when(pair.expires_at)} 前有效。
                平台只保存它的哈希，页面上关闭就再也看不到明文。
              </p>
            </div>
          )}
        </div>

        <div className="card">
          <div className="cardHead"><Zap size={15} /><b>下发指令</b></div>
          {activeDevices.length === 0 ? (
            <p className="cardHint">先配对一台设备，才能下发指令。</p>
          ) : (
            <>
              <label className="field">
                <span>目标设备</span>
                <select value={deviceId ?? ""} onChange={(e) => setDeviceId(Number(e.target.value))}>
                  {activeDevices.map((d) => (
                    <option key={d.id} value={d.id}>{d.name}（{d.online ? "在线" : "离线"}）</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>指令类型</span>
                <select value={kind} onChange={(e) => setKind(e.target.value)}>
                  {kinds.map((k) => (
                    <option key={k.kind} value={k.kind}>
                      {k.label}（{k.needs_approval ? "需审批" : "只读"}）
                    </option>
                  ))}
                </select>
              </label>
              {currentKind && (
                <p className="cardHint">
                  {currentKind.desc}
                  {currentKind.needs_confirm ? "（破坏性指令：审批时还要再单独确认一次）" : ""}
                </p>
              )}
              <label className="field">
                <span>标题（可选）</span>
                <input value={title} maxLength={200} placeholder="例如：看看机器状态"
                  onChange={(e) => setTitle(e.target.value)} />
              </label>
              {currentKind?.required.map((f) => (
                <label className="field" key={f}>
                  <span>{FIELD_LABEL[f] ?? f}</span>
                  {f === "content" || f === "summary" ? (
                    <textarea rows={3} value={fields[f] ?? ""}
                      onChange={(e) => setFields({ ...fields, [f]: e.target.value })} />
                  ) : (
                    <input value={fields[f] ?? ""} placeholder={f === "path" ? "C:\\Users\\Administrator\\note.txt" : ""}
                      onChange={(e) => setFields({ ...fields, [f]: e.target.value })} />
                  )}
                </label>
              ))}
              <button className="primaryButton" disabled={submitting} onClick={() => void submit()}>
                {submitting ? <Loader2 size={14} className="spin" /> : <Play size={14} />}
                {currentKind?.needs_approval ? "提交（需审批）" : "提交并排队"}
              </button>
              {currentKind?.needs_approval && (
                <p className="cardHint"><ShieldCheck size={13} /> 写类指令不会直接下发，提交后停在「待审批」，你点批准才进入设备队列。</p>
              )}
            </>
          )}
        </div>
      </div>

      <div className="card">
        <div className="cardHead">
          <b>任务记录</b>
          <select className="statusFilter" value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">全部状态</option>
            {Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        {tasks.length === 0 ? (
          <p className="cardHint">还没有任务记录。</p>
        ) : (
          <div className="taskList">
            {tasks.map((t) => {
              const open = expanded === t.task_uid;
              return (
                <div key={t.task_uid} className="taskRow">
                  <button className="taskHead" onClick={() => setExpanded(open ? null : t.task_uid)}>
                    {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    <span className="taskTitle">{t.title || t.kind_label}</span>
                    <span className={`taskPill ${STATUS_TONE[t.status] ?? "muted"}`}>{t.status_label}</span>
                    <span className={`taskMeta risk-${t.risk}`}>
                      {t.risk_label ?? (t.risk === "destructive" ? "破坏性" : t.risk === "write" ? "写入" : "只读")}
                      {typeof t.attempts === "number" && t.attempts > 0 ? ` · 第 ${t.attempts} 次` : ""}
                      {" · "}{t.task_uid}
                    </span>
                  </button>
                  {open && (
                    <div className="taskBody">
                      <div className="taskKv"><span>创建</span><b>{when(t.created_at)}</b></div>
                      <div className="taskKv"><span>执行</span><b>{when(t.started_at)}</b></div>
                      <div className="taskKv"><span>完成</span><b>{when(t.finished_at)}</b></div>
                      {typeof t.attempts === "number" && <div className="taskKv"><span>执行次数</span><b>{t.attempts}（只读任务超时最多自动重排 3 次，写类不重试）</b></div>}
                      {t.deadline_at && <div className="taskKv"><span>回执截止</span><b>{when(t.deadline_at)}</b></div>}
                      {t.status === "pending_approval" && t.approval_expires_at && (
                        <div className="taskKv"><span>审批有效期</span><b>{when(t.approval_expires_at)} 前不处理会自动作废</b></div>
                      )}
                      <pre className="taskPre">{JSON.stringify(t.payload, null, 2)}</pre>
                      {t.error && <div className="errorBar" style={{ cursor: "default" }}><AlertTriangle size={13} /> {t.error}</div>}
                      {t.result && <pre className="taskPre result">{t.result}</pre>}
                      <div className="taskActions">
                        {t.status === "pending_approval" && (
                          <>
                            <button className="primaryButton small" onClick={() => void approve(t)}>
                              <Check size={13} /> {t.risk === "destructive" ? "确认并批准" : "批准"}
                            </button>
                            <button className="secondaryButton small" onClick={() => void reject(t)}><X size={13} /> 拒绝</button>
                          </>
                        )}
                        {(t.status === "queued" || t.status === "pending_approval") && (
                          <button className="ghostButton small" onClick={() => void cancel(t)}>取消</button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
