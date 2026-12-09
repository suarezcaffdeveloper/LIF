"""agrego foto_url (opcional) a jugador

Revision ID: e5f9c3b72a46
Revises: d4e8b2a61f35
Create Date: 2026-12-09 13:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5f9c3b72a46'
down_revision = 'd4e8b2a61f35'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('jugador', schema=None) as batch_op:
        batch_op.add_column(sa.Column('foto_url', sa.String(length=300), nullable=True))


def downgrade():
    with op.batch_alter_table('jugador', schema=None) as batch_op:
        batch_op.drop_column('foto_url')
