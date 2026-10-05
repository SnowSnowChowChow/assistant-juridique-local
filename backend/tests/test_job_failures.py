from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.jobs.runner as runner_module
from app.config import Settings
from app.jobs.runner import JobCancelled, JobRunner
from app.storage.database import Base, build_engine
from app.storage.models import AuditEvent, Job, Message, User


@pytest.mark.parametrize("operation", ["model_failure", "cancellation"])
async def test_rollback_records_job_outcome_and_worker_can_process_next_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    settings = Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'job-failures.db').as_posix()}",
        answer_mode="documentary", automatic_source_sync=False,
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "SessionLocal", factory)
    monkeypatch.setattr(runner_module, "get_services", lambda: SimpleNamespace(settings=settings))
    try:
        async with factory() as db:
            user = User(username="job-fixture", display_name="Fixture", password_hash="fixture")
            db.add(user)
            await db.flush()
            first = Job(kind="answer", owner_id=user.id, payload_json="{}")
            db.add(first)
            await db.flush()
            first_id = first.id
            await db.commit()
            second = Job(kind="answer", owner_id=user.id, payload_json="{}")
            db.add(second)
            await db.flush()
            second_id = second.id
            await db.commit()
        worker = JobRunner()

        async def interrupted(db: AsyncSession, job: Job) -> None:
            # _answer_job lit les messages avant d'attendre le modèle : cette
            # lecture ouvre une transaction que rollback() devra annuler.
            await db.scalar(select(func.count()).select_from(Message))
            db.add(AuditEvent(action="fixture.partial", target_type="job", target_id=job.id))
            await db.flush()
            if operation == "cancellation":
                raise JobCancelled()
            raise TimeoutError("Fictitious model timeout")

        monkeypatch.setattr(worker, "_answer_job", interrupted)
        assert await worker.run_once() is True
        async with factory() as db:
            saved = await db.get(Job, first_id)
            assert saved is not None
            assert saved.status == ("cancelled" if operation == "cancellation" else "failed")
            assert saved.completed_at is not None
            assert saved.error is not None
            if operation == "cancellation":
                assert "interrompue" in saved.error
            else:
                assert saved.error == "Fictitious model timeout"
            assert await db.scalar(select(func.count()).select_from(AuditEvent)) == 0
            queued = await db.get(Job, second_id)
            assert queued is not None and queued.status == "queued"

        async def succeeding(db: AsyncSession, job: Job) -> None:
            assert job.id == second_id
            await db.scalar(select(func.count()).select_from(Message))

        monkeypatch.setattr(worker, "_answer_job", succeeding)
        assert await worker.run_once() is True
        async with factory() as db:
            saved = await db.get(Job, second_id)
            assert saved is not None and saved.status == "complete"
            assert saved.progress == 100 and saved.completed_at is not None
        assert await worker.run_once() is False
    finally:
        await engine.dispose()
