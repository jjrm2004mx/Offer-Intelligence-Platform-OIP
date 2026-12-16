"""Tablas de avisos y viajes en SQLAlchemy Core (CMP-53; CTR-17; design.md §10).

TAB-13 a TAB-19 de la parte C, creadas por ``0007_avisos_y_viajes`` (MIG-0007), y TAB-20
(``bot_event``, la bitácora del bot), creada por ``0008_bitacora_bot`` (MIG-0008; T62). Van en su
**propio** ``MetaData`` (``metadata``), separado de ``oip.persistencia.tablas.metadata`` de la
parte B: los metadatos de B, su ``create_all``, sus copias congeladas y sus pruebas no cambian
(tasks.md T57). Usan la misma convención de nombres y los mismos tipos (``MONTO``, ``TIEMPO``,
``ID``, ``TEXTOS``) y ayudas (``_tabla``, ``_en``) que la parte B.

Este módulo es la **fuente** de los metadatos; la migración guarda su copia congelada (DEC-179)
y ``tests/test_migraciones.py`` comprueba que coinciden.

Reglas:

- Sin llaves foráneas hacia TAB-01 a TAB-12 (``evaluation_id``, ``product_id``, ``listing_id``
  y ``config_version_id`` son referencias sin ``FOREIGN KEY``): MIG-0007 no toca la parte B y
  la parte B se puede usar y bajar sin estas tablas (design.md, Migration Plan 4). Las llaves
  foráneas son solo entre TAB-13 a TAB-19.
- Sin secuencias: los ``id`` los da quien llama (``UUID``), así ``oip_avisos`` no necesita
  ``USAGE`` en ninguna secuencia.
- Códigos con ``CHECK`` contra sus enums; vacío = ausente en el texto libre.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)

from oip.avisos.bot import AccionBot, TipoActualizacion
from oip.avisos.decision import TipoDecision
from oip.catalogos import Confianza, EstadoDisponibilidad, Nivel, Zona
from oip.persistencia.avisos.protocolo import ClaseAviso, TipoAvisoDeTienda
from oip.persistencia.tablas import (
    CONVENCION_NOMBRES,
    ID,
    MONTO,
    SIN_REDONDEAR,
    TEXTOS,
    TIEMPO,
    _en,
    _lista,
    _tabla,
)
from oip.viajes.rutas import MotivoNoIr, Recomendacion

__all__ = [
    "TABLAS",
    "TABLAS_0008",
    "alert",
    "alert_attempt",
    "alert_decision",
    "availability_check",
    "bot_event",
    "metadata",
    "store_notice",
    "trip",
    "trip_state",
]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)

_CON_AVISO = (TipoDecision.INMEDIATO, TipoDecision.RESUMEN, TipoDecision.YA_NO_RECOMENDADO)

# --- TAB-13 alert ----------------------------------------------------------------------

alert = _tabla(
    "alert",
    Column("id", ID, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("decided_at", TIEMPO, nullable=False),
    Column("first_attempt_at", TIEMPO),
    Column("next_attempt_at", TIEMPO),
    Column("delivered_at", TIEMPO),
    Column("undelivered_at", TIEMPO),
    Column("attempts", Integer, nullable=False),
    Column("body", Text),
    Column("digest_slot", TIEMPO),
    UniqueConstraint("digest_slot"),
    _en("kind", ClaseAviso),
    CheckConstraint("attempts >= 0", name="attempts_no_negativo"),
    CheckConstraint(
        f"(kind = '{ClaseAviso.RESUMEN.value}') = (digest_slot IS NOT NULL)",
        name="digest_slot_solo_resumen",
    ),
    CheckConstraint(
        "delivered_at IS NULL OR undelivered_at IS NULL", name="entregado_o_no_entregado"
    ),
    CheckConstraint(
        "first_attempt_at IS NULL OR first_attempt_at >= decided_at",
        name="primer_intento_tras_decision",
    ),
    md=metadata,
)
Index("ix_alert_delivered_at", alert.c.delivered_at)
Index(
    "ix_alert_next_attempt_at",
    alert.c.next_attempt_at,
    postgresql_where=text("delivered_at IS NULL AND undelivered_at IS NULL"),
)

# --- TAB-14 alert_decision -------------------------------------------------------------

alert_decision = _tabla(
    "alert_decision",
    Column("evaluation_id", ID, primary_key=True),
    Column("product_id", ID, nullable=False),
    Column("chain", Text, nullable=False),
    Column("decided_at", TIEMPO, nullable=False),
    Column("decision", Text, nullable=False),
    Column("alert_level", Text),
    Column("price", MONTO, nullable=False),
    Column("alert_id", ID, ForeignKey("alert.id")),
    Column("accumulated", Boolean, nullable=False),
    _en("decision", TipoDecision),
    _en("alert_level", Nivel),
    CheckConstraint(
        f"alert_id IS NULL OR decision IN ({_lista(_CON_AVISO)})", name="aviso_solo_si_avisa"
    ),
    CheckConstraint(
        f"NOT accumulated OR decision = '{TipoDecision.INMEDIATO.value}'",
        name="acumulada_solo_inmediata",
    ),
    md=metadata,
)
Index(
    "ix_alert_decision_chain_product_id_decided_at",
    alert_decision.c.chain,
    alert_decision.c.product_id,
    alert_decision.c.decided_at,
)
Index("ix_alert_decision_alert_id", alert_decision.c.alert_id)

# --- TAB-16 trip (antes que TAB-15, que la referencia) -----------------------------------

trip = _tabla(
    "trip",
    Column("id", ID, primary_key=True),
    Column("computed_at", TIEMPO, nullable=False),
    Column("stores", TEXTOS, nullable=False),
    Column("zone", Text, nullable=False),
    Column("km", SIN_REDONDEAR, nullable=False),
    Column("hours", SIN_REDONDEAR, nullable=False),
    Column("cost", MONTO, nullable=False),
    Column("opportunities_profit", MONTO, nullable=False),
    Column("trip_profit", MONTO, nullable=False),
    Column("call", Boolean, nullable=False),
    Column("config_version_id", BigInteger, nullable=False),
    _en("zone", Zona),
    CheckConstraint("cardinality(stores) >= 1", name="con_tiendas"),
    CheckConstraint("km >= 0 AND hours >= 0", name="km_y_horas_no_negativos"),
    md=metadata,
)

# --- TAB-15 trip_state -----------------------------------------------------------------

trip_state = _tabla(
    "trip_state",
    Column("evaluation_id", ID, primary_key=True),
    Column("store_code", Text, nullable=False),
    Column("recommendation", Text, nullable=False),
    Column("reason", Text),
    Column("first_waiting_at", TIEMPO),
    Column("wait_until", TIEMPO),
    Column("trip_id", ID, ForeignKey("trip.id")),
    Column("confidence", Text),
    Column("unconfirmed", Boolean, nullable=False),
    Column("updated_at", TIEMPO, nullable=False),
    _en("recommendation", Recomendacion),
    _en("reason", MotivoNoIr),
    _en("confidence", Confianza),
    CheckConstraint(
        f"(recommendation = '{Recomendacion.NO_IR.value}') = (reason IS NOT NULL)",
        name="motivo_solo_no_ir",
    ),
    CheckConstraint(
        f"(recommendation = '{Recomendacion.IR.value}') = (trip_id IS NOT NULL)",
        name="viaje_solo_ir",
    ),
    CheckConstraint(
        f"(recommendation = '{Recomendacion.EN_ESPERA.value}') = (wait_until IS NOT NULL)",
        name="espera_solo_en_espera",
    ),
    md=metadata,
)

# --- TAB-17 alert_attempt --------------------------------------------------------------

alert_attempt = _tabla(
    "alert_attempt",
    Column("alert_id", ID, ForeignKey("alert.id"), nullable=False),
    Column("attempted_at", TIEMPO, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("error_code", Text),
    PrimaryKeyConstraint("alert_id", "attempted_at"),
    CheckConstraint("ok = (error_code IS NULL)", name="codigo_solo_si_falla"),
    md=metadata,
)

# --- TAB-18 availability_check ---------------------------------------------------------

availability_check = _tabla(
    "availability_check",
    Column("id", ID, primary_key=True),
    Column("store_code", Text, nullable=False),
    Column("listing_id", ID, nullable=False),
    Column("checked_at", TIEMPO, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("state", Text),
    Column("quantity", Integer),
    Column("error_code", Text),
    _en("state", EstadoDisponibilidad),
    CheckConstraint("quantity IS NULL OR quantity >= 0", name="quantity_no_negativa"),
    CheckConstraint(
        "(ok AND state IS NOT NULL AND error_code IS NULL)"
        " OR (NOT ok AND state IS NULL AND quantity IS NULL AND error_code IS NOT NULL)",
        name="exito_o_falla",
    ),
    md=metadata,
)
Index(
    "ix_availability_check_listing_id_checked_at",
    availability_check.c.listing_id,
    availability_check.c.checked_at,
)

# --- TAB-19 store_notice ---------------------------------------------------------------

store_notice = _tabla(
    "store_notice",
    Column("store_code", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("raised_at", TIEMPO, nullable=False),
    Column("cleared_at", TIEMPO),
    Column("alert_id", ID, ForeignKey("alert.id")),
    PrimaryKeyConstraint("store_code", "kind", "raised_at"),
    _en("kind", TipoAvisoDeTienda),
    CheckConstraint(
        "cleared_at IS NULL OR cleared_at >= raised_at", name="limpiado_tras_levantado"
    ),
    md=metadata,
)
#: Un solo aviso abierto (sin limpiar) por tienda y tipo.
Index(
    "ux_store_notice_abierto",
    store_notice.c.store_code,
    store_notice.c.kind,
    unique=True,
    postgresql_where=text("cleared_at IS NULL"),
)

#: En el orden en que se crean (las que referencian, después).
TABLAS = (
    "alert",
    "alert_decision",
    "trip",
    "trip_state",
    "alert_attempt",
    "availability_check",
    "store_notice",
)

# --- TAB-20 bot_event (MIG-0008; T62) --------------------------------------------------

#: Bitácora del bot (design.md §10 y §16 "Bot"): una fila por actualización de Telegram.
#: ``update_id`` es la clave (idempotencia tras un reinicio y ``offset`` inicial). Lo de otro
#: chat (``allowed`` falso) no lleva acción, tienda ni evaluación; ninguna fila lleva texto,
#: ``callback_data`` ni ``chat_id``.
bot_event = _tabla(
    "bot_event",
    Column("update_id", BigInteger, primary_key=True, autoincrement=False),
    Column("received_at", TIEMPO, nullable=False),
    Column("allowed", Boolean, nullable=False),
    Column("kind", Text, nullable=False),
    Column("action", Text),
    Column("store_code", Text),
    Column("evaluation_id", ID),
    _en("kind", TipoActualizacion),
    _en("action", AccionBot),
    CheckConstraint("update_id >= 0", name="update_id_no_negativo"),
    CheckConstraint(
        "allowed OR (action IS NULL AND store_code IS NULL AND evaluation_id IS NULL)",
        name="ajeno_sin_datos",
    ),
    CheckConstraint("action IS NULL OR kind = 'BOTON'", name="accion_solo_boton"),
    md=metadata,
)
Index("ix_bot_event_received_at", bot_event.c.received_at)

#: Lo que crea ``0008_bitacora_bot`` (MIG-0008).
TABLAS_0008 = ("bot_event",)
