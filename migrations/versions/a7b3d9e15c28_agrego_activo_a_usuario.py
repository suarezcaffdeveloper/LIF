"""agrego activo a usuario (baja/alta de periodistas)

Revision ID: a7b3d9e15c28
Revises: f6a0d4c83b57
Create Date: 2026-12-09 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7b3d9e15c28'
down_revision = 'f6a0d4c83b57'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('activo', sa.Boolean(), nullable=False, server_default=sa.true())
        )


def downgrade():
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.drop_column('activo')
