"""add removed_integrations to scheduled_task

The task keeps the names of integrations that an admin deleted, so its page
can say what it lost. A constant default changes only the catalog. The change
runs in with_bounded_lock_wait, so a long scheduled_task writer cannot queue
the dispatcher behind the brief ACCESS EXCLUSIVE lock.

Revision ID: 9ee3f40357ed
Revises: a4c7e1f93b20
Create Date: 2026-12-08 22:10:00.000000

"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from onyx.db.engine.migration_lock_wait import with_bounded_lock_wait

# revision identifiers, used by Alembic.
revision = "9ee3f40357ed"
down_revision = "a4c7e1f93b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with_bounded_lock_wait(
        op.get_bind(),
        lambda: op.add_column(
            "scheduled_task",
            sa.Column(
                "removed_integrations",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        ),
        "Adding scheduled_task.removed_integrations",
    )


def downgrade() -> None:
    with_bounded_lock_wait(
        op.get_bind(),
        lambda: op.drop_column("scheduled_task", "removed_integrations"),
        "Dropping scheduled_task.removed_integrations",
    )
