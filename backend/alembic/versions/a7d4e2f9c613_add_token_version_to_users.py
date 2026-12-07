"""add token_version to users

Revision ID: a7d4e2f9c613
Revises: f3a9c2d7e481
Create Date: 2026-12-07 15:00:00.000000

Every access token carries the account's token_version when it was issued. Signing out or
changing the password adds 1, so tokens issued before stop working at once (server-side sign-out).
Existing rows start at 0, which is also what tokens issued before this column existed count as.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7d4e2f9c613"
down_revision: Union[str, None] = "f3a9c2d7e481"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
