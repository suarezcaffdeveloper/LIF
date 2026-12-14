"""agrego boletines y su tabla de sanciones

Revision ID: a7b1e5c94d28
Revises: a1b2c3d4e5f6
Create Date: 2026-12-14 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7b1e5c94d28'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'boletin',
        sa.Column('id_boletin', sa.Integer(), nullable=False),
        sa.Column('titulo', sa.String(length=300), nullable=False),
        sa.Column('fecha', sa.Date(), nullable=False),
        sa.Column('bloque', sa.String(length=20), nullable=False, server_default='ambos'),
        sa.Column('archivo_url', sa.String(length=500), nullable=False),
        sa.Column('creado', sa.DateTime(), nullable=False),
        sa.Column('id_autor', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['id_autor'], ['usuario.id_usuario']),
        sa.PrimaryKeyConstraint('id_boletin'),
    )
    with op.batch_alter_table('boletin', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_boletin_fecha'), ['fecha'], unique=False)

    op.create_table(
        'boletin_sancion',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('id_boletin', sa.Integer(), nullable=False),
        sa.Column('orden', sa.Integer(), nullable=False),
        sa.Column('jugador', sa.String(length=150), nullable=False),
        sa.Column('club', sa.String(length=150), nullable=True),
        sa.Column('categoria', sa.String(length=100), nullable=True),
        sa.Column('partido', sa.String(length=200), nullable=True),
        sa.Column('sancion', sa.String(length=150), nullable=False),
        sa.Column('articulo', sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(['id_boletin'], ['boletin.id_boletin'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('boletin_sancion', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_boletin_sancion_id_boletin'), ['id_boletin'], unique=False)


def downgrade():
    with op.batch_alter_table('boletin_sancion', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_boletin_sancion_id_boletin'))
    op.drop_table('boletin_sancion')
    with op.batch_alter_table('boletin', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_boletin_fecha'))
    op.drop_table('boletin')
