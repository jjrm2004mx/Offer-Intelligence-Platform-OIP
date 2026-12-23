"""0015_descubiertos_comercios: TAB-29 acepta el ID de Target, Walmart y Best Buy (MIG-0015;
DEC-365; T81).

``upgrade`` cambia el ``CHECK`` de ``discovered_item.item_id``: de 9 dígitos (los de Home Depot) a
entre 5 y 15. Los 9 de Home Depot los sigue exigiendo la recepción (CTR-35 §1).

``downgrade`` borra los descubiertos cuyo ID no tiene 9 dígitos, que no caben en el ``CHECK``
anterior, y lo regresa.

Revision ID: 0015_descubiertos_comercios
Revises: 0014_solicitud_en_tablero
"""

from __future__ import annotations

from alembic import op

revision = "0015_descubiertos_comercios"
down_revision = "0014_solicitud_en_tablero"
branch_labels = None
depends_on = None

TABLA = "discovered_item"
ANTES = ("ck_discovered_item_item_id_9_digitos", "item_id ~ '^[0-9]{9}$'")
DESPUES = ("ck_discovered_item_item_id_digitos", "item_id ~ '^[0-9]{5,15}$'")


def _cambiar(viejo: tuple[str, str], nuevo: tuple[str, str]) -> None:
    op.drop_constraint(op.f(viejo[0]), TABLA, type_="check")
    op.create_check_constraint(op.f(nuevo[0]), TABLA, nuevo[1])


def upgrade() -> None:
    _cambiar(ANTES, DESPUES)


def downgrade() -> None:
    op.execute(f"DELETE FROM {TABLA} WHERE item_id !~ '^[0-9]{{9}}$'")  # noqa: S608
    _cambiar(DESPUES, ANTES)
