"""0007_avisos_y_viajes: TAB-13 a TAB-19 y el rol ``oip_avisos`` (MIG-0007; CMP-53).

Parte C, cambio ``req-2026-0001-c-avisos-viajes`` (design.md §10, CTR-17 y CTR-21).

``upgrade``:

- Crea TAB-13 ``alert``, TAB-14 ``alert_decision``, TAB-16 ``trip``, TAB-15 ``trip_state``,
  TAB-17 ``alert_attempt``, TAB-18 ``availability_check`` y TAB-19 ``store_notice`` con sus
  ``CHECK``, únicos, llaves foráneas (solo entre ellas) e índices. No toca TAB-01 a TAB-12.
- Crea el rol ``oip_avisos`` ``NOLOGIN`` si no existe (``CONNECTION LIMIT 3``); si ya existe,
  solo le pone el límite: no toca su ``LOGIN`` ni su contraseña. Le da ``CONNECT`` a la base
  (nombrada con ``current_database()``), ``USAGE`` en ``public``, ``SELECT`` en lo que lee la
  web (las 16 de CTR-15) más ``store_visit`` y ``opportunity_outcome``, y ``SELECT, INSERT,
  UPDATE`` solo en TAB-13 a TAB-19. Nada sobre ``client_request`` ni ``ingest_receipt``, ningún
  ``DELETE`` y ninguna escritura en TAB-01 a TAB-12 (CTR-21).
- Da a ``oip_lector`` ``SELECT`` en TAB-13 a TAB-19 y, por decisión de Jesús del 2026-12-14,
  también en ``store_visit`` y ``opportunity_outcome`` (la web lee los resultados reales y las
  tiendas de T53). ``client_request`` e ``ingest_receipt`` le siguen prohibidas.

``REVOKE CONNECT, TEMPORARY … FROM PUBLIC`` ya lo hizo ``0006_rol_lector``.

``downgrade``: quita a ``oip_lector`` lo que le dio esta migración, quita a ``oip_avisos`` sus
permisos (tablas, esquema y base) y borra TAB-13 a TAB-19. **No borra el rol** (los roles son
de todo el servidor, como en ``0006_rol_lector``).

``LOGIN`` y la contraseña **no** se ponen aquí: los pone el runbook (T61) leyendo un ``podman
secret``; así la contraseña no entra en la migración.

**Copia congelada** de ``oip.persistencia.avisos.tablas`` al crear la migración (DEC-179): los
catálogos van escritos aquí y no se importan; ``tests/test_migraciones.py`` comprueba que esta
copia y el modelo coinciden.

Revision ID: 0007_avisos_y_viajes
Revises: 0006_rol_lector
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_avisos_y_viajes"
down_revision = "0006_rol_lector"
branch_labels = None
depends_on = None

#: Lo que lee la web (CTR-15, copia de ``0006_rol_lector``).
LECTURAS_WEB = (
    "config_version",
    "load_run",
    "load_rejection",
    "product",
    "product_identifier",
    "listing",
    "price_observation",
    "availability_observation",
    "amazon_listing_observation",
    "local_comparable",
    "local_estimate",
    "msrp_capture",
    "local_demand",
    "evaluation",
    "evaluation_channel",
    "open_opportunity",
)
#: Capturas de la parte B que leen ``oip_avisos`` y, desde esta migración, ``oip_lector``.
CAPTURAS = ("store_visit", "opportunity_outcome")
#: TAB-13 a TAB-19, en el orden en que se crean.
TABLAS = (
    "alert",
    "alert_decision",
    "trip",
    "trip_state",
    "alert_attempt",
    "availability_check",
    "store_notice",
)

_LECTURAS_AVISOS = ", ".join((*LECTURAS_WEB, *CAPTURAS))
_PROPIAS = ", ".join(TABLAS)
_LECTURAS_LECTOR = ", ".join((*TABLAS, *CAPTURAS))

TIEMPO = sa.DateTime(timezone=True)

SQL_CREAR_ROL = """DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oip_avisos') THEN
        CREATE ROLE oip_avisos NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
            NOBYPASSRLS CONNECTION LIMIT 3;
    ELSE
        ALTER ROLE oip_avisos CONNECTION LIMIT 3;
    END IF;
