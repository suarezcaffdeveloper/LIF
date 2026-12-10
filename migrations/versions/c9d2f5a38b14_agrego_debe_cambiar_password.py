"""agrego debe_cambiar_password a usuario (cambio de contraseña obligatorio del periodista)

Revision ID: c9d2f5a38b14
Revises: b8c1e4f27a93
Create Date: 2026-12-10 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c9d2f5a38b14'
down_revision = 'b8c1e4f27a93'
branch_labels = None
depends_on = None


def upgrade():
    # Las cuentas que ya existen quedan en False: no se les fuerza nada retroactivamente.
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('debe_cambiar_password', sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade():
    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.drop_column('debe_cambiar_password')
