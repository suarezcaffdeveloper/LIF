"""agrego indices para consultas publicas (partido, estadisticas, jugador, noticia, video)

Revision ID: c3a91f5d7e20
Revises: bd830671e5da
Create Date: 2026-12-01 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3a91f5d7e20'
down_revision = 'bd830671e5da'
branch_labels = None
depends_on = None

INDICES = [
    ('ix_partido_torneo_categoria', 'partido', ['torneo_id', sa.text('lower(categoria)')]),
    ('ix_partido_equipo_local', 'partido', ['equipo_local_id']),
    ('ix_partido_equipo_visitante', 'partido', ['equipo_visitante_id']),
    ('ix_partido_fase', 'partido', ['fase_id']),
    ('ix_estado_jugador_partido_partido', 'estado_jugador_partido', ['id_partido']),
    ('ix_jugador_club', 'jugador', ['club_id']),
    ('ix_jugador_equipo_equipo', 'jugador_equipo', ['equipo_id']),
    ('ix_noticia_fecha', 'noticia', ['fecha_publicacion']),
    ('ix_video_fecha', 'video', ['fecha_subida']),
]


def upgrade():
    for nombre, tabla, columnas in INDICES:
        op.create_index(nombre, tabla, columnas, if_not_exists=True)


def downgrade():
    for nombre, tabla, _ in reversed(INDICES):
        op.drop_index(nombre, table_name=tabla, if_exists=True)
