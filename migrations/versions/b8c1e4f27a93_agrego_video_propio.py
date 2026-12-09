"""agrego campos de video propio (R2) a video

Revision ID: b8c1e4f27a93
Revises: a7b3d9e15c28
Create Date: 2026-12-09 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b8c1e4f27a93'
down_revision = 'a7b3d9e15c28'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('video', schema=None) as batch_op:
        batch_op.add_column(sa.Column('tipo', sa.String(length=20), nullable=False, server_default='youtube'))
        batch_op.add_column(sa.Column('poster_url', sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column('tamano_bytes', sa.BigInteger(), nullable=True))


def downgrade():
    with op.batch_alter_table('video', schema=None) as batch_op:
        batch_op.drop_column('tamano_bytes')
        batch_op.drop_column('poster_url')
        batch_op.drop_column('tipo')