END
$$"""

SQL_CONECTAR = """DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO oip_avisos', current_database());
END
$$"""

SQL_DESCONECTAR = """DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM oip_avisos', current_database());
END
$$"""


def _crear_alert() -> None:
    op.create_table(
        "alert",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("decided_at", TIEMPO, nullable=False),
        sa.Column("first_attempt_at", TIEMPO, nullable=True),
        sa.Column("next_attempt_at", TIEMPO, nullable=True),
        sa.Column("delivered_at", TIEMPO, nullable=True),
        sa.Column("undelivered_at", TIEMPO, nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("digest_slot", TIEMPO, nullable=True),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_alert_attempts_no_negativo")),
        sa.CheckConstraint("btrim(body) <> ''", name=op.f("ck_alert_body_no_vacio")),
        sa.CheckConstraint(
            "(kind = 'RESUMEN') = (digest_slot IS NOT NULL)",
            name=op.f("ck_alert_digest_slot_solo_resumen"),
        ),
        sa.CheckConstraint(
            "delivered_at IS NULL OR undelivered_at IS NULL",
            name=op.f("ck_alert_entregado_o_no_entregado"),
        ),
        sa.CheckConstraint(
            "kind IN ('INMEDIATO', 'AGRUPADO', 'RESUMEN', 'TIENDA')",
            name=op.f("ck_alert_kind_catalogo"),
        ),
        sa.CheckConstraint(
            "first_attempt_at IS NULL OR first_attempt_at >= decided_at",
            name=op.f("ck_alert_primer_intento_tras_decision"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert")),
        sa.UniqueConstraint("digest_slot", name=op.f("uq_alert_digest_slot")),
    )
    op.create_index("ix_alert_delivered_at", "alert", ["delivered_at"])
    op.create_index(
        "ix_alert_next_attempt_at",
        "alert",
        ["next_attempt_at"],
        postgresql_where=sa.text("delivered_at IS NULL AND undelivered_at IS NULL"),
    )


def _crear_alert_decision() -> None:
    op.create_table(
        "alert_decision",
        sa.Column("evaluation_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("chain", sa.Text(), nullable=False),
        sa.Column("decided_at", TIEMPO, nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("alert_level", sa.Text(), nullable=True),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("alert_id", sa.UUID(), nullable=True),
        sa.Column("accumulated", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "NOT accumulated OR decision = 'INMEDIATO'",
            name=op.f("ck_alert_decision_acumulada_solo_inmediata"),
        ),
        sa.CheckConstraint(
            "alert_level IN ('COMPRAR_YA', 'MUY_RECOMENDABLE', 'RECOMENDABLE', 'VIGILAR')",
            name=op.f("ck_alert_decision_alert_level_catalogo"),
        ),
        sa.CheckConstraint(
            "alert_id IS NULL OR decision IN ('INMEDIATO', 'RESUMEN', 'YA_NO_RECOMENDADO')",
            name=op.f("ck_alert_decision_aviso_solo_si_avisa"),
        ),
        sa.CheckConstraint("btrim(chain) <> ''", name=op.f("ck_alert_decision_chain_no_vacio")),
        sa.CheckConstraint(
            "decision IN ('YA_NO_RECOMENDADO', 'SOLO_TABLERO', 'NO_AVISA_DISPONIBILIDAD',"
            " 'EN_ESPERA', 'NO_IR', 'REPETIDO', 'INMEDIATO', 'RESUMEN')",
            name=op.f("ck_alert_decision_decision_catalogo"),
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["alert.id"], name=op.f("fk_alert_decision_alert_id_alert")
        ),
        sa.PrimaryKeyConstraint("evaluation_id", name=op.f("pk_alert_decision")),
    )
    op.create_index(
        "ix_alert_decision_chain_product_id_decided_at",
        "alert_decision",
        ["chain", "product_id", "decided_at"],
    )
    op.create_index("ix_alert_decision_alert_id", "alert_decision", ["alert_id"])


def _crear_trip() -> None:
    op.create_table(
        "trip",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("computed_at", TIEMPO, nullable=False),
        sa.Column("stores", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("zone", sa.Text(), nullable=False),
        sa.Column("km", sa.Numeric(), nullable=False),
        sa.Column("hours", sa.Numeric(), nullable=False),
        sa.Column("cost", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("opportunities_profit", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("trip_profit", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("call", sa.Boolean(), nullable=False),
        sa.Column("config_version_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("cardinality(stores) >= 1", name=op.f("ck_trip_con_tiendas")),
        sa.CheckConstraint("km >= 0 AND hours >= 0", name=op.f("ck_trip_km_y_horas_no_negativos")),
        sa.CheckConstraint(
            "zone IN ('ZONA_1', 'ZONA_2', 'LEJOS')", name=op.f("ck_trip_zone_catalogo")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trip")),
    )


def _crear_trip_state() -> None:
    op.create_table(
        "trip_state",
        sa.Column("evaluation_id", sa.UUID(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=False),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("first_waiting_at", TIEMPO, nullable=True),
        sa.Column("wait_until", TIEMPO, nullable=True),
        sa.Column("trip_id", sa.UUID(), nullable=True),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column("unconfirmed", sa.Boolean(), nullable=False),
        sa.Column("updated_at", TIEMPO, nullable=False),
        sa.CheckConstraint(
            "confidence IN ('ALTA', 'MEDIA', 'BAJA')",
            name=op.f("ck_trip_state_confidence_catalogo"),
        ),
        sa.CheckConstraint(
            "(recommendation = 'EN_ESPERA') = (wait_until IS NOT NULL)",
            name=op.f("ck_trip_state_espera_solo_en_espera"),
        ),
        sa.CheckConstraint(
            "(recommendation = 'NO_IR') = (reason IS NOT NULL)",
            name=op.f("ck_trip_state_motivo_solo_no_ir"),
        ),
        sa.CheckConstraint(
            "reason IN ('SIN_DISTANCIA', 'CONFIANZA_BAJA', 'ESPERA_VENCIDA')",
            name=op.f("ck_trip_state_reason_catalogo"),
        ),
        sa.CheckConstraint(
            "recommendation IN ('IR', 'EN_ESPERA', 'NO_IR')",
            name=op.f("ck_trip_state_recommendation_catalogo"),
        ),
        sa.CheckConstraint(
            "btrim(store_code) <> ''", name=op.f("ck_trip_state_store_code_no_vacio")
        ),
        sa.CheckConstraint(
            "(recommendation = 'IR') = (trip_id IS NOT NULL)",
            name=op.f("ck_trip_state_viaje_solo_ir"),
        ),
        sa.ForeignKeyConstraint(["trip_id"], ["trip.id"], name=op.f("fk_trip_state_trip_id_trip")),
        sa.PrimaryKeyConstraint("evaluation_id", name=op.f("pk_trip_state")),
    )


def _crear_alert_attempt() -> None:
    op.create_table(
        "alert_attempt",
        sa.Column("alert_id", sa.UUID(), nullable=False),
        sa.Column("attempted_at", TIEMPO, nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "ok = (error_code IS NULL)", name=op.f("ck_alert_attempt_codigo_solo_si_falla")
        ),
        sa.CheckConstraint(
            "btrim(error_code) <> ''", name=op.f("ck_alert_attempt_error_code_no_vacio")
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["alert.id"], name=op.f("fk_alert_attempt_alert_id_alert")
        ),
        sa.PrimaryKeyConstraint("alert_id", "attempted_at", name=op.f("pk_alert_attempt")),
    )


def _crear_availability_check() -> None:
    op.create_table(
        "availability_check",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=False),
        sa.Column("listing_id", sa.UUID(), nullable=False),
        sa.Column("checked_at", TIEMPO, nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "btrim(error_code) <> ''", name=op.f("ck_availability_check_error_code_no_vacio")
        ),
        sa.CheckConstraint(
            "(ok AND state IS NOT NULL AND error_code IS NULL)"
            " OR (NOT ok AND state IS NULL AND quantity IS NULL AND error_code IS NOT NULL)",
            name=op.f("ck_availability_check_exito_o_falla"),
        ),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity >= 0",
            name=op.f("ck_availability_check_quantity_no_negativa"),
        ),
        sa.CheckConstraint(
            "state IN ('in_stock_confirmed', 'in_stock', 'limited_stock', 'unconfirmed',"
            " 'out_of_stock', 'listed')",
            name=op.f("ck_availability_check_state_catalogo"),
        ),
        sa.CheckConstraint(
            "btrim(store_code) <> ''", name=op.f("ck_availability_check_store_code_no_vacio")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_availability_check")),
    )
    op.create_index(
        "ix_availability_check_listing_id_checked_at",
        "availability_check",
        ["listing_id", "checked_at"],
    )


def _crear_store_notice() -> None:
    op.create_table(
        "store_notice",
        sa.Column("store_code", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("raised_at", TIEMPO, nullable=False),
        sa.Column("cleared_at", TIEMPO, nullable=True),
        sa.Column("alert_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('PRECIOS_DISTINTOS', 'SIN_DISTANCIA')",
            name=op.f("ck_store_notice_kind_catalogo"),
        ),
        sa.CheckConstraint(
            "cleared_at IS NULL OR cleared_at >= raised_at",
            name=op.f("ck_store_notice_limpiado_tras_levantado"),
        ),
        sa.CheckConstraint(
            "btrim(store_code) <> ''", name=op.f("ck_store_notice_store_code_no_vacio")
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["alert.id"], name=op.f("fk_store_notice_alert_id_alert")
        ),
        sa.PrimaryKeyConstraint("store_code", "kind", "raised_at", name=op.f("pk_store_notice")),
    )
    op.create_index(
        "ux_store_notice_abierto",
        "store_notice",
        ["store_code", "kind"],
        unique=True,
        postgresql_where=sa.text("cleared_at IS NULL"),
    )


CREAR = (
    _crear_alert,
    _crear_alert_decision,
    _crear_trip,
    _crear_trip_state,
    _crear_alert_attempt,
    _crear_availability_check,
    _crear_store_notice,
)


def upgrade() -> None:
    for crear in CREAR:
        crear()
    op.execute(SQL_CREAR_ROL)
    op.execute(SQL_CONECTAR)
    op.execute("GRANT USAGE ON SCHEMA public TO oip_avisos")
    op.execute(f"GRANT SELECT ON {_LECTURAS_AVISOS} TO oip_avisos")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {_PROPIAS} TO oip_avisos")
    op.execute(f"GRANT SELECT ON {_LECTURAS_LECTOR} TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON {_LECTURAS_LECTOR} FROM oip_lector")  # noqa: S608
    op.execute(f"REVOKE ALL ON {_PROPIAS} FROM oip_avisos")
    op.execute(f"REVOKE SELECT ON {_LECTURAS_AVISOS} FROM oip_avisos")  # noqa: S608
    op.execute("REVOKE USAGE ON SCHEMA public FROM oip_avisos")
    op.execute(SQL_DESCONECTAR)
    for tabla in reversed(TABLAS):
        op.drop_table(tabla)
