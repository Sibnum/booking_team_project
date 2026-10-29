"""Update enum values to uppercase per OpenAPI spec

Revision ID: c3f5b7d9e2f0
Revises: b2f4a6c8e0d1
Create Date: 2026-10-29 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c3f5b7d9e2f0'
down_revision: Union[str, Sequence[str], None] = 'b2f4a6c8e0d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade: привести значения roles/status к формату спецификации."""
    op.execute(
        """
        UPDATE users
        SET role = CASE role
            WHEN 'admin' THEN 'ADMIN'
            WHEN 'manager' THEN 'MANAGER'
            WHEN 'user' THEN 'USER'
            ELSE role
        END
        """,
    )
    op.execute(
        """
        UPDATE booking
        SET status = CASE status
            WHEN 'booking' THEN 'BOOKING'
            WHEN 'active' THEN 'ACTIVE'
            WHEN 'cancelled' THEN 'CANCELED'
            WHEN 'completed' THEN 'COMPLETED'
            ELSE status
        END
        """,
    )


def downgrade() -> None:
    """Downgrade: вернуть старые значения."""
    op.execute(
        """
        UPDATE users
        SET role = CASE role
            WHEN 'ADMIN' THEN 'admin'
            WHEN 'MANAGER' THEN 'manager'
            WHEN 'USER' THEN 'user'
            ELSE role
        END
        """,
    )
    op.execute(
        """
        UPDATE booking
        SET status = CASE status
            WHEN 'BOOKING' THEN 'booking'
            WHEN 'ACTIVE' THEN 'active'
            WHEN 'CANCELED' THEN 'cancelled'
            WHEN 'COMPLETED' THEN 'completed'
            ELSE status
        END
        """,
    )
