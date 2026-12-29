"""0020_descuento_decide: el descuento decide, sin exigir categoría (MIG-0020; DEC-382; T97).

``upgrade`` quita el ``CHECK`` de ``discovered_item`` que pedía ``oip_category`` para pasar el
filtro previo y deja que ``oip_lector`` lea ``worker_receipt``: con él, Artículos distingue lo que
trajo la búsqueda de un cliente.

``downgrade`` marca como que no pasan los descubiertos sin ``oip_category``, que no caben en el
``CHECK`` anterior, y regresa los dos.

Revision ID: 0020_descuento_decide
Revises: 0019_reporte_worker
"""

from __future__ import annotations

from alembic import op

revision = "0020_descuento_decide"
down_revision = "0019_reporte_worker"
branch_labels = None
depends_on = None

TABLA = "discovered_item"
CHECK = "ck_discovered_item_filtro_con_categoria"


def upgrade() -> None:
    op.drop_constraint(op.f(CHECK), TABLA, type_="check")
    op.execute("GRANT SELECT ON worker_receipt TO oip_lector")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON worker_receipt FROM oip_lector")
    op.execute(
        "UPDATE discovered_item SET passes_prefilter = false"
        " WHERE passes_prefilter AND oip_category IS NULL"
    )
    op.create_check_constraint(
        op.f(CHECK), TABLA, "NOT passes_prefilter OR oip_category IS NOT NULL"
    )
