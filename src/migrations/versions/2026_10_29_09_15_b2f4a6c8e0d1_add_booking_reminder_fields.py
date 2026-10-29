"""Add reminder fields to booking

Revision ID: b2f4a6c8e0d1
Revises: a7e3c9f2d1b4
Create Date: 2026-10-29 09:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2f4a6c8e0d1'
down_revision: Union[str, Sequence[str], None] = 'a7e3c9f2d1b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'booking',
        sa.Column(
            'remind_before_minutes',
            sa.Integer(),
            nullable=True,
            comment='За сколько минут до начала напомнить (None — без напоминания)',
        ),
    )
    op.add_column(
        'booking',
        sa.Column(
            'reminder_task_id',
            sa.String(length=155),
            nullable=True,
            comment='ID задачи Celery для напоминания',
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('booking', 'reminder_task_id')
    op.drop_column('booking', 'remind_before_minutes')
