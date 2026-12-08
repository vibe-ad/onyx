"""add scheduled_task__removed_integration

A task keeps the name of each integration that an admin deleted while the
task used it, until the owner removes it from the task; the link rows go
with the integration. The table has no foreign key, so creating it and
writing to it lock no other table.

Revision ID: 7ed1733e53b3
Revises: a4c7e1f93b20
Create Date: 2026-12-08 23:50:00.000000

"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision = "7ed1733e53b3"
down_revision = "a4c7e1f93b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scheduled_task__removed_integration",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scheduled_task_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("integration_name", sa.String(), nullable=False),
        sa.Column(
            "removed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_scheduled_task__removed_integration_scheduled_task_id",
        "scheduled_task__removed_integration",
        ["scheduled_task_id"],
    )


def downgrade() -> None:
    op.drop_table("scheduled_task__removed_integration")
