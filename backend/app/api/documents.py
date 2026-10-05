from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import nullcontext
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, authenticate, require_csrf
from app.cancellation import await_completion
from app.documents import UnsafeDocumentError, validate_document
from app.domain.schemas import AttachmentView
from app.rag.transactions import rollback_corpus_write
from app.services import ServiceContainer, get_services
from app.storage.database import get_session
from app.storage.models import Attachment, AuditEvent, Conversation

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("", response_model=list[AttachmentView])
async def list_documents(
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> list[AttachmentView]:
    rows = (
        await db.scalars(
            select(Attachment)
            .where(Attachment.owner_id == context.user.id)
            .order_by(Attachment.created_at.desc())
        )
    ).all()
    return [AttachmentView.model_validate(row) for row in rows]


@router.post("", response_model=AttachmentView, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    category: Literal["temporary", "reference"] = Form(default="temporary"),
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> AttachmentView:
    if category == "reference" and context.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Droits administrateur requis"
        )
    if conversation_id:
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner_id == context.user.id
            )
        )
        if not conversation:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Conversation introuvable"
            )
    filename = Path(file.filename or "document").name
    data = await file.read(services.settings.max_upload_mb * 1024 * 1024 + 1)
    try:
        validate_document(
            data,
            filename,
            services.settings.max_upload_mb * 1024 * 1024,
            file.content_type,
        )
        await asyncio.to_thread(services.scanner.scan, data, filename)
        extracted = services.extractors.extract(data, filename, file.content_type)
    except (UnsafeDocumentError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    encrypted_path = None
    extracted_path = None
    ingest_result = None
    commit_task = None
    # Prendre le verrou avant le premier flush SQLite évite un cycle avec sync.
    async with services.corpus_lock if category == "reference" else nullcontext():
        try:
            encrypted_path = services.files.put("attachments", data)
            extracted_path = services.files.put("extracted", extracted.encode("utf-8"))
            attachment = Attachment(
                owner_id=context.user.id,
                conversation_id=conversation_id,
                filename=filename,
                content_type=file.content_type or "application/octet-stream",
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                encrypted_path=encrypted_path,
                extracted_path=extracted_path,
                category=category,
            )
            # Le calcul CPU de la référence précède toute écriture SQLite,
            # y compris celle de la pièce jointe et de son événement d'audit.
            if category == "reference":
                ingest_result = await services.ingestor.ingest(
                    db,
                    title=filename,
                    content=extracted,
                    category="documentation_interne",
                    source="interne",
                    external_id=f"internal:{attachment.sha256}",
                    is_internal=True,
                )
            db.add(attachment)
            await db.flush()
            db.add(
                AuditEvent(
                    actor_id=context.user.id,
                    action="document.upload",
                    target_type="attachment",
                    target_id=attachment.id,
                    metadata_json=json.dumps(
                        {"category": category, "size": len(data), "sha256": attachment.sha256},
                        ensure_ascii=False,
                    ),
                )
            )
            commit_task = asyncio.create_task(db.commit())
            await await_completion(commit_task)
        except BaseException:
            try:
                await await_completion(rollback_corpus_write(db, services.ingestor, ingest_result, commit_task))
            finally:
                # If commit was attempted, files may already be referenced by
                # durable SQL rows. Keep them until the outcome is reconciled.
                if commit_task is None:
                    if encrypted_path is not None:
                        services.files.delete(encrypted_path, "attachments")
                    if extracted_path is not None:
                        services.files.delete(extracted_path, "extracted")
            raise
    await db.refresh(attachment)
    return AttachmentView.model_validate(attachment)


@router.get("/{document_id}/download")
async def download_document(
    document_id: str,
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> Response:
    attachment = await db.scalar(
        select(Attachment).where(
            Attachment.id == document_id, Attachment.owner_id == context.user.id
        )
    )
    if not attachment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document introuvable")
    data = services.files.read(attachment.encrypted_path, "attachments")
    safe_name = attachment.filename.replace('"', "")
    return Response(
        content=data,
        media_type=attachment.content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> Response:
    attachment = await db.scalar(
        select(Attachment).where(
            Attachment.id == document_id, Attachment.owner_id == context.user.id
        )
    )
    if not attachment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document introuvable")
    services.files.delete(attachment.encrypted_path, "attachments")
    if attachment.extracted_path:
        services.files.delete(attachment.extracted_path, "extracted")
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="document.delete",
            target_type="attachment",
            target_id=attachment.id,
        )
    )
    await db.delete(attachment)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
