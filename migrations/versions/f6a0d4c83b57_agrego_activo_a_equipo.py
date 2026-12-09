"""agrego activo a equipo (baja/alta de categorias por club)

Revision ID: f6a0d4c83b57
Revises: e5f9c3b72a46
Create Date: 2026-12-09 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f6a0d4c83b57'
down_revision = 'e5f9c3b72a46'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('equipo', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('activo', sa.Boolean(), nullable=False, server_default=sa.true())
        )


def downgrade():
    with op.batch_alter_table('equipo', schema=None) as batch_op:
        batch_op.drop_column('activo')
