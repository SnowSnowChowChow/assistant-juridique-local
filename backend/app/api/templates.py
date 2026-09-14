from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, authenticate, require_admin_csrf, require_csrf
from app.documents import UnsafeDocumentError, validate_document
from app.domain.schemas import GeneratedDocumentView, GenerateDocumentRequest, TemplateCreateView
from app.services import ServiceContainer, get_services
from app.storage.database import get_session
from app.storage.models import AuditEvent, DocumentTemplate, GeneratedDocument

router = APIRouter(prefix="/templates", tags=["canevas"])
generated_router = APIRouter(prefix="/generated-documents", tags=["documents générés"])


@router.get("", response_model=list[TemplateCreateView])
async def list_templates(
    _context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> list[TemplateCreateView]:
    rows = (
        await db.scalars(
            select(DocumentTemplate)
            .where(DocumentTemplate.active.is_(True))
            .order_by(DocumentTemplate.name)
        )
    ).all()
    return [TemplateCreateView.model_validate(row) for row in rows]


@router.post("", response_model=TemplateCreateView, status_code=status.HTTP_201_CREATED)
async def upload_template(
    file: UploadFile = File(...),
    name: str = Form(..., min_length=1, max_length=200),
    version: str = Form(default="1", max_length=80),
    field_mapping_json: str = Form(default="{}"),
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> TemplateCreateView:
    filename = Path(file.filename or "").name
    if Path(filename).suffix.casefold() != ".docx":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Un canevas DOCX est requis"
        )
    data = await file.read(services.settings.max_upload_mb * 1024 * 1024 + 1)
    try:
        validate_document(
            data,
            filename,
            services.settings.max_upload_mb * 1024 * 1024,
            file.content_type,
        )
        await asyncio.to_thread(services.scanner.scan, data, filename)
        mapping = json.loads(field_mapping_json)
        if (
            not isinstance(mapping, dict)
            or not mapping
            or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in mapping.items()
            )
        ):
            raise ValueError("Le mapping doit être un objet JSON chaîne-vers-chaîne non vide")
        if any(not key.strip() or not value.strip() for key, value in mapping.items()):
            raise ValueError("Les noms de champs et leurs zones cibles ne peuvent pas être vides")
        if len(set(mapping.values())) != len(mapping):
            raise ValueError("Chaque champ doit viser une zone distincte du canevas")
        services.templates.render(
            data,
            {selector: f"VALIDATION-{index}" for index, selector in enumerate(mapping.values())},
        )
    except (UnsafeDocumentError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    clean_name = name.strip()
    clean_version = version.strip() or "1"
    if await db.scalar(
        select(DocumentTemplate.id).where(
            DocumentTemplate.name == clean_name, DocumentTemplate.version == clean_version
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cette version du canevas existe déjà",
        )
    template = DocumentTemplate(
        name=clean_name,
        version=clean_version,
        sha256=hashlib.sha256(data).hexdigest(),
        encrypted_path=services.files.put("templates", data),
        field_mapping_json=json.dumps(mapping, ensure_ascii=False),
    )
    db.add(template)
    await db.flush()
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="template.create",
            target_type="document_template",
            target_id=template.id,
            metadata_json=json.dumps(
                {"version": template.version, "field_count": len(mapping)}, ensure_ascii=False
            ),
        )
    )
    await db.commit()
    await db.refresh(template)
    return TemplateCreateView.model_validate(template)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_template(
    template_id: str,
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    template = await db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Canevas introuvable")
    template.active = False
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="template.deactivate",
            target_type="document_template",
            target_id=template.id,
        )
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@generated_router.get("", response_model=list[GeneratedDocumentView])
async def list_generated(
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> list[GeneratedDocumentView]:
    rows = (
        await db.scalars(
            select(GeneratedDocument)
            .where(GeneratedDocument.owner_id == context.user.id)
            .order_by(GeneratedDocument.created_at.desc())
        )
    ).all()
    return [GeneratedDocumentView.model_validate(row) for row in rows]


@generated_router.post(
    "", response_model=GeneratedDocumentView, status_code=status.HTTP_201_CREATED
)
async def generate_document(
    payload: GenerateDocumentRequest,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> GeneratedDocumentView:
    template = await db.scalar(
        select(DocumentTemplate).where(
            DocumentTemplate.id == payload.template_id, DocumentTemplate.active.is_(True)
        )
    )
    if not template:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Canevas introuvable")
    mapping = json.loads(template.field_mapping_json)
    replacements = {
        str(mapping.get(field_name, f"{{{{{field_name}}}}}")): value
        for field_name, value in payload.fields.items()
    }
    try:
        template_bytes = services.files.read(template.encrypted_path, "templates")
        docx = services.templates.render(template_bytes, replacements)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    generated = GeneratedDocument(
        owner_id=context.user.id,
        template_id=template.id,
        filename=payload.filename.removesuffix(".docx") + ".docx",
        docx_path=services.files.put("generated", docx),
        pdf_status="queued" if payload.export_pdf else "not_requested",
    )
    db.add(generated)
    await db.flush()
    if payload.export_pdf:
        try:
            async with services.word_lock:
                pdf = await asyncio.to_thread(
                    services.pdf.export,
                    docx,
                    services.settings.data_dir / "temp",
                    110,
                )
            generated.pdf_path = services.files.put("generated", pdf)
            generated.pdf_status = "complete"
        except Exception:
            generated.pdf_status = "failed"
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="document.generate",
            target_type="generated_document",
            target_id=generated.id,
            metadata_json=json.dumps(
                {"template_id": template.id, "pdf_status": generated.pdf_status},
                ensure_ascii=False,
            ),
        )
    )
    await db.commit()
    await db.refresh(generated)
    return GeneratedDocumentView.model_validate(generated)


@generated_router.get("/{document_id}/{format}")
async def download_generated(
    document_id: str,
    format: str,
    context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> Response:
    generated = await db.scalar(
        select(GeneratedDocument).where(
            GeneratedDocument.id == document_id,
            GeneratedDocument.owner_id == context.user.id,
        )
    )
    if not generated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document introuvable")
    if format == "docx":
        stored_path = generated.docx_path
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        filename = generated.filename
    elif format == "pdf" and generated.pdf_path:
        stored_path = generated.pdf_path
        media_type = "application/pdf"
        filename = generated.filename.removesuffix(".docx") + ".pdf"
    else:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Format indisponible")
    data = services.files.read(stored_path, "generated")
    safe_name = filename.replace('"', "")
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )
