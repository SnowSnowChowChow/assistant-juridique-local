from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.auth import AuthContext, authenticate, require_csrf
from app.domain.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationUpdate,
    ConversationView,
    JobView,
    MessageCreate,
    MessageView,
    SourceView,
)
from app.services import ServiceContainer, get_services
from app.storage.database import SessionLocal, get_session
from app.storage.models import (
    Attachment,
    AuditEvent,
    Conversation,
    Job,
    Message,
    MessageSource,
    utcnow,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])
jobs_router = APIRouter(prefix="/jobs", tags=["tâches"])


async def owned_conversation(db: AsyncSession, conversation_id: str, owner_id: str) -> Conversation:
    conversation = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.owner_id == owner_id
        )
    )
    if not conversation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation introuvable"
        )
    return conversation


@router.get("", response_model=list[ConversationView])
async def list_conversations(
    q: str | None = Query(default=None, max_length=200),
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> list[ConversationView]:
    stmt = select(Conversation).where(Conversation.owner_id == context.user.id)
    if q:
        message_conversations = select(Message.conversation_id).where(
            Message.content.ilike(f"%{q}%")
        )
        stmt = stmt.where(
            or_(Conversation.title.ilike(f"%{q}%"), Conversation.id.in_(message_conversations))
        )
    rows = (await db.scalars(stmt.order_by(Conversation.updated_at.desc()).limit(200))).all()
    return [ConversationView.model_validate(item) for item in rows]


@router.post("", response_model=ConversationView, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    payload: ConversationCreate,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> ConversationView:
    conversation = Conversation(owner_id=context.user.id, title=payload.title.strip())
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return ConversationView.model_validate(conversation)


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str,
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> ConversationDetail:
    conversation = await owned_conversation(db, conversation_id, context.user.id)
    messages = list(
        (
            await db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.created_at)
            )
        ).all()
    )
    source_rows = []
    if messages:
        source_rows = list(
            (
                await db.scalars(
                    select(MessageSource)
                    .where(MessageSource.message_id.in_([message.id for message in messages]))
                    .order_by(MessageSource.source_key)
                )
            ).all()
        )
    by_message: dict[str, list[SourceView]] = {}
    for source in source_rows:
        by_message.setdefault(source.message_id, []).append(
            SourceView(
                key=source.source_key,
                title=source.title,
                excerpt=source.excerpt,
                source_url=source.source_url,
                score=source.score,
            )
        )
    return ConversationDetail(
        **ConversationView.model_validate(conversation).model_dump(),
        messages=[
            MessageView(
                **MessageView.model_validate(message).model_dump(exclude={"sources"}),
                sources=by_message.get(message.id, []),
            )
            for message in messages
        ],
    )


@router.get("/{conversation_id}/active-job", response_model=JobView | None)
async def get_active_conversation_job(
    conversation_id: str,
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> JobView | None:
    """Permet à l'interface de retrouver une génération après une navigation."""
    await owned_conversation(db, conversation_id, context.user.id)
    job = await db.scalar(
        select(Job)
        .where(
            Job.owner_id == context.user.id,
            Job.kind == "answer",
            Job.status.in_(("queued", "running")),
            Job.payload_json.contains(f'"conversation_id": "{conversation_id}"'),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return JobView.model_validate(job) if job else None


@router.patch("/{conversation_id}", response_model=ConversationView)
async def update_conversation(
    conversation_id: str,
    payload: ConversationUpdate,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> ConversationView:
    conversation = await owned_conversation(db, conversation_id, context.user.id)
    conversation.title = payload.title.strip()
    conversation.updated_at = utcnow()
    await db.commit()
    return ConversationView.model_validate(conversation)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: str,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> Response:
    conversation = await owned_conversation(db, conversation_id, context.user.id)
    attachments = (
        await db.scalars(select(Attachment).where(Attachment.conversation_id == conversation.id))
    ).all()
    for attachment in attachments:
        services.files.delete(attachment.encrypted_path, "attachments")
        if attachment.extracted_path:
            services.files.delete(attachment.extracted_path, "extracted")
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="conversation.delete",
            target_type="conversation",
            target_id=conversation.id,
        )
    )
    await db.delete(conversation)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{conversation_id}/messages", response_model=JobView, status_code=status.HTTP_202_ACCEPTED
)
async def post_message(
    conversation_id: str,
    payload: MessageCreate,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> JobView:
    conversation = await owned_conversation(db, conversation_id, context.user.id)
    if payload.attachment_ids:
        valid_count = await db.scalars(
            select(Attachment.id).where(
                Attachment.id.in_(payload.attachment_ids),
                Attachment.owner_id == context.user.id,
                Attachment.conversation_id == conversation.id,
            )
        )
        if len(set(valid_count.all())) != len(set(payload.attachment_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Pièce jointe introuvable"
            )
    question = payload.content.strip()
    user_message = Message(conversation_id=conversation.id, role="user", content=question)
    db.add(user_message)
    await db.flush()
    if conversation.title == "Nouvelle conversation":
        conversation.title = question[:80] + ("…" if len(question) > 80 else "")
    conversation.updated_at = utcnow()
    job = Job(
        owner_id=context.user.id,
        kind="answer",
        payload_json=json.dumps(
            {
                "conversation_id": conversation.id,
                "question": question,
                "message_id": user_message.id,
                "attachment_ids": payload.attachment_ids,
                "analysis_mode": payload.analysis_mode,
                "applicable_date": (
                    payload.applicable_date.isoformat() if payload.applicable_date else None
                ),
            },
            ensure_ascii=False,
        ),
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return JobView.model_validate(job)


@jobs_router.get("/{job_id}", response_model=JobView)
async def get_job(
    job_id: str,
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> JobView:
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.owner_id == context.user.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tâche introuvable")
    return JobView.model_validate(job)


@jobs_router.post("/{job_id}/cancel", response_model=JobView)
async def cancel_job(
    job_id: str,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> JobView:
    """Interrompt une génération appartenant à l'utilisateur courant."""
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.owner_id == context.user.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tâche introuvable")
    if job.kind != "answer":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Seules les générations de réponse peuvent être interrompues.",
        )
    if job.status in {"complete", "failed", "cancelled"}:
        return JobView.model_validate(job)
    job.status = "cancelled"
    job.error = "Génération interrompue à la demande de l'utilisateur."
    job.completed_at = utcnow()
    await db.commit()
    await db.refresh(job)
    return JobView.model_validate(job)


@jobs_router.get("/{job_id}/events")
async def job_events(
    job_id: str, context: AuthContext = Depends(authenticate)
) -> EventSourceResponse:
    async def events():  # type: ignore[no-untyped-def]
        last_state = None
        while True:
            async with SessionLocal() as db:
                job = await db.scalar(
                    select(Job).where(Job.id == job_id, Job.owner_id == context.user.id)
                )
                if not job:
                    yield {"event": "error", "data": json.dumps({"detail": "Tâche introuvable"})}
                    return
                state = (job.status, job.progress, job.error, job.result_json)
                if state != last_state:
                    yield {
                        "event": "job",
                        "data": JobView.model_validate(job).model_dump_json(),
                    }
                    last_state = state
                if job.status in {"complete", "failed", "cancelled"}:
                    return
            await asyncio.sleep(0.5)

    return EventSourceResponse(events())
