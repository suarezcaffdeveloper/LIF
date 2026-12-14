"""quito las cuentas con rol 'usuario' (el registro publico ya no existe)

Revision ID: b3c9d2e7f1a4
Revises: a7b1e5c94d28
Create Date: 2026-12-14 12:00:00.000000

El login queda solo para administrador, periodista, delegado y demo. Las cuentas
con rol 'usuario' eran de prueba. Si alguna tiene filas que la referencian (noticias,
videos, partidos cerrados, etc.) la migracion se corta sin borrar nada.
"""
from alembic import op
import sqlalchemy as sa


revision = 'b3c9d2e7f1a4'
down_revision = 'a7b1e5c94d28'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    ids = [r[0] for r in bind.execute(sa.text("SELECT id_usuario FROM usuario WHERE rol = 'usuario'"))]
    if not ids:
        return

    # Toda tabla con una FK hacia usuario: si referencia a alguna de estas cuentas, abortamos.
    for tabla in insp.get_table_names():
        for fk in insp.get_foreign_keys(tabla):
            if fk.get("referred_table") != "usuario":
                continue
            for col in fk["constrained_columns"]:
                n = bind.execute(
                    sa.text(f'SELECT COUNT(*) FROM "{tabla}" WHERE "{col}" IN '
                            "(SELECT id_usuario FROM usuario WHERE rol = 'usuario')")
                ).scalar()
                if n:
                    raise RuntimeError(
                        f"No se borran las cuentas 'usuario': {n} fila(s) de {tabla}.{col} las referencian."
                    )

    bind.execute(sa.text("DELETE FROM usuario WHERE rol = 'usuario'"))


def downgrade():
    # Las cuentas borradas no se pueden restaurar (se respaldaron antes de migrar).
    pass
