"""0016_compras: TAB-33 y TAB-34, lo que Jesús compró y vendió, registrado en el tablero (MIG-0016;
DEC-370; T85).

``upgrade``:

- Crea ``purchase`` (una compra, aunque no se haya vendido) y ``purchase_sale`` (cada venta de una
  compra).
- ``oip_config``, el único rol con el que escribe el tablero (MIG-0013), las lee, agrega renglones
  y solo puede cambiar las dos columnas que marcan algo como quitado. En ``opportunity_outcome``
  (TAB-09) agrega el resultado real de cada venta y quita el de una venta quitada; solo lee su
  ``id``.
- ``oip_lector`` las lee.

``downgrade`` quita los permisos y **borra las dos tablas**: se pierden las compras sin vender. Los
resultados reales de las ventas se quedan en ``opportunity_outcome`` y el motor los sigue usando.

**Copia congelada** de ``oip.persistencia.compras.tablas`` (DEC-179); ``tests/test_t85_compras.py``
comprueba que coinciden.

Revision ID: 0016_compras
Revises: 0015_descubiertos_comercios
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0016_compras"
down_revision = "0015_descubiertos_comercios"
branch_labels = None
depends_on = None

TABLAS = ("purchase", "purchase_sale")
CANALES = ("amazon", "local")
QUITAR = ("removed_at", "removed_by")

ID = UUID(as_uuid=True)
MONTO = sa.Numeric(12, 2)
TIEMPO = sa.DateTime(timezone=True)


def _ck(tabla: str, nombre: str, texto: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(texto, name=op.f(f"ck_{tabla}_{nombre}"))


def _registro(tabla: str) -> tuple[sa.schema.SchemaItem, ...]:
    return (
        sa.Column("recorded_at", TIEMPO, nullable=False),
        sa.Column("recorded_by", sa.Text(), nullable=False),
        sa.Column("removed_at", TIEMPO, nullable=True),
        sa.Column("removed_by", sa.Text(), nullable=True),
        _ck(tabla, "quitada_por", "(removed_at IS NULL) = (removed_by IS NULL)"),
        _ck(tabla, "recorded_by_no_vacio", "btrim(recorded_by) <> ''"),
        _ck(tabla, "removed_by_no_vacio", "btrim(removed_by) <> ''"),
        _ck(tabla, "units_positivas", "units >= 1"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{tabla}")),
    )


def _purchase() -> None:
    op.create_table(
        "purchase",
        sa.Column("id", ID, nullable=False),
        sa.Column("evaluation_id", ID, nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("total_paid", MONTO, nullable=False),
        sa.Column("purchased_on", sa.Date(), nullable=False),
        _ck("purchase", "total_paid_positivo", "total_paid > 0"),
        *_registro("purchase"),
    )


def _purchase_sale() -> None:
    canales = ", ".join(f"'{c}'" for c in CANALES)
    op.create_table(
        "purchase_sale",
        sa.Column("id", ID, nullable=False),
        sa.Column("purchase_id", ID, nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False),
        sa.Column("unit_price", MONTO, nullable=False),
        sa.Column("selling_costs", MONTO, nullable=False),
        sa.Column("sold_on", sa.Date(), nullable=False),
        _ck("purchase_sale", "channel_catalogo", f"channel IN ({canales})"),
        _ck("purchase_sale", "unit_price_positivo", "unit_price > 0"),
        _ck("purchase_sale", "selling_costs_no_negativos", "selling_costs >= 0"),
        *_registro("purchase_sale"),
        sa.ForeignKeyConstraint(
            ["purchase_id"], ["purchase.id"], name=op.f("fk_purchase_sale_purchase_id_purchase")
        ),
    )
    op.create_index(op.f("ix_purchase_sale_purchase_id"), "purchase_sale", ["purchase_id"])


def upgrade() -> None:
    _purchase()
    _purchase_sale()
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ({', '.join(QUITAR)}) ON {', '.join(TABLAS)} TO oip_config"
    )
    op.execute("GRANT SELECT (id), INSERT, DELETE ON opportunity_outcome TO oip_config")
    op.execute(f"GRANT SELECT ON {', '.join(TABLAS)} TO oip_lector")


def downgrade() -> None:
    op.execute("REVOKE SELECT (id), INSERT, DELETE ON opportunity_outcome FROM oip_config")
    op.drop_table("purchase_sale")
    op.drop_table("purchase")
