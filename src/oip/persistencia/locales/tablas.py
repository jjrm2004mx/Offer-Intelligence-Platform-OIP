"""TAB-35 ``local_price`` (CMP-106; DEC-374), creada por MIG-0018.

Va en su **propio** ``MetaData``, como las de las partes A, C y D. Este módulo es la **fuente**; la
migración guarda su copia congelada (DEC-179) y ``tests/test_t89_venta_local.py`` comprueba que
coinciden.

- Cada precio vigente tiene su ``local_estimate`` o ``local_comparable`` (TAB-09) con el **mismo
  id**: es lo que lee el motor (RN-014, RN-016). Se escriben y se quitan juntos.
- Aquí nada se edita ni se borra: quitar deja quién y cuándo (``removed_at``, ``removed_by``).
- ``recalculated_at`` dice si las ofertas del artículo ya se volvieron a calcular con el último
  cambio de este precio; ``NULL`` es que falta.
- Del anuncio solo el precio, la ciudad, el estado y la fecha: ni quién vende ni su enlace (R-20).
"""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Column, Date, Index, MetaData, Text

from oip.catalogos import Condicion, TipoRegistro
from oip.entradas.capturas import Moneda
from oip.persistencia.tablas import (
    CONVENCION_NOMBRES,
    ID,
    MONTO,
    SIN_REDONDEAR,
    TIEMPO,
    _en,
    _tabla,
)

__all__ = ["ANUNCIO", "ESTIMADO", "TABLAS", "local_price", "metadata"]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)

ESTIMADO = TipoRegistro.LOCAL_ESTIMATE.value
ANUNCIO = TipoRegistro.LOCAL_COMPARABLE.value

local_price = _tabla(
    "local_price",
    Column("id", ID, primary_key=True),  # el mismo de su captura en TAB-09
    Column("product_id", ID, nullable=False),  # TAB-03, sin FOREIGN KEY
    Column("kind", Text, nullable=False),
    Column("condition", Text, nullable=False),
    Column("price", MONTO, nullable=False),
    Column("currency", Text, nullable=False),
    Column("exchange_rate", SIN_REDONDEAR),
    Column("city", Text),  # solo de un anuncio
    Column("sold", Boolean),  # solo de un anuncio
    Column("date", Date, nullable=False),
    Column("recorded_at", TIEMPO, nullable=False),
    Column("recorded_by", Text, nullable=False),
    Column("removed_at", TIEMPO),
    Column("removed_by", Text),
    Column("recalculated_at", TIEMPO),
    _en("kind", (ESTIMADO, ANUNCIO)),
    _en("condition", Condicion),
    _en("currency", Moneda),
    CheckConstraint("price > 0", name="price_positivo"),
    CheckConstraint("exchange_rate > 0", name="exchange_rate_positivo"),
    CheckConstraint("(currency = 'MXN') = (exchange_rate IS NOT NULL)", name="tipo_de_cambio"),
    CheckConstraint(
        f"(kind = '{ANUNCIO}') = (city IS NOT NULL) AND (kind = '{ANUNCIO}') = (sold IS NOT NULL)",
        name="datos_del_anuncio",
    ),
    CheckConstraint("(removed_at IS NULL) = (removed_by IS NULL)", name="quitado_por"),
    md=metadata,
)
Index("ix_local_price_product_id", local_price.c.product_id)

TABLAS = ("local_price",)
