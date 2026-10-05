from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import date, timezone

from sqlalchemy import select

from app.services import get_services
from app.storage.database import SessionLocal
from app.storage.models import (
    Attachment,
    Conversation,
    DocumentTemplate,
    GeneratedDocument,
    Job,
    Message,
    MessageSource,
    SyncRun,
    utcnow,
)


class JobCancelled(Exception):
    """Signal interne : l'utilisateur a annulé la génération en cours."""


class JobRunner:
    def __init__(self) -> None:
        self.services = get_services()
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        await self._cancel_abandoned_jobs()
        while not self._stop.is_set():
            processed = await self.run_once()
            if not processed:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=0.75)
                except TimeoutError:
                    pass

    async def _cancel_abandoned_jobs(self) -> None:
        """N'exécute jamais une demande locale issue d'une session précédente.

        Une génération interrompue ne peut pas être reprise au milieu de la réponse.
        La remettre silencieusement dans la file peut aussi faire passer une ancienne
        analyse 27B avant une nouvelle demande Flash. Au redémarrage, l'opérateur
        a explicitement interrompu la file : les demandes non terminées doivent être
        renvoyées comme telles, puis l'utilisateur peut les envoyer à nouveau.
        """
        async with SessionLocal() as db:
            rows = await db.scalars(select(Job).where(Job.status.in_(("queued", "running"))))
            for job in rows:
                job.status = "failed"
                job.error = "Demande annulée : l'assistant a été redémarré avant sa fin."
                job.completed_at = utcnow()
            await db.commit()

    async def run_once(self) -> bool:
        async with SessionLocal() as db:
            job = await db.scalar(
                select(Job).where(Job.status == "queued").order_by(Job.created_at).limit(1)
            )
            if not job:
                return False
            # rollback() expire les objets ORM, même avec expire_on_commit=False.
            # Garder la valeur scalaire évite une lecture implicite hors await.
            job_id = job.id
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
            except JobCancelled:
                await db.rollback()
                cancelled = await db.get(Job, job_id)
                if cancelled and cancelled.status != "cancelled":
                    cancelled.status = "cancelled"
                    cancelled.error = "Génération interrompue à la demande de l'utilisateur."
                    cancelled.completed_at = utcnow()
                    await db.commit()
            except Exception as exc:
                await db.rollback()
                failed = await db.get(Job, job_id)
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
        recent_messages = list(
            (
                await db.scalars(
                    select(Message)
                    .where(Message.conversation_id == conversation.id)
                    .order_by(Message.created_at.desc())
                    .limit(50)
                )
            ).all()
        )[::-1]
        if payload.get("message_id"):
            for index, item in enumerate(recent_messages):
                if item.id == payload["message_id"]:
                    recent_messages = recent_messages[: index + 1]
                    break
        original_question = payload["question"]
        clarification_details = ""
        clarification_turns = 0
        previous_questions = ""
        if (
            len(recent_messages) >= 3
            and recent_messages[-2].role == "assistant"
            and recent_messages[-2].status == "clarification"
        ):
            index = len(recent_messages) - 3
            clarification_turns = 1
            while (
                index >= 2
                and recent_messages[index - 1].role == "assistant"
                and recent_messages[index - 1].status == "clarification"
            ):
                index -= 2
                clarification_turns += 1
            original_question = recent_messages[index].content
            clarification_details = "\n".join(
                message.content for message in recent_messages[index + 1 :] if message.role == "user"
            )
            previous_questions = "\n".join(
                message.content
                for message in recent_messages[index + 1 :]
                if message.role == "assistant" and message.status == "clarification"
            )
        answer, evidence, asks_clarification = await self._await_answer_or_cancellation(
            job.id,
            self.services.agent.answer(
                db,
                question=original_question,
                attachments=attachments,
                applicable_date=applicable_date,
                thinking=payload.get("analysis_mode") == "deep",
                flash=payload.get("analysis_mode") == "flash",
                clarification_details=clarification_details,
                clarification_turns=clarification_turns,
                previous_questions=previous_questions,
            ),
        )
        await self._raise_if_cancelled(job.id)
        generated_document: GeneratedDocument | None = None
        if (
            self.services.settings.answer_mode != "documentary"
            and self._requests_word_document(payload["question"])
            and not asks_clarification
        ):
            generated_document = await self._generate_word_from_answer(db, job.owner_id, answer)
            if generated_document:
                answer += (
                    "\n\n---\n\n"
                    f"[Télécharger le document Word](/api/v1/generated-documents/{generated_document.id}/docx)"
                )
        job.progress = 85
        request_time = job.created_at
        if request_time.tzinfo is None:
            request_time = request_time.replace(tzinfo=timezone.utc)
        response_seconds = max(0, math.ceil((utcnow() - request_time).total_seconds()))
        message = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=answer,
            status="clarification" if asks_clarification else "complete",
            response_seconds=response_seconds,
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

    @staticmethod
    def _requests_word_document(question: str) -> bool:
        return bool(re.search(r"\b(?:word|docx|document\s+word)\b", question, re.IGNORECASE))

    async def _generate_word_from_answer(
        self, db, owner_id: str, answer: str
    ) -> GeneratedDocument | None:  # type: ignore[no-untyped-def]
        template = await db.scalar(
            select(DocumentTemplate)
            .where(
                DocumentTemplate.name == "Courrier avocat - canevas",
                DocumentTemplate.active.is_(True),
            )
            .order_by(DocumentTemplate.created_at.desc())
            .limit(1)
        )
        if not template:
            return None
        mapping = json.loads(template.field_mapping_json)
        fields = {
            "objet": "Réponse",
            "corps": answer,
            "formule_politesse": "Je vous prie d’agréer, Maître, l’expression de mes salutations distinguées.",
            "signataire": "Le Directeur interrégional",
        }
        try:
            docx = self.services.templates.render(
                self.services.files.read(template.encrypted_path, "templates"),
                {str(mapping[key]): value for key, value in fields.items() if key in mapping},
            )
        except ValueError:
            return None
        generated = GeneratedDocument(
            owner_id=owner_id,
            template_id=template.id,
            filename="reponse.docx",
            docx_path=self.services.files.put("generated", docx),
            pdf_status="not_requested",
        )
        db.add(generated)
        await db.flush()
        return generated

    async def _await_answer_or_cancellation(self, job_id: str, work):  # type: ignore[no-untyped-def]
        task = asyncio.create_task(work)
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=0.25)
                if done:
                    return task.result()
                await self._raise_if_cancelled(job_id)
        except JobCancelled:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            raise

    async def _raise_if_cancelled(self, job_id: str) -> None:
        async with SessionLocal() as control_db:
            status = await control_db.scalar(select(Job.status).where(Job.id == job_id))
        if status == "cancelled":
            raise JobCancelled()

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
