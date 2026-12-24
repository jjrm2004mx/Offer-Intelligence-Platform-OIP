"""0018_precios_locales: TAB-35, en cuánto se vende algo cerca, puesto en el tablero (MIG-0018;
DEC-374; T89).

``upgrade``:

- Crea ``local_price``: el estimado de Jesús y los anuncios que captura en el tablero.
- ``oip_config``, el único rol con el que escribe el tablero (MIG-0013), la lee, agrega renglones y
  solo puede cambiar las columnas que marcan algo como quitado o pendiente. En ``local_estimate`` y
  ``local_comparable`` (TAB-09) agrega lo que lee el motor y quita lo que se quitó; solo lee su
  ``id``.
- ``oip_ingesta`` la lee y anota cuándo volvió a calcular las ofertas.
- ``oip_lector`` la lee.

``downgrade`` quita los permisos y **borra la tabla**: se pierde quién puso y quitó cada precio. Los
precios vigentes se quedan en ``local_estimate`` y ``local_comparable`` y el motor los sigue usando.

**Copia congelada** de ``oip.persistencia.locales.tablas`` (DEC-179);
``tests/test_t89_venta_local.py`` comprueba que coinciden.

Revision ID: 0018_precios_locales
Revises: 0017_reanudar_comercio
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0018_precios_locales"
down_revision = "0017_reanudar_comercio"
branch_labels = None
depends_on = None

TABLAS = ("local_price",)
CAPTURAS = ("local_estimate", "local_comparable")
CONDICIONES = ("new", "open_box", "refurbished", "used", "for_parts")
MONEDAS = ("USD", "MXN")
QUITAR = ("removed_at", "removed_by", "recalculated_at")

ID = UUID(as_uuid=True)
TIEMPO = sa.DateTime(timezone=True)


def _ck(nombre: str, texto: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(texto, name=op.f(f"ck_local_price_{nombre}"))


def _en(columna: str, valores: tuple[str, ...]) -> sa.CheckConstraint:
    lista = ", ".join(f"'{v}'" for v in valores)
    return _ck(f"{columna}_catalogo", f"{columna} IN ({lista})")


def upgrade() -> None:
    op.create_table(
        "local_price",
        sa.Column("id", ID, nullable=False),
        sa.Column("product_id", ID, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("condition", sa.Text(), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("sold", sa.Boolean(), nullable=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("recorded_at", TIEMPO, nullable=False),
        sa.Column("recorded_by", sa.Text(), nullable=False),
        sa.Column("removed_at", TIEMPO, nullable=True),
        sa.Column("removed_by", sa.Text(), nullable=True),
        sa.Column("recalculated_at", TIEMPO, nullable=True),
        _en("kind", CAPTURAS),
        _en("condition", CONDICIONES),
        _en("currency", MONEDAS),
        _ck("price_positivo", "price > 0"),
        _ck("exchange_rate_positivo", "exchange_rate > 0"),
        _ck("tipo_de_cambio", "(currency = 'MXN') = (exchange_rate IS NOT NULL)"),
        _ck(
            "datos_del_anuncio",
            "(kind = 'local_comparable') = (city IS NOT NULL)"
            " AND (kind = 'local_comparable') = (sold IS NOT NULL)",
        ),
        _ck("quitado_por", "(removed_at IS NULL) = (removed_by IS NULL)"),
        _ck("city_no_vacio", "btrim(city) <> ''"),
        _ck("recorded_by_no_vacio", "btrim(recorded_by) <> ''"),
        _ck("removed_by_no_vacio", "btrim(removed_by) <> ''"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_local_price")),
    )
    op.create_index(op.f("ix_local_price_product_id"), "local_price", ["product_id"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ({', '.join(QUITAR)}) ON local_price TO oip_config")
    op.execute(f"GRANT SELECT (id), INSERT, DELETE ON {', '.join(CAPTURAS)} TO oip_config")
    op.execute("GRANT SELECT, UPDATE (recalculated_at) ON local_price TO oip_ingesta")
    op.execute("GRANT SELECT ON local_price TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT (id), INSERT, DELETE ON {', '.join(CAPTURAS)} FROM oip_config")  # noqa: S608
    op.drop_table("local_price")
