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
    email: str
    display_name: str | None = None
    created_at: datetime


class AuthResult(BaseModel):
    user: UserOut
    csrf_token: str
    expires_in: int
    session_id: int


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
