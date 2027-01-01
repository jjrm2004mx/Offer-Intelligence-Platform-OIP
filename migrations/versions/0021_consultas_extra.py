"""0021_consultas_extra: buscar para un cliente aunque se acabe el tope del día (MIG-0021;
DEC-389; T102).

``upgrade`` agrega ``extra`` a ``client_search`` (TAB-30: Jesús pidió usar consultas extra) y a
``crawl_job`` (TAB-21: ese ``REQUEST`` gasta del mes y no del tope del día). Lo anterior queda en
``false``. Los permisos de cada rol son por tabla y ya las cubren.

``downgrade`` quita las dos columnas; las búsquedas se quedan.

Revision ID: 0021_consultas_extra
Revises: 0020_descuento_decide
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021_consultas_extra"
down_revision = "0020_descuento_decide"
branch_labels = None
depends_on = None

TABLAS = ("client_search", "crawl_job")
CHECK = "ck_crawl_job_extra_solo_busqueda"


def upgrade() -> None:
    for tabla in TABLAS:
        op.add_column(
            tabla, sa.Column("extra", sa.Boolean(), nullable=False, server_default=sa.text("false"))
        )
    op.create_check_constraint(op.f(CHECK), "crawl_job", "NOT extra OR search_id IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), "crawl_job", type_="check")
    for tabla in reversed(TABLAS):
        op.drop_column(tabla, "extra")
