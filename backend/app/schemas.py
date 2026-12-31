from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    display_name: str | None = Field(default=None, max_length=60)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str | None = None
    display_name: str | None = None
    is_guest: bool = False
    created_at: datetime


class AuthResult(BaseModel):
    user: UserOut
    csrf_token: str
    expires_in: int
    session_id: int
    # 原生客户端（iOS/Android/桌面）保存到安全存储后走 Authorization: Bearer；Web 仍用 HttpOnly Cookie
    access_token: str
    # 原生客户端无法读 HttpOnly Cookie，刷新令牌随响应体返回；Web 侧该字段为空
    refresh_token: str | None = None


class RefreshIn(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=256)


class EmailCodeIn(BaseModel):
    email: EmailStr
    purpose: str = Field(default="login", pattern="^(login|upgrade)$")


class EmailCodeOut(BaseModel):
    ok: bool = True
    message: str
    dev_code: str | None = None  # 仅开发环境回传，生产环境永远为空


class EmailVerifyIn(BaseModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=10)
    upgrade: bool = False


class MagicLinkIn(BaseModel):
    email: EmailStr


class MagicLinkOut(BaseModel):
    ok: bool = True
    message: str
    dev_url: str | None = None


class MagicLinkVerifyIn(BaseModel):
    token: str = Field(min_length=8, max_length=128)


class SessionOut(BaseModel):
    id: int
    device_name: str
    platform: str | None = None
    ip_address: str | None = None
    created_at: datetime
    last_active_at: datetime
    expires_at: datetime
    current: bool = False


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    created_at: datetime


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut] = []


class ConversationCreate(BaseModel):
    title: str = Field(default="新对话", min_length=1, max_length=120)


class MessageCreate(BaseModel):
    role: str = Field(default="user", pattern="^(user|assistant|system)$")
    content: str = Field(min_length=1, max_length=20000)
    model_slug: str | None = Field(default=None, max_length=64)


class RevokeResult(BaseModel):
    revoked: int
    message: str


class MessageWriteResult(BaseModel):
    message: MessageOut
    conversation_updated_at: datetime
    notice: str
    memories: list[dict] = []


class DbHealth(BaseModel):
    ok: bool
    database: str
    tables: dict[str, int] = {}
    error: str | None = None


class ChatStreamIn(BaseModel):
    conversation_id: int
    content: str = Field(min_length=1, max_length=20000)
    model_slug: str | None = Field(default="auto", max_length=80)
    task: str | None = Field(default=None, max_length=24)
    # 付费模型必须显式确认；max_cost_usd 用于"接受不超过这个金额"的确认
    confirm_paid: bool = False
    max_cost_usd: float | None = Field(default=None, ge=0)




class MemoryCreateIn(BaseModel):
    category: str = Field(pattern="^(core|preference|project|experience|knowledge|task)$")
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)
    importance: int = Field(default=3, ge=1, le=5)


class MemoryUpdateIn(BaseModel):
    category: str | None = Field(default=None, pattern="^(core|preference|project|experience|knowledge|task)$")
    title: str | None = Field(default=None, min_length=1, max_length=120)
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    importance: int | None = Field(default=None, ge=1, le=5)


class MemoryMergeIn(BaseModel):
    ids: list[int] = Field(min_length=2, max_length=10)
    target_id: int
    title: str | None = Field(default=None, max_length=120)
    content: str | None = Field(default=None, max_length=4000)


class MemorySettingsIn(BaseModel):
    auto_memory_enabled: bool | None = None
    sensitive_auto_save: bool | None = None
    max_inject_chars: int | None = Field(default=None, ge=200, le=4000)


class KnowledgeAnalyzeIn(BaseModel):
    model_slug: str = Field(default="auto", max_length=80)
    focus: str | None = Field(default=None, max_length=500)
    confirm_paid: bool = False
    max_cost_usd: float | None = Field(default=None, ge=0)
    save_to_memory: bool = False


class PreferenceIn(BaseModel):
    theme: str | None = Field(default=None, max_length=32)
    wallpaper: str | None = Field(default=None, max_length=32)
    brightness: int | None = Field(default=None, ge=0, le=200)
    blur: int | None = Field(default=None, ge=0, le=100)
    transparency: int | None = Field(default=None, ge=0, le=100)
    sidebar_collapsed: bool | None = None


class DeviceRegisterIn(BaseModel):
    """设备端用配对码换取设备令牌。"""

    code: str = Field(min_length=4, max_length=16)
    name: str = Field(min_length=1, max_length=120)
    platform: str | None = Field(default=None, max_length=32)
    agent_version: str | None = Field(default=None, max_length=32)
    capabilities: list[str] = Field(default_factory=list, max_length=32)


class DeviceTaskIn(BaseModel):
    kind: str = Field(min_length=1, max_length=24)
    title: str = Field(default="", max_length=200)
    payload: dict = Field(default_factory=dict)


class DeviceTaskResultIn(BaseModel):
    """设备端回传执行结果。"""

    status: str = Field(pattern="^(succeeded|failed)$")
    result: str | None = Field(default=None, max_length=100000)
    error: str | None = Field(default=None, max_length=2000)
    exit_code: int | None = Field(default=None, ge=-255, le=255)


class DeviceApproveIn(BaseModel):
    note: str | None = Field(default=None, max_length=255)
    # 破坏性指令（删文件、发布）必须显式 confirm=true，避免"顺手批准"
    confirm: bool = False



class SourceIn(BaseModel):
    """来源登记入参。source_status 只能是 registered：当前版本没有任何核验动作。"""

    kind: str = Field(pattern="^(official|paper|news|database|doc)$")
    title: str | None = Field(default=None, max_length=255)
    publisher: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=2000)
    file_id: int | None = None
    published_at: datetime | None = None
    fetched_at: datetime | None = None
    content_sha256: str | None = Field(default=None, max_length=64)
    trust_level: int = Field(default=3, ge=1, le=5)
    valid_days: int | None = Field(default=None, ge=0)
    valid_until: datetime | None = None
    note: str | None = Field(default=None, max_length=255)
    # 显式声明但服务层只接受 registered：当前版本没有任何来源核验动作
    source_status: str = Field(default="registered", pattern="^(registered|reachable|identity_verified)$")


class SourcePatchIn(BaseModel):
    kind: str | None = Field(default=None, pattern="^(official|paper|news|database|doc)$")
    file_id: int | None = None
    title: str | None = Field(default=None, max_length=255)
    publisher: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=2000)
    published_at: datetime | None = None
    fetched_at: datetime | None = None
    content_sha256: str | None = Field(default=None, max_length=64)
    trust_level: int | None = Field(default=None, ge=1, le=5)
    valid_days: int | None = Field(default=None, ge=0)
    valid_until: datetime | None = None
    note: str | None = Field(default=None, max_length=255)
    source_status: str | None = Field(default=None, pattern="^(registered|reachable|identity_verified)$")
