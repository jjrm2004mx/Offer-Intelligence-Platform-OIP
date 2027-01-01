"""Tablas de la parte A en SQLAlchemy Core (CMP-64; CTR-26; design.md §7).

TAB-21 ``crawl_job`` (cola), TAB-22 ``crawl_log`` (bitácora de consultas), TAB-23
``retailer_pause`` (pausas), TAB-24 ``acquisition_notice`` (avisos 🛑 pendientes), TAB-25
``worker_receipt`` (recibos del Worker) y TAB-26 ``worker_heartbeat`` (último latido aceptado y
último rechazado del Worker; lo pide ``latido`` de CTR-25 y no tenía tabla en design.md §7),
creadas por ``0009_adquisicion`` (MIG-0009). ``0010_descubiertos`` (MIG-0010; DEC-355, T77)
agrega TAB-28 ``discovery_page`` (páginas de ofertas recibidas) y TAB-29 ``discovered_item``
(catálogo de descubiertos), la ``category`` de OIP de un ``TRACK`` (``crawl_job.category``),
la bitácora sin trabajo del ``ALTO`` de la fuente externa (``crawl_log`` con ``access_mode`` =
``navegador``), el escalón ``api`` y el aviso ``DESCUBRIMIENTO_ALTO`` con su motivo.

Van en su **propio** ``MetaData``, como las de la parte C: los metadatos de B y C, sus copias
congeladas y sus pruebas no cambian. Este módulo es la **fuente** de los metadatos; la
migración guarda su copia congelada (DEC-179) y ``tests/test_migraciones.py`` comprueba que
coinciden.

Reglas:

- Sin llaves foráneas hacia TAB-01 a TAB-20 (``alert_id``, ``load_run_id`` son referencias
  sin ``FOREIGN KEY``): la parte A se baja sin tocar B ni C. Las únicas llaves foráneas son
  de TAB-22 y TAB-25 hacia TAB-21.
- Sin secuencias: los ``id`` los da quien llama (``UUID``).
- La bitácora **no** guarda HTML, cookies ni IP (design.md §10): no hay columna donde ponerlos.
  El latido tampoco guarda el nombre del equipo ni la IP: solo si se aceptó, la fase y cuándo.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)

from oip.adquisicion.tipos import (
    EstadoPagina,
    EstadoTrabajo,
    FuenteDescubrimiento,
    MotivoAlto,
    Resultado,
    TipoTrabajo,
)
from oip.catalogos import Categoria
from oip.configuracion import ModoAcceso
from oip.persistencia.adquisicion.protocolo import ClaseAvisoAdquisicion
from oip.persistencia.tablas import CONVENCION_NOMBRES, ID, MONTO, TEXTOS, TIEMPO, _en, _tabla

__all__ = [
    "CHECKS_0011",
    "COLUMNAS_0011",
    "MODOS_BITACORA",
    "TABLAS",
    "TABLAS_0010",
    "TABLAS_0019",
    "acquisition_notice",
    "crawl_job",
    "crawl_log",
    "discovered_item",
    "discovery_page",
    "metadata",
    "retailer_pause",
    "worker_heartbeat",
    "worker_receipt",
    "worker_report",
]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)

#: ``crawl_log.access_mode``: los escalones de ``ModoAcceso`` y ``navegador``, el de la fuente
#: externa de descubrimiento (solo en el ``ALTO``, sin trabajo; T77).
MODOS_BITACORA = (*(m.value for m in ModoAcceso), FuenteDescubrimiento.NAVEGADOR.value)

# --- TAB-21 crawl_job ------------------------------------------------------------------

crawl_job = _tabla(
    "crawl_job",
    Column("id", ID, primary_key=True),
    Column("retailer", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("priority", Integer, nullable=False),
    Column("target", Text, nullable=False),
    Column("store_code", Text),
    Column("state", Text, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("next_attempt_at", TIEMPO),
    Column("taken_at", TIEMPO),
    Column("deadline_at", TIEMPO),
    Column("created_at", TIEMPO, nullable=False),
    Column("category", Text),  # T77: la category de OIP de un TRACK por SerpApi
    # MIG-0011 (parte D, T73): la búsqueda de cliente (TAB-30, sin FOREIGN KEY: la parte D
    # se baja sin tocar la cola) y el GTIN o modelo que busca el REQUEST.
    Column("search_id", BigInteger),
    Column("query", Text),
    # MIG-0021 (DEC-389): se hace aunque se haya acabado el tope del día; gasta solo del mes.
    Column("extra", Boolean, nullable=False, server_default=text("false")),
    _en("kind", TipoTrabajo),
    _en("state", EstadoTrabajo),
    _en("category", Categoria),
    CheckConstraint("attempts >= 0", name="attempts_no_negativo"),
    CheckConstraint(
        f"(state = '{EstadoTrabajo.TOMADO.value}') = (taken_at IS NOT NULL)",
        name="tomado_con_instante",
    ),
    CheckConstraint("(taken_at IS NULL) = (deadline_at IS NULL)", name="plazo_con_toma"),
    CheckConstraint("deadline_at IS NULL OR deadline_at > taken_at", name="plazo_tras_toma"),
    CheckConstraint(
        f"state <> '{EstadoTrabajo.REINTENTO.value}' OR next_attempt_at IS NOT NULL",
        name="reintento_con_instante",
    ),
    CheckConstraint("(search_id IS NULL) = (query IS NULL)", name="busqueda_con_consulta"),
    CheckConstraint(
        f"search_id IS NULL OR kind = '{TipoTrabajo.REQUEST.value}'", name="busqueda_solo_request"
    ),
    CheckConstraint("NOT extra OR search_id IS NOT NULL", name="extra_solo_busqueda"),
    md=metadata,
)
Index(
    "ix_crawl_job_state_priority_next_attempt_at",
    crawl_job.c.state,
    crawl_job.c.priority,
    crawl_job.c.next_attempt_at,
)

# --- TAB-22 crawl_log ------------------------------------------------------------------

crawl_log = _tabla(
    "crawl_log",
    Column("id", ID, primary_key=True),
    Column("crawl_job_id", ID, ForeignKey("crawl_job.id")),
    Column("retailer", Text, nullable=False),
    Column("at", TIEMPO, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("duration_ms", Integer),
    Column("phase", SmallInteger, nullable=False),
    Column("access_mode", Text),
    Column("error_code", Text),
    _en("outcome", Resultado),
    _en("access_mode", MODOS_BITACORA),
    CheckConstraint("phase IN (1, 2)", name="phase_catalogo"),
    CheckConstraint("duration_ms >= 0", name="duration_ms_no_negativo"),
    # T77: solo el ALTO de la fuente externa de descubrimiento va sin trabajo.
    CheckConstraint(
        "(crawl_job_id IS NULL) = (access_mode IS NOT DISTINCT FROM 'navegador')",
        name="sin_trabajo_solo_navegador",
    ),
    md=metadata,
)
Index("ix_crawl_log_retailer_at", crawl_log.c.retailer, crawl_log.c.at)

# --- TAB-23 retailer_pause -------------------------------------------------------------

retailer_pause = _tabla(
    "retailer_pause",
    Column("retailer", Text, nullable=False),
    Column("started_at", TIEMPO, nullable=False),
    Column("until", TIEMPO),
    Column("step", SmallInteger, nullable=False),
    Column("blocked", Integer, nullable=False),
    Column("total", Integer, nullable=False),
    Column("authorized_at", TIEMPO),
    Column("authorized_by", Text),
    PrimaryKeyConstraint("retailer", "started_at"),
    CheckConstraint("step >= 1", name="step_desde_1"),
    CheckConstraint("blocked >= 0 AND total >= blocked", name="bloqueadas_de_total"),
    CheckConstraint("until IS NULL OR until > started_at", name="hasta_tras_inicio"),
    CheckConstraint(
        "authorized_at IS NULL OR authorized_at >= started_at", name="autorizada_tras_inicio"
    ),
    CheckConstraint(
        "(authorized_at IS NULL) = (authorized_by IS NULL)", name="autorizada_con_quien"
    ),
    md=metadata,
)

# --- TAB-24 acquisition_notice ---------------------------------------------------------

acquisition_notice = _tabla(
    "acquisition_notice",
    Column("id", ID, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("retailer", Text),
    Column("raised_at", TIEMPO, nullable=False),
    Column("step", SmallInteger),
    Column("until", TIEMPO),
    Column("blocked", Integer),
    Column("total", Integer),
    Column("alert_id", ID),
    Column("reason", Text),  # T77: el motivo de un DESCUBRIMIENTO_ALTO
    _en("kind", ClaseAvisoAdquisicion),
    _en("reason", MotivoAlto),
    CheckConstraint(
        f"(kind IN ('{ClaseAvisoAdquisicion.PAUSA.value}',"
        f" '{ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO.value}')) = (retailer IS NOT NULL)",
        name="comercio_pausa_o_alto",
    ),
    CheckConstraint(
        f"(kind = '{ClaseAvisoAdquisicion.DESCUBRIMIENTO_ALTO.value}') = (reason IS NOT NULL)",
        name="motivo_solo_alto",
    ),
    CheckConstraint(
        f"(kind = '{ClaseAvisoAdquisicion.PAUSA.value}')"
        " = (step IS NOT NULL AND blocked IS NOT NULL AND total IS NOT NULL)",
        name="datos_solo_pausa",
    ),
    CheckConstraint(
        f"until IS NULL OR kind = '{ClaseAvisoAdquisicion.PAUSA.value}'",
        name="hasta_solo_pausa",
    ),
    CheckConstraint("step >= 1", name="step_desde_1"),
    CheckConstraint("blocked >= 0 AND total >= blocked", name="bloqueadas_de_total"),
    md=metadata,
)
Index("ix_acquisition_notice_alert_id", acquisition_notice.c.alert_id)

# --- TAB-25 worker_receipt -------------------------------------------------------------

worker_receipt = _tabla(
    "worker_receipt",
    Column("crawl_job_id", ID, ForeignKey("crawl_job.id"), nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("received_at", TIEMPO, nullable=False),
    Column("load_run_id", ID),
    Column("rejected_reason", Text),
    PrimaryKeyConstraint("crawl_job_id", "idempotency_key"),
    md=metadata,
)

# --- TAB-26 worker_heartbeat -----------------------------------------------------------

worker_heartbeat = _tabla(
    "worker_heartbeat",
    Column("accepted", Boolean, primary_key=True),
    Column("phase", SmallInteger, nullable=False),
    Column("seen_at", TIEMPO, nullable=False),
    md=metadata,
)

# --- TAB-36 worker_report (T93) --------------------------------------------------------
# Lo último que dijo la PC de sus consultas y su horario (DEC-378): un solo renglón.

worker_report = _tabla(
    "worker_report",
    Column("id", SmallInteger, primary_key=True, autoincrement=False),
    Column("received_at", TIEMPO, nullable=False),
    Column("day", Date),
    Column("used_today", Integer, nullable=False),
    Column("used_month", Integer, nullable=False),
    Column("daily_cap", Integer),
    Column("client_reserve", Integer),
    Column("monthly_cap", Integer),
    Column("start_hour", SmallInteger),
    Column("end_hour", SmallInteger),
    CheckConstraint("id = 1", name="un_renglon"),
    CheckConstraint("used_today >= 0 AND used_month >= 0", name="usadas_no_negativas"),
    CheckConstraint(
        "(daily_cap IS NULL) = (client_reserve IS NULL)"
        " AND (daily_cap IS NULL) = (monthly_cap IS NULL)",
        name="topes_completos",
    ),
    CheckConstraint("(start_hour IS NULL) = (end_hour IS NULL)", name="horario_completo"),
    md=metadata,
)

# --- TAB-28 discovery_page (T77) ------------------------------------------------------

discovery_page = _tabla(
    "discovery_page",
    Column("id", ID, primary_key=True),
    Column("idempotency_key", Text, nullable=False),
    Column("retailer", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("category", Text, nullable=False),  # la clave de descubrimiento.toml del Worker
    Column("oip_category", Text),
    Column("url", Text, nullable=False),
    Column("nao", Integer, nullable=False),
    Column("store_code", Text, nullable=False),
    Column("seen_at", TIEMPO, nullable=False),
    Column("state", Text, nullable=False),
    Column("reason", Text),
    Column("received_at", TIEMPO, nullable=False),
    Column("accepted", Integer, nullable=False),
    Column("new_items", Integer, nullable=False),
    Column("to_track", Integer, nullable=False),
    Column("rejected", TEXTOS, nullable=False),  # "itemId|motivo"
    _en("source", FuenteDescubrimiento),
    _en("oip_category", Categoria),
    _en("state", EstadoPagina),
    _en("reason", MotivoAlto),
    CheckConstraint("nao >= 0", name="nao_no_negativo"),
    CheckConstraint(
        f"(state = '{EstadoPagina.ALTO.value}') = (reason IS NOT NULL)", name="motivo_solo_alto"
    ),
    CheckConstraint(
        "accepted >= 0 AND new_items >= 0 AND new_items <= accepted AND to_track >= 0"
        " AND to_track <= accepted",
        name="cuentas_coherentes",
    ),
    CheckConstraint(f"state = '{EstadoPagina.OK.value}' OR accepted = 0", name="productos_solo_ok"),
    UniqueConstraint("idempotency_key"),
    md=metadata,
)
Index("ix_discovery_page_retailer_seen_at", discovery_page.c.retailer, discovery_page.c.seen_at)

# --- TAB-29 discovered_item (T77) ------------------------------------------------------

discovered_item = _tabla(
    "discovered_item",
    Column("retailer", Text, nullable=False),
    Column("item_id", Text, nullable=False),
    Column("store_code", Text, nullable=False),
    Column("url", Text, nullable=False),  # la URL canónica (CTR-35 §1)
    Column("model", Text),
    Column("name", Text, nullable=False),
    Column("price_was", MONTO),
    Column("price_current", MONTO, nullable=False),
    Column("category", Text, nullable=False),
    Column("oip_category", Text),
    Column("passes_prefilter", Boolean, nullable=False),
    Column("first_seen_at", TIEMPO, nullable=False),
    Column("last_seen_at", TIEMPO, nullable=False),
    Column("times_seen", Integer, nullable=False),
    Column("last_page_id", ID, ForeignKey("discovery_page.id"), nullable=False),
    Column("listing_id", ID),  # TAB-04, sin FOREIGN KEY: la parte A se baja sin tocar B
    PrimaryKeyConstraint("retailer", "item_id", "store_code"),
    _en("oip_category", Categoria),
    CheckConstraint("item_id ~ '^[0-9]{5,15}$'", name="item_id_digitos"),
    CheckConstraint("price_current > 0", name="precio_positivo"),
    CheckConstraint("price_was IS NULL OR price_was > 0", name="precio_anterior_positivo"),
    CheckConstraint("last_seen_at >= first_seen_at", name="vista_ordenada"),
    CheckConstraint("times_seen >= 1", name="vista_al_menos_una"),
    md=metadata,
)
Index("ix_discovered_item_url", discovered_item.c.url)

#: TAB-21 a TAB-26 (MIG-0009), en el orden en que se crean.
TABLAS = (
    "crawl_job",
    "crawl_log",
    "retailer_pause",
    "acquisition_notice",
    "worker_receipt",
    "worker_heartbeat",
)
#: TAB-28 y TAB-29 (MIG-0010), en el orden en que se crean.
TABLAS_0019 = ("worker_report",)
TABLAS_0010 = ("discovery_page", "discovered_item")
#: Columnas y ``CHECK`` de TAB-21 que agrega ``0011_busqueda`` (parte D, T73).
COLUMNAS_0011 = ("search_id", "query")
CHECKS_0011 = (
    "ck_crawl_job_busqueda_con_consulta",
    "ck_crawl_job_busqueda_solo_request",
    "ck_crawl_job_query_no_vacio",
)
