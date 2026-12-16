"""Tablas de la parte A en SQLAlchemy Core (CMP-64; CTR-26; design.md §7).

TAB-21 ``crawl_job`` (cola), TAB-22 ``crawl_log`` (bitácora de consultas), TAB-23
``retailer_pause`` (pausas), TAB-24 ``acquisition_notice`` (avisos 🛑 pendientes), TAB-25
``worker_receipt`` (recibos del Worker) y TAB-26 ``worker_heartbeat`` (último latido aceptado y
último rechazado del Worker; lo pide ``latido`` de CTR-25 y no tenía tabla en design.md §7),
creadas por ``0009_adquisicion`` (MIG-0009).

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
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
)

from oip.adquisicion.tipos import EstadoTrabajo, Resultado, TipoTrabajo
from oip.configuracion import ModoAcceso
from oip.persistencia.adquisicion.protocolo import ClaseAvisoAdquisicion
from oip.persistencia.tablas import CONVENCION_NOMBRES, ID, TIEMPO, _en, _tabla

__all__ = [
    "TABLAS",
    "acquisition_notice",
    "crawl_job",
    "crawl_log",
    "metadata",
    "retailer_pause",
    "worker_heartbeat",
    "worker_receipt",
]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)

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
    _en("kind", TipoTrabajo),
    _en("state", EstadoTrabajo),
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
    Column("crawl_job_id", ID, ForeignKey("crawl_job.id"), nullable=False),
    Column("retailer", Text, nullable=False),
    Column("at", TIEMPO, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("duration_ms", Integer),
    Column("phase", SmallInteger, nullable=False),
    Column("access_mode", Text),
    Column("error_code", Text),
    _en("outcome", Resultado),
    _en("access_mode", ModoAcceso),
    CheckConstraint("phase IN (1, 2)", name="phase_catalogo"),
    CheckConstraint("duration_ms >= 0", name="duration_ms_no_negativo"),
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
    _en("kind", ClaseAvisoAdquisicion),
    CheckConstraint(
        f"(kind = '{ClaseAvisoAdquisicion.PAUSA.value}') = (retailer IS NOT NULL)",
        name="comercio_solo_pausa",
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

#: TAB-21 a TAB-26, en el orden en que se crean.
TABLAS = (
    "crawl_job",
    "crawl_log",
    "retailer_pause",
    "acquisition_notice",
    "worker_receipt",
    "worker_heartbeat",
)
