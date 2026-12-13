"""delegado: club en usuario, estado del partido y eventos en vivo

Revision ID: a1b2c3d4e5f6
Revises: c9d2f5a38b14
Create Date: 2026-12-13 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1b2c3d4e5f6'
down_revision = 'c9d2f5a38b14'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.add_column(sa.Column('club_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_usuario_club', 'club', ['club_id'], ['id'])

    with op.batch_alter_table('partido', schema=None) as batch_op:
        batch_op.add_column(sa.Column('estado', sa.String(length=15), nullable=False, server_default='programado'))
        batch_op.add_column(sa.Column('inicio_real', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('cerrado_por', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_partido_cerrado_por', 'usuario', ['cerrado_por'], ['id_usuario'])
        batch_op.create_index('ix_partido_estado', ['estado'], unique=False)

    # Lo que ya tiene resultado queda finalizado.
    op.execute("UPDATE partido SET estado = 'finalizado' WHERE jugado = true")

    op.create_table(
        'evento_partido',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('partido_id', sa.Integer(), nullable=False),
        sa.Column('tipo', sa.String(length=15), nullable=False),
        sa.Column('equipo_id', sa.Integer(), nullable=False),
        sa.Column('jugador_id', sa.Integer(), nullable=True),
        sa.Column('minuto', sa.Integer(), nullable=True),
        sa.Column('anulado', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('token', sa.String(length=64), nullable=True),
        sa.Column('creado_por', sa.Integer(), nullable=True),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.Column('anulado_por', sa.Integer(), nullable=True),
        sa.Column('anulado_en', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['partido_id'], ['partido.id']),
        sa.ForeignKeyConstraint(['equipo_id'], ['equipo.id']),
        sa.ForeignKeyConstraint(['jugador_id'], ['jugador.numero_carnet']),
        sa.ForeignKeyConstraint(['creado_por'], ['usuario.id_usuario']),
        sa.ForeignKeyConstraint(['anulado_por'], ['usuario.id_usuario']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token'),
    )
    op.create_index('ix_evento_partido_partido', 'evento_partido', ['partido_id'], unique=False)


def downgrade():
    op.drop_index('ix_evento_partido_partido', table_name='evento_partido')
    op.drop_table('evento_partido')
    with op.batch_alter_table('partido', schema=None) as batch_op:
        batch_op.drop_index('ix_partido_estado')
        batch_op.drop_constraint('fk_partido_cerrado_por', type_='foreignkey')
        batch_op.drop_column('cerrado_por')
        batch_op.drop_column('inicio_real')
        batch_op.drop_column('estado')
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.drop_constraint('fk_usuario_club', type_='foreignkey')
        batch_op.drop_column('club_id')
