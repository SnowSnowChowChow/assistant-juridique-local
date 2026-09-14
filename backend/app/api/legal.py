from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, authenticate
from app.domain.schemas import EvidenceView, LegalSearchRequest
from app.services import ServiceContainer, get_services
from app.storage.database import get_session
from app.storage.models import LegalChunk, LegalDocument, LegalVersion

router = APIRouter(prefix="/legal", tags=["recherche juridique"])


@router.get("/sources/{source_id}", response_model=EvidenceView)
async def get_legal_source(
    source_id: str,
    _context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> EvidenceView:
    row = (
        await db.execute(
            select(LegalChunk, LegalVersion, LegalDocument)
            .join(LegalVersion, LegalVersion.id == LegalChunk.version_id)
            .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
            .where(LegalChunk.id == source_id)
        )
    ).first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Source juridique introuvable"
        )
    chunk, version, document = row
    return EvidenceView(
        id=chunk.id,
        title=chunk.title,
        text=chunk.content,
        source_url=document.source_url,
        source_type=document.source,
        article=chunk.article,
        score=0.0,
        metadata={
            "document_id": document.id,
            "version": version.version_label,
            "effective_from": (
                version.effective_from.isoformat() if version.effective_from else None
            ),
            "effective_to": version.effective_to.isoformat() if version.effective_to else None,
            "category": document.category,
        },
    )


@router.post("/search", response_model=list[EvidenceView])
async def search_legal_sources(
    payload: LegalSearchRequest,
    _context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> list[EvidenceView]:
    results = await services.retriever.search(
        db,
        payload.query,
        applicable_date=payload.applicable_date,
        limit=payload.limit,
    )
    return [
        EvidenceView(
            id=item.id,
            title=item.title,
            text=item.text,
            source_url=item.source_url,
            source_type=item.source_type,
            article=item.article,
            jurisdiction=item.jurisdiction,
            decision_number=item.decision_number,
            decision_date=item.decision_date,
            score=item.score,
            metadata=item.metadata,
        )
        for item in results
    ]
