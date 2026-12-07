"""add LIME explanation columns to explainability

Revision ID: f3a9c2d7e481
Revises: e5b1c7a3d920
Create Date: 2026-12-07 12:00:00.000000

Image checks can now be explained with LIME (image_module notebook 04) as well as Grad-CAM.
LIME is made only when a user asks for it, so both columns are nullable and stay NULL until then.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f3a9c2d7e481"
down_revision: Union[str, None] = "e5b1c7a3d920"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("explainability", sa.Column("lime_path", sa.String(length=512), nullable=True))
    op.add_column("explainability", sa.Column("lime_summary", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("explainability", "lime_summary")
    op.drop_column("explainability", "lime_path")
