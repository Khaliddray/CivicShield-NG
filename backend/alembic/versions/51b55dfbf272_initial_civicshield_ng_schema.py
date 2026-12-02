"""Initial CivicShield NG schema

Revision ID: 51b55dfbf272
Revises: 
Create Date: 2026-11-04 14:58:08.448537

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '51b55dfbf272'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Authoritative baseline: create every table declared in the ORM metadata.

    This is deliberately metadata-driven rather than a hand-maintained list of
    CREATE TABLE statements, so the baseline can never drift from the models.
    `create_all` is idempotent and therefore safe on both empty and pre-existing
    databases (legacy databases are subsequently stamped through this revision).
    """
    from backend.app.models import Base

    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    """No-op: downgrading the baseline would destroy production data."""
    pass
    # ### end Alembic commands ###
