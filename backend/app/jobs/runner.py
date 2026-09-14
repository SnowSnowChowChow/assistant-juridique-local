from __future__ import annotations

import asyncio
import json
from datetime import date

from sqlalchemy import select

from app.services import get_services
from app.storage.database import SessionLocal
from app.storage.models import (
    Attachment,
    Conversation,
    Job,
    Message,
    MessageSource,
    SyncRun,
    utcnow,
)


class JobRunner:
    def __init__(self) -> None:
        self.services = get_services()
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        await self._recover_interrupted()
        while not self._stop.is_set():
            processed = await self.run_once()
            if not processed:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=0.75)
                except TimeoutError:
                    pass

    async def _recover_interrupted(self) -> None:
        async with SessionLocal() as db:
            rows = await db.scalars(select(Job).where(Job.status == "running"))
            for job in rows:
                job.status = "queued"
                job.started_at = None
            await db.commit()

    async def run_once(self) -> bool:
        async with SessionLocal() as db:
            job = await db.scalar(
                select(Job).where(Job.status == "queued").order_by(Job.created_at).limit(1)
            )
            if not job:
                return False
            job.status = "running"
            job.started_at = utcnow()
            job.progress = 5
            await db.commit()
            try:
                if job.kind == "answer":
                    await self._answer_job(db, job)
                elif job.kind == "sync":
                    await self._sync_job(db, job)
                else:
                    raise ValueError(f"Type de tâche non pris en charge : {job.kind}")
                job.status = "complete"
                job.progress = 100
                job.completed_at = utcnow()
                await db.commit()
            except Exception as exc:
                await db.rollback()
                failed = await db.get(Job, job.id)
                if failed:
                    failed.status = "failed"
                    failed.error = str(exc)[:4000]
                    failed.completed_at = utcnow()
                    await db.commit()
            return True

    async def _answer_job(self, db, job: Job) -> None:  # type: ignore[no-untyped-def]
        payload = json.loads(job.payload_json)
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == payload["conversation_id"],
                Conversation.owner_id == job.owner_id,
            )
        )
        if not conversation:
            raise ValueError("Conversation introuvable")
        attachments: list[Attachment] = []
        if payload.get("attachment_ids"):
            attachments = list(
                (
                    await db.scalars(
                        select(Attachment).where(
                            Attachment.id.in_(payload["attachment_ids"]),
                            Attachment.owner_id == job.owner_id,
                        )
                    )
                ).all()
            )
        job.progress = 20
        await db.commit()
        applicable_date = (
            date.fromisoformat(payload["applicable_date"])
            if payload.get("applicable_date")
            else None
        )
        answer, evidence = await self.services.agent.answer(
            db,
            question=payload["question"],
            attachments=attachments,
            applicable_date=applicable_date,
            thinking=payload.get("analysis_mode") == "deep",
        )
        job.progress = 85
        message = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=answer,
            status="complete",
        )
        db.add(message)
        await db.flush()
        for item in evidence:
            db.add(
                MessageSource(
                    message_id=message.id,
                    chunk_id=item.metadata.get("chunk_id"),
                    source_key=item.id,
                    title=item.title,
                    excerpt=item.text[:2000],
                    source_url=item.source_url,
                    score=item.score,
                )
            )
        conversation.updated_at = utcnow()
        job.result_json = json.dumps({"message_id": message.id}, ensure_ascii=False)

    async def _sync_job(self, db, job: Job) -> None:  # type: ignore[no-untyped-def]
        payload = json.loads(job.payload_json)
        sync_run = await db.get(SyncRun, payload["sync_run_id"])
        if not sync_run:
            raise ValueError("Synchronisation introuvable")
        job.progress = 10
        await db.commit()
        await self.services.sync.run(db, sync_run, payload["sources"])
        if sync_run.status == "failed":
            errors = json.loads(sync_run.errors_json)
            detail = "; ".join(str(error) for error in errors if error)
            raise RuntimeError(detail or "La synchronisation a échoué")
        job.result_json = json.dumps({"sync_run_id": sync_run.id}, ensure_ascii=False)
