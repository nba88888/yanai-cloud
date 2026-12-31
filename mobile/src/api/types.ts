// 与后端 /api/v1 对齐的类型（只声明客户端实际用到的字段）
export type User = {
  id: number;
  /** 访客没有邮箱，正式账号才有 */
  email: string | null;
  display_name: string | null;
  /** true 表示当前是免注册访客身份 */
  is_guest?: boolean;
  created_at: string;
};

export type AuthResult = {
  user: User;
  csrf_token: string;
  expires_in: number;
  session_id: number;
  access_token: string;
  /** 原生客户端用于保持登录；Web 端为空（走 HttpOnly Cookie） */
  refresh_token?: string | null;
};

export type Conversation = { id: number; title: string; created_at: string; updated_at: string };

export type Message = {
  id: number;
  conversation_id: number;
  role: "user" | "assistant" | "system";
  content: string;
  model_slug: string | null;
  truth_verdict?: string | null;
  created_at: string;
};

export type ConversationDetail = { conversation: Conversation; messages: Message[] };

export type EvidenceItem = {
  marker: string;
  title: string;
  filename: string;
  chunk_idx: number;
  publisher: string | null;
  source_status_label: string;
  stale: boolean;
  score: number;
  quote: string;
};

export type EvidenceEvent = {
  type: "evidence";
  status: "ok" | "empty" | "error" | "timeout" | "no_channel";
  elapsed_ms: number;
  error_kind: string | null;
  degraded: boolean;
  note: string;
  injected: boolean;
  items: EvidenceItem[];
};

export type TruthClaim = {
  text: string;
  claim_type: string;
  claim_type_label?: string;
  evidence_markers: string[];
  verifier_status: string;
  verifier_note: string | null;
};

export type TruthEvent = {
  type: "truth";
  verdict: string;
  verdict_label: string;
  message_id: number | null;
  claims: TruthClaim[];
};

export type ConversationTruthItem = {
  message_id: number;
  truth_verdict: string | null;
  verdict_label: string;
  evidence: { marker: string; title: string; source_label: string | null; quote: string }[];
  claims: TruthClaim[];
};

export type StreamMeta = {
  type: "meta";
  model: string;
  label: string;
  fallback_from: string | null;
  notice?: string;
  retrieval_status: string;
  retrieval_elapsed_ms: number;
  evidence_injected_chars: number;
  memory_used: { id: number; title: string }[];
  memory_injected_chars: number;
};

export type StreamUsage = {
  type: "usage";
  prompt_tokens: number | null;
  completion_tokens: number | null;
  source: string;
  latency_ms: number;
  memory_count: number;
  memory_saved: { action: string; title: string }[];
};

export type KnowledgeFile = {
  id: number;
  filename: string;
  status: string;
  size_bytes: number;
  chunk_count: number;
  text_chars: number;
};

export type ModelInfo = {
  slug: string;
  label: string;
  provider: string;
  configured: boolean;
  paid: boolean;
  free: boolean;
};

export type ModelCatalog = { models: ModelInfo[]; configured_count: number };

/** 跨设备迁移：新设备发起后拿到的一次性口令与认领密匙 */
export type TransferTicket = {
  transfer_id: number;
  code: string;
  claim_token: string;
  expires_in: number;
  qr_payload: string;
  message: string;
};

/** 旧设备批准前看到的预览（不含任何令牌） */
export type TransferPreview = {
  transfer_id: number;
  device_name: string;
  platform: string;
  remaining_seconds: number;
};
