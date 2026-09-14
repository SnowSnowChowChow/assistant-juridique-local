"""Schéma applicatif initial.

Revision ID: 20260914_0001
Revises:
"""

from __future__ import annotations

from alembic import op
from app.storage import models  # noqa: F401
from app.storage.database import Base

revision = "20260914_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS legal_chunks_fts USING fts5(
                chunk_id UNINDEXED,
                title,
                article,
                content,
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        op.execute("DROP TABLE IF EXISTS legal_chunks_fts")
    Base.metadata.drop_all(bind=op.get_bind())
