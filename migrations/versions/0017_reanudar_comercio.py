"""0017_reanudar_comercio: el tablero puede reanudar un comercio en pausa (MIG-0017; DEC-375; T90).

``upgrade`` da al rol ``oip_config``, el único con el que escribe el tablero (MIG-0013), lo mínimo
sobre ``retailer_pause`` (TAB-23): anotar quién autorizó y cuándo, y leer las columnas con que se
encuentra la pausa. No puede crear una pausa, borrarla ni cambiar cuándo empezó o termina.

``downgrade`` quita los permisos; lo ya autorizado se queda.

Revision ID: 0017_reanudar_comercio
Revises: 0016_compras
"""

from __future__ import annotations

from alembic import op

revision = "0017_reanudar_comercio"
down_revision = "0016_compras"
branch_labels = None
depends_on = None

LEE = ("retailer", "started_at", "until", "authorized_at")
ANOTA = ("authorized_at", "authorized_by")


def upgrade() -> None:
    op.execute(
        f"GRANT SELECT ({', '.join(LEE)}), UPDATE ({', '.join(ANOTA)})"
        " ON retailer_pause TO oip_config"
    )


def downgrade() -> None:
    op.execute(
        f"REVOKE SELECT ({', '.join(LEE)}), UPDATE ({', '.join(ANOTA)})"  # noqa: S608
        " ON retailer_pause FROM oip_config"
    )
