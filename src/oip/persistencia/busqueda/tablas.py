"""Tablas de la parte D en SQLAlchemy Core (CMP-77; CTR-31; d-busqueda-articulo design.md §5).

TAB-30 ``client_search`` (una búsqueda de una solicitud de cliente) y TAB-31
``client_search_option`` (cada opción de su lista, el ``client_request_result`` de la
arquitectura §7), creadas por ``0011_busqueda`` (MIG-0011). La misma migración agrega
``search_id`` y ``query`` a TAB-21 ``crawl_job`` (están en ``oip.persistencia.adquisicion.tablas``).

Van en su **propio** ``MetaData``, como las de las partes A y C: los metadatos de B, C y A, sus
copias congeladas y sus pruebas no cambian. Este módulo es la **fuente**; la migración guarda su
copia congelada (DEC-179) y ``tests/test_t73_migracion.py`` comprueba que coinciden.

Reglas:

- Sin llaves foráneas hacia B ni A (``client_request_id``, ``config_version_id`` y
  ``crawl_job.search_id`` son referencias sin ``FOREIGN KEY``): la parte D se baja sin tocar
  las demás. La única llave foránea es de TAB-31 hacia TAB-30.
- ``id`` de TAB-30 es el **número** que se muestra (identidad de PostgreSQL; sin secuencia
  aparte que haya que dar a los roles).
- Sin el alias del cliente (REQ §10; R-20): TAB-30 guarda solo los 1 a 3 modelos o códigos
  (``items``) para el aviso 🔎, así ``oip_avisos`` no necesita leer ``client_request``.
- ``option_group`` es el ``group`` de design.md §5 (``group`` es palabra reservada de SQL).
- Montos ``NUMERIC(12,2)``; porcentajes ``NUMERIC`` sin escala (DEC-207).
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from oip.busqueda.modelos import EstadoComercio, MarcaOpcion, MotivoOpcion, Resultado
from oip.catalogos import (
    CalidadPrecio,
    Condicion,
    Confianza,
    EstadoDisponibilidad,
    ModoCompra,
)
from oip.entradas.capturas import Modalidad
from oip.persistencia.tablas import (
    CONVENCION_NOMBRES,
    ID,
    MONTO,
    SIN_REDONDEAR,
    TEXTOS,
    TIEMPO,
    _en,
    _objeto,
    _tabla,
    _todos_en,
)

__all__ = [
    "EstadoBusqueda",
    "GrupoGuardado",
    "TABLAS",
    "client_search",
    "client_search_option",
    "metadata",
]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)


class EstadoBusqueda(StrEnum):
    """``client_search.state`` (TAB-30; design.md §1)."""

    BUSCANDO = "BUSCANDO"
    PARCIAL = "PARCIAL"  # pasó la hora sin terminar: lista con lo que había y un 🛑
    LISTA = "LISTA"  # terminó: lista final y un 🔎


class GrupoGuardado(StrEnum):
    """``client_search_option.option_group`` (TAB-31): las dos filas de un par llevan ``PAR``."""

    DISPONIBLE = "DISPONIBLE"
    OTRA = "OTRA"
    PAR = "PAR"


_BUSCANDO = EstadoBusqueda.BUSCANDO.value
_LISTA = EstadoBusqueda.LISTA.value
_PARCIAL = EstadoBusqueda.PARCIAL.value

# --- TAB-30 client_search ----------------------------------------------------------------

client_search = _tabla(
    "client_search",
    Column("id", BigInteger, Identity(always=False), primary_key=True, autoincrement=True),
    Column("client_request_id", ID, nullable=False),  # TAB-09, sin FOREIGN KEY
    Column("config_version_id", BigInteger, nullable=False),  # TAB-01, sin FOREIGN KEY
    Column("items", TEXTOS, nullable=False),
    Column("state", Text, nullable=False),
    Column("started_at", TIEMPO, nullable=False),
    Column("planned_at", TIEMPO),
    Column("finished_at", TIEMPO),
    Column("late_notified_at", TIEMPO),
    Column("ready_notified_at", TIEMPO),
    Column("outcome", Text),
    Column("retailer_states", JSONB),
    Column("suggested_modality", Text),
    Column("tax_rate_pct", SIN_REDONDEAR),
    # MIG-0021 (DEC-389): Jesús pidió usar consultas extra si se acabaron las del día.
    Column("extra", Boolean, nullable=False, server_default=text("false")),
    _en("state", EstadoBusqueda),
    _en("outcome", Resultado),
    _en("suggested_modality", Modalidad),
    _objeto("retailer_states"),
    CheckConstraint("cardinality(items) BETWEEN 1 AND 3", name="items_de_1_a_3"),
    CheckConstraint("(planned_at IS NULL) = (retailer_states IS NULL)", name="plan_con_estados"),
    CheckConstraint("planned_at IS NULL OR planned_at >= started_at", name="plan_tras_inicio"),
    CheckConstraint(
        f"(state = '{_BUSCANDO}') = (finished_at IS NULL)", name="terminada_con_instante"
    ),
    CheckConstraint(f"(state = '{_BUSCANDO}') = (outcome IS NULL)", name="resultado_al_terminar"),
    CheckConstraint(f"(state = '{_BUSCANDO}') = (tax_rate_pct IS NULL)", name="tasa_al_terminar"),
    CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="fin_tras_inicio"),
    CheckConstraint(
        f"ready_notified_at IS NULL OR state = '{_LISTA}'", name="aviso_lista_solo_lista"
    ),
    CheckConstraint(
        f"late_notified_at IS NULL OR state IN ('{_PARCIAL}', '{_LISTA}')",
        name="aviso_tarde_al_terminar",
    ),
    md=metadata,
)
Index("ix_client_search_client_request_id", client_search.c.client_request_id)
Index("ix_client_search_state", client_search.c.state)

# --- TAB-31 client_search_option ---------------------------------------------------------

client_search_option = _tabla(
    "client_search_option",
    Column("search_id", BigInteger, ForeignKey("client_search.id"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("option_group", Text, nullable=False),
    Column("recommended", Boolean, nullable=False),
    Column("item", Text),
    Column("observation_ids", TEXTOS, nullable=False),  # UUID de TAB-05, como texto
    Column("retailer", Text, nullable=False),
    Column("chain", Text, nullable=False),
    Column("store_code", Text),
    Column("seller", Text, nullable=False),
    Column("condition", Text, nullable=False),
    Column("purchase_mode", Text, nullable=False),
    Column("price", MONTO, nullable=False),
    Column("shipping", MONTO, nullable=False),
    Column("pieces", Integer, nullable=False),
    Column("available_quantity", Integer),
    Column("total", MONTO, nullable=False),
    Column("tax_estimate", MONTO, nullable=False),
    Column("availability", Text, nullable=False),
    Column("confidence", Text),
    Column("price_quality", Text),
    Column("extracted_at", TIEMPO, nullable=False),
    Column("url", Text, nullable=False),
    Column("reason", Text),
    Column("marks", TEXTOS, nullable=False),
    Column("savings", MONTO),
    Column("savings_pct", SIN_REDONDEAR),
    Column("trip_cost", MONTO),
    Column("delivery_cost", MONTO),
    PrimaryKeyConstraint("search_id", "position"),
    _en("option_group", GrupoGuardado),
    _en("condition", Condicion),
    _en("purchase_mode", ModoCompra),
    _en("availability", EstadoDisponibilidad),
    _en("confidence", Confianza),
    _en("price_quality", CalidadPrecio),
    _en("reason", MotivoOpcion),
    _todos_en("marks", MarcaOpcion),
    CheckConstraint("position >= 1", name="position_desde_1"),
    CheckConstraint("pieces >= 1", name="pieces_positivas"),
    CheckConstraint("available_quantity IS NULL OR available_quantity >= 0", name="cantidad"),
    CheckConstraint("cardinality(observation_ids) BETWEEN 1 AND 2", name="observaciones_1_o_2"),
    CheckConstraint("price > 0 AND shipping >= 0 AND total > 0", name="montos_validos"),
    CheckConstraint("tax_estimate >= 0", name="impuesto_no_negativo"),
    CheckConstraint(
        "NOT recommended OR option_group = 'DISPONIBLE'", name="recomendada_disponible"
    ),
    CheckConstraint("(option_group = 'OTRA') = (reason IS NOT NULL)", name="motivo_solo_otra"),
    CheckConstraint(
        "(option_group = 'PAR') = (savings_pct IS NOT NULL)", name="porcentaje_solo_par"
    ),
    CheckConstraint(
        "(trip_cost IS NULL AND delivery_cost IS NULL) OR recommended",
        name="costos_aparte_en_la_recomendada",
    ),
    md=metadata,
)

#: TAB-30 y TAB-31 (MIG-0011), en el orden en que se crean.
TABLAS = ("client_search", "client_search_option")

#: Estados de un comercio guardados en ``retailer_states`` (comercio → código).
ESTADOS_COMERCIO = tuple(e.value for e in EstadoComercio)
