"""Durée de génération conservée sur chaque réponse de l'assistant.

Revision ID: 20260915_0002
Revises: 20260914_0001
"""

import json
import math
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "20260915_0002"
down_revision = "20260914_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if "response_seconds" not in {
        column["name"] for column in sa.inspect(connection).get_columns("messages")
    }:
        op.add_column("messages", sa.Column("response_seconds", sa.Integer(), nullable=True))
    # Les tâches déjà terminées contiennent l'identifiant de leur réponse.
    # On récupère leur durée sans relancer le modèle ni modifier le texte.
    jobs = connection.execute(
        sa.text(
            "SELECT result_json, created_at, completed_at FROM jobs "
            "WHERE kind = 'answer' AND status = 'complete' "
            "AND result_json IS NOT NULL AND completed_at IS NOT NULL"
        )
    ).mappings()
    for job in jobs:
        try:
            message_id = json.loads(job["result_json"])["message_id"]
            created = datetime.fromisoformat(str(job["created_at"]))
            completed = datetime.fromisoformat(str(job["completed_at"]))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if completed.tzinfo is None:
                completed = completed.replace(tzinfo=timezone.utc)
            seconds = max(0, math.ceil((completed - created).total_seconds()))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            continue
        connection.execute(
            sa.text(
                "UPDATE messages SET response_seconds = :seconds "
                "WHERE id = :message_id AND response_seconds IS NULL"
            ),
            {"seconds": seconds, "message_id": message_id},
        )


def downgrade() -> None:
    op.drop_column("messages", "response_seconds")
