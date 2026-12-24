"""TAB-33 ``purchase`` y TAB-34 ``purchase_sale`` (CMP-102; DEC-370), creadas por MIG-0016.

Van en su **propio** ``MetaData``, como las de las partes A, C y D: las tablas de la parte B, sus
copias congeladas y sus pruebas no cambian. Este módulo es la **fuente**; la migración guarda su
copia congelada (DEC-179) y ``tests/test_t85_compras.py`` comprueba que coinciden.

- Una compra puede estar sin vender, que es lo que ``opportunity_outcome`` (TAB-09) no puede
  guardar: ahí la venta es obligatoria.
- Cada venta vigente tiene su ``opportunity_outcome`` con el **mismo id**: es lo que lee el motor
  (tope de primera compra y días de venta; RN-005, RN-017). Se escriben y se quitan juntas.
- Nada se edita ni se borra aquí: quitar deja quién y cuándo (``removed_at``, ``removed_by``).
- Sin notas ni datos del comprador (R-20).
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, Date, ForeignKey, Index, Integer, MetaData, Text

from oip.catalogos import Canal
from oip.persistencia.tablas import CONVENCION_NOMBRES, ID, MONTO, TIEMPO, _en, _tabla

__all__ = ["TABLAS", "metadata", "purchase", "purchase_sale"]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)


def _registro() -> tuple[Column, ...]:
    return (
        Column("recorded_at", TIEMPO, nullable=False),
        Column("recorded_by", Text, nullable=False),
        Column("removed_at", TIEMPO),
        Column("removed_by", Text),
    )


def _quitada() -> CheckConstraint:
    return CheckConstraint("(removed_at IS NULL) = (removed_by IS NULL)", name="quitada_por")


purchase = _tabla(
    "purchase",
    Column("id", ID, primary_key=True),
    Column("evaluation_id", ID, nullable=False),  # TAB-10, sin FOREIGN KEY
    Column("units", Integer, nullable=False),
    Column("total_paid", MONTO, nullable=False),
    Column("purchased_on", Date, nullable=False),
    *_registro(),
    CheckConstraint("units >= 1", name="units_positivas"),
    CheckConstraint("total_paid > 0", name="total_paid_positivo"),
    _quitada(),
    md=metadata,
)

purchase_sale = _tabla(
    "purchase_sale",
    Column("id", ID, primary_key=True),  # el mismo de su opportunity_outcome
    Column("purchase_id", ID, ForeignKey("purchase.id"), nullable=False),
    Column("channel", Text, nullable=False),
    Column("units", Integer, nullable=False),
    Column("unit_price", MONTO, nullable=False),
    Column("selling_costs", MONTO, nullable=False),
    Column("sold_on", Date, nullable=False),
    *_registro(),
    _en("channel", Canal),
    CheckConstraint("units >= 1", name="units_positivas"),
    CheckConstraint("unit_price > 0", name="unit_price_positivo"),
    CheckConstraint("selling_costs >= 0", name="selling_costs_no_negativos"),
    _quitada(),
    md=metadata,
)
Index("ix_purchase_sale_purchase_id", purchase_sale.c.purchase_id)

#: En el orden en que se crean.
TABLAS = ("purchase", "purchase_sale")
