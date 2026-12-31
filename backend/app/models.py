from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text as sa_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 访客没有邮箱；正式账号才有。唯一约束保留（PostgreSQL 多 NULL 不冲突）
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True, index=True)
    # 只存 bcrypt 哈希，任何情况下都不落明文；邮箱验证码登录的账号可以为空（无密码）
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="盐AI用户")
    # 访客标记：升级正式账号时同一行原地更新，聊天/记忆/文件外键不变，因此天然不丢数据
    is_guest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    # 角色：user（普通用户）/ admin（创始人授权管理员）/ founder（唯一超级管理员）
    # 只能由 founder 初始化接口或创始人授予/撤销，普通注册永远拿不到 admin 以上
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="user", server_default=sa_text("'user'"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    devices: Mapped[list["UserDevice"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_user_updated", "user_id", "updated_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新对话")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", passive_deletes=True
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user / assistant / system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model_slug: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 真实性判定落位：verdict 属于"回答"而不是"模型调用"（见设计稿 §4.5）
    # 取值：ok / sourced_unverified / insufficient / unverified / retrieval_failed / retrieval_timeout / no_retrieval_channel
    truth_verdict: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class UserDevice(Base):
    __tablename__ = "user_devices"
    __table_args__ = (
        Index("ix_user_devices_user_last_active", "user_id", "last_active_at"),
        Index("ux_user_devices_user_name", "user_id", "device_name", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(120), nullable=False)
    platform: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="devices")


class DeviceTransferRequest(Base):
    """匿名身份跨设备迁移请求：旧设备扫码授权，新设备凭认领密匙换取会话。"""

    __tablename__ = "device_transfer_requests"
    __table_args__ = (
        Index("ux_device_transfer_code_hash", "code_hash", unique=True),
        Index("ix_device_transfer_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # 一次性口令的 HMAC
    claim_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # 新设备认领密匙的 HMAC
    device_name: Mapped[str] = mapped_column(String(64), nullable=False, default="新设备")
    platform: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending/approved/claimed/expired
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_sessions.id", ondelete="SET NULL"), nullable=True
    )
    # 安全计数：认领错误次数（超过上限直接锁定该口令，防暴力猜测）、批准尝试次数
    claim_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=sa_text("0"))
    approve_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=sa_text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserSession(Base):
    """服务端登录会话：撤销、过期、设备数量限制都以这张表为准。"""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_active", "user_id", "revoked_at", "expires_at"),
        Index("ux_user_sessions_token_hash", "token_hash", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # refresh token 的 SHA-256
    device_name: Mapped[str] = mapped_column(String(120), nullable=False, default="未知设备")
    platform: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class LoginThrottle(Base):
    """登录失败节流：按 (邮箱, IP) 计数，超限锁定一段时间。"""

    __tablename__ = "login_throttle"

    key: Mapped[str] = mapped_column(String(320), primary_key=True)
    failures: Mapped[int] = mapped_column(nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SecurityEvent(Base):
    """安全日志：登录成功/失败、锁定、会话撤销、改密等。"""

    __tablename__ = "security_events"
    __table_args__ = (Index("ix_security_events_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event: Mapped[str] = mapped_column(String(48), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ModelUsage(Base):
    """模型调用记录：每次真实调用一行；未返回用量时如实记 null。"""

    __tablename__ = "model_usage"
    __table_args__ = (Index("ix_model_usage_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    model_slug: Mapped[str] = mapped_column(String(80), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(nullable=True)
    usage_source: Mapped[str] = mapped_column(String(16), nullable=False, default="provider")
    latency_ms: Mapped[int | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fallback_from: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


MEMORY_CATEGORIES = ("core", "preference", "project", "experience", "knowledge", "task")


class Memory(Base):
    """长期记忆：真实入库，可检索、编辑、合并、删除。"""

    __tablename__ = "memories"
    __table_args__ = (
        Index("ix_memories_user_status_category", "user_id", "status", "category"),
        Index("ix_memories_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[int] = mapped_column(nullable=False, default=3)  # 1..5
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")  # auto/manual/merged
    source_conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    source_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    source_excerpt: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(nullable=False, default=0.6)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    # active / pending_consent（敏感待授权）/ archived
    sensitive: Mapped[bool] = mapped_column(nullable=False, default=False)
    sensitive_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    merged_count: Mapped[int] = mapped_column(nullable=False, default=0)
    retrieval_count: Mapped[int] = mapped_column(nullable=False, default=0)
    last_retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class MemorySetting(Base):
    """每个账号的自动记忆开关与敏感信息策略。"""

    __tablename__ = "memory_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    auto_memory_enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    sensitive_auto_save: Mapped[bool] = mapped_column(nullable=False, default=False)
    max_inject_chars: Mapped[int] = mapped_column(nullable=False, default=1200)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class MemoryAudit(Base):
    """记忆操作审计：谁在什么时候改了什么。"""

    __tablename__ = "memory_audit"
    __table_args__ = (Index("ix_memory_audit_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    memory_id: Mapped[int | None] = mapped_column(nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class KnowledgeFile(Base):
    """用户上传的知识库文件。文件本体在磁盘，元数据与抽取文本在库。"""

    __tablename__ = "knowledge_files"
    __table_args__ = (Index("ix_knowledge_files_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)       # 用户原始文件名（已清洗）
    stored_name: Mapped[str] = mapped_column(String(120), nullable=False)    # 磁盘上的随机名
    ext: Mapped[str] = mapped_column(String(12), nullable=False)
    mime: Mapped[str] = mapped_column(String(120), nullable=False, default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending|ready|failed
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    text_chars: Mapped[int] = mapped_column(nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(nullable=False, default=0)
    page_count: Mapped[int | None] = mapped_column(nullable=True)
    injection_flags: Mapped[int] = mapped_column(nullable=False, default=0)
    injection_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    text_content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    analysis: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 来源登记（全 NULL = 用户上传但未登记来源，UI 必须显示"未登记来源"，见设计稿 §4.4）
    source_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source_publisher: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trust_level: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class KnowledgeChunk(Base):
    """文件切片，用于知识库检索（分词后做相似度打分）。"""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        Index("ix_knowledge_chunks_file_idx", "file_id", "idx"),
        Index("ix_knowledge_chunks_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_files.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    idx: Mapped[int] = mapped_column(nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tokens: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DevicePairCode(Base):
    """桌面设备配对码：只存 SHA-256，10 分钟过期，一次性。"""

    __tablename__ = "device_pair_codes"
    __table_args__ = (
        Index("ix_device_pair_codes_user_created", "user_id", "created_at"),
        Index("ux_device_pair_codes_hash", "code_hash", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeviceAgent(Base):
    """已配对的桌面设备。设备令牌只存 SHA-256，仅注册时返回一次明文。"""

    __tablename__ = "device_agents"
    __table_args__ = (
        Index("ix_device_agents_user", "user_id", "revoked_at"),
        Index("ux_device_agents_token", "token_hash", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    platform: Mapped[str | None] = mapped_column(String(32), nullable=True)
    agent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    capabilities: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 数组
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeviceTask(Base):
    """下发到桌面设备的指令。写类指令必须先经用户审批才进入队列。"""

    __tablename__ = "device_tasks"
    __table_args__ = (
        Index("ix_device_tasks_user_created", "user_id", "created_at"),
        Index("ix_device_tasks_device_status", "device_id", "status"),
        Index("ux_device_tasks_uid", "task_uid", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_uid: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("device_agents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")  # JSON
    risk: Mapped[str] = mapped_column(String(16), nullable=False, default="read")  # read / write / destructive
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    # pending_approval / queued / running / succeeded / failed / canceled / rejected
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_code: Mapped[int | None] = mapped_column(nullable=True)
    approval_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserPreference(Base):
    """界面主题与壁纸设置：跨设备保存（服务端为准）。"""

    __tablename__ = "user_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    theme: Mapped[str] = mapped_column(String(32), nullable=False, default="deep-space")
    wallpaper: Mapped[str] = mapped_column(String(32), nullable=False, default="nebula")
    custom_wallpaper: Mapped[str | None] = mapped_column(String(120), nullable=True)
    brightness: Mapped[int] = mapped_column(nullable=False, default=100)
    blur: Mapped[int] = mapped_column(nullable=False, default=0)
    transparency: Mapped[int] = mapped_column(nullable=False, default=30)
    sidebar_collapsed: Mapped[bool] = mapped_column(nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Source(Base):
    """来源登记。登记 ≠ 真实，登记 ≠ 权威（source_status=T1 恒为 registered）。"""

    __tablename__ = "sources"
    __table_args__ = (
        Index(
            "ux_sources_owner_url",
            "owner_key",
            "url_sha256",
            unique=True,
            postgresql_where=sa_text("url_sha256 IS NOT NULL"),
        ),
        Index("ix_sources_owner_kind", "owner_key", "kind"),
        CheckConstraint("trust_level BETWEEN 1 AND 5", name="ck_sources_trust_level"),
        CheckConstraint("visibility IN ('private','public')", name="ck_sources_visibility"),
        CheckConstraint("valid_days IS NULL OR valid_days >= 0", name="ck_sources_valid_days"),
        CheckConstraint(
            "NOT (valid_days IS NOT NULL AND valid_until IS NOT NULL)", name="ck_sources_validity_exclusive"
        ),
        CheckConstraint(
            "source_status IN ('registered','reachable','identity_verified')", name="ck_sources_source_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # "u:<user_id>" 或 "public"：用非空 owner_key 才能让个人/公共来源各自去重（§4.1）
    owner_key: Mapped[str] = mapped_column(String(40), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    visibility: Mapped[str] = mapped_column(String(8), nullable=False, default="private")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    publisher: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    url_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trust_level: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=3)
    source_status: Mapped[str] = mapped_column(String(16), nullable=False, default="registered")
    reachable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    identity_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_days: Mapped[int | None] = mapped_column(nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    date_unknown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Evidence(Base):
    """一次回答的证据快照：quote 只来自真实切片/来源正文。"""

    __tablename__ = "evidence"
    __table_args__ = (
        Index("ux_evidence_message_marker", "message_id", "marker", unique=True),
        Index("ix_evidence_message", "message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    marker: Mapped[str] = mapped_column(String(8), nullable=False)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    file_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True
    )
    chunk_idx: Mapped[int | None] = mapped_column(nullable=True)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AnswerClaim(Base):
    """回答中的断言及其类型/校验结果。literal_match ≠ 事实为真。"""

    __tablename__ = "answer_claims"
    __table_args__ = (
        Index("ux_answer_claims_message_idx", "message_id", "idx", unique=True),
        Index("ix_answer_claims_message", "message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    idx: Mapped[int] = mapped_column(nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence_markers: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    verifier_status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    verifier_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EmailLoginCode(Base):
    """邮箱验证码：只存 HMAC 哈希，明文只发给用户本人。"""

    __tablename__ = "email_login_codes"
    __table_args__ = (
        Index("ix_email_login_codes_email_created", "email", "created_at"),
        Index("ix_email_login_codes_expires", "expires_at"),
        CheckConstraint("purpose IN ('login', 'upgrade')", name="ck_email_login_codes_purpose"),
        CheckConstraint("attempts >= 0", name="ck_email_login_codes_attempts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, server_default="login")
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailMagicLink(Base):
    """邮箱登录链接令牌：链接里放随机串，库里只存哈希。"""

    __tablename__ = "email_magic_links"
    __table_args__ = (
        Index("ux_email_magic_links_token_hash", "token_hash", unique=True),
        Index("ix_email_magic_links_email_created", "email", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
