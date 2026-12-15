"""agrego fin_real a partido

Revision ID: a7c3e9d15b42
Revises: e2f7b4c91d38
Create Date: 2026-12-14 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c3e9d15b42'
down_revision = 'e2f7b4c91d38'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('partido', schema=None) as batch_op:
        batch_op.add_column(sa.Column('fin_real', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('partido', schema=None) as batch_op:
        batch_op.drop_column('fin_real')
