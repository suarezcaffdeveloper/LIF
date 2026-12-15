"""agrego designaciones arbitrales

Revision ID: e2f7b4c91d38
Revises: d1e6a8b24c70
Create Date: 2026-12-14 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e2f7b4c91d38'
down_revision = 'd1e6a8b24c70'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'designacion',
        sa.Column('id_designacion', sa.Integer(), nullable=False),
        sa.Column('titulo', sa.String(length=300), nullable=False),
        sa.Column('fecha', sa.Date(), nullable=False),
        sa.Column('bloque', sa.String(length=20), nullable=False, server_default='ambos'),
        sa.Column('archivo_url', sa.String(length=500), nullable=False),
        sa.Column('creado', sa.DateTime(), nullable=False),
        sa.Column('id_autor', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['id_autor'], ['usuario.id_usuario']),
        sa.PrimaryKeyConstraint('id_designacion'),
    )
    with op.batch_alter_table('designacion', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_designacion_fecha'), ['fecha'], unique=False)


def downgrade():
    with op.batch_alter_table('designacion', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_designacion_fecha'))
    op.drop_table('designacion')
