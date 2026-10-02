from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    role: str
    active: bool
    created_at: datetime


class SetupRequest(BaseModel):
    username: str
    display_name: str = Field(min_length=1, max_length=160)
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class AuthView(BaseModel):
    user: UserView
    csrf_token: str
    expires_at: datetime


class CreateUserRequest(SetupRequest):
    role: Literal["user", "admin"] = "user"


class ConversationCreate(BaseModel):
    title: str = Field(default="Nouvelle conversation", min_length=1, max_length=240)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=240)


class ConversationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class SourceView(BaseModel):
    key: str
    title: str
    excerpt: str
    source_url: str | None = None
    score: float


class MessageView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    content: str
    status: str
    created_at: datetime
    response_seconds: int | None = None
    sources: list[SourceView] = Field(default_factory=list)


class ConversationDetail(ConversationView):
    messages: list[MessageView]


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=20)
    applicable_date: date | None = None
    analysis_mode: Literal["flash", "fast", "deep"] = "fast"


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str
    progress: int
    result_json: str | None = None
    error: str | None = None
    created_at: datetime


class AttachmentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str | None
    filename: str
    content_type: str
    size: int
    category: str
    created_at: datetime


class LegalSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    applicable_date: date | None = None
    limit: int = Field(default=10, ge=1, le=15)


class EvidenceView(BaseModel):
    id: str
    title: str
    text: str
    source_url: str | None = None
    source_type: str
    article: str | None = None
    jurisdiction: str | None = None
    decision_number: str | None = None
    decision_date: date | None = None
    score: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class TemplateCreateView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    version: str
    sha256: str
    field_mapping_json: str
    active: bool
    created_at: datetime


class GenerateDocumentRequest(BaseModel):
    template_id: str
    filename: str = Field(min_length=1, max_length=200, pattern=r"^[^\\/:*?\"<>|]+$")
    fields: dict[str, str]
    export_pdf: bool = True


class GeneratedDocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    template_id: str
    filename: str
    pdf_status: str
    created_at: datetime


class SyncRequest(BaseModel):
    sources: list[
        Literal[
            "legifrance",
            "judilibre",
            "justice_administrative",
            "historical_administrative",
        ]
    ] = Field(
        default_factory=lambda: [
            "legifrance",
            "judilibre",
            "justice_administrative",
        ]
    )


class WatchItemView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    summary: str
    theme: str
    relevance_score: float
    relevance_reason: str
    jurisdiction: str | None
    decision_number: str | None
    decision_date: date | None
    source_url: str | None
    detected_at: datetime
