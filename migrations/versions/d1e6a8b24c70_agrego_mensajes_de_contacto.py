"""agrego mensajes de contacto

Revision ID: d1e6a8b24c70
Revises: b3c9d2e7f1a4
Create Date: 2026-12-14 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd1e6a8b24c70'
down_revision = 'b3c9d2e7f1a4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'mensaje_contacto',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('creado', sa.DateTime(), nullable=False),
        sa.Column('nombre', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=200), nullable=False),
        sa.Column('motivo', sa.String(length=40), nullable=False),
        sa.Column('mensaje', sa.Text(), nullable=False),
        sa.Column('ip_hash', sa.String(length=64), nullable=True),
        sa.Column('enviado_ok', sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('mensaje_contacto', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_mensaje_contacto_creado'), ['creado'], unique=False)


def downgrade():
    with op.batch_alter_table('mensaje_contacto', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mensaje_contacto_creado'))
    op.drop_table('mensaje_contacto')
