"""Facts from the official university registers, refreshed by Celery. Additive.

Revision ID: c9e0f1a2b3d4
Revises: b8d9e0f1a2c3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9e0f1a2b3d4"
down_revision: str | None = "b8d9e0f1a2c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "university_register_facts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("university_id", sa.Integer(), sa.ForeignKey("universities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("country", sa.String(120), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("registry_id", sa.String(80), nullable=False),
        sa.Column("registry_name", sa.String(500), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_university_register_facts_university_id", "university_register_facts", ["university_id"], unique=True)
    op.create_index("ix_university_register_facts_registry_name", "university_register_facts", ["registry_name"])


def downgrade() -> None:
    op.drop_table("university_register_facts")
