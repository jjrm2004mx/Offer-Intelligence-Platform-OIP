"""0009_adquisicion: TAB-21 a TAB-26, el rol ``oip_ingesta`` y la clase ``OPERATIVO`` (MIG-0009).

Parte A, cambio ``req-2026-0001-a-adquisicion`` (design.md §7, CTR-26; T65).

``upgrade``:

- Crea TAB-21 ``crawl_job`` (cola), TAB-22 ``crawl_log`` (bitácora, sin HTML, cookies ni IP),
  TAB-23 ``retailer_pause``, TAB-24 ``acquisition_notice`` (avisos 🛑), TAB-25
  ``worker_receipt`` y TAB-26 ``worker_heartbeat`` (último latido aceptado y rechazado, sin
  equipo ni IP), con sus ``CHECK``, llaves foráneas (solo de TAB-22 y TAB-25 hacia TAB-21) e
  índices.
- Amplía el catálogo de ``alert.kind`` (TAB-13) con ``OPERATIVO``: el mensaje 🛑 que manda
  ``oip-avisos`` por cada aviso de TAB-24 (guía §10.1). Es lo único que toca de TAB-01 a
  TAB-20: cambia el ``CHECK`` ``ck_alert_kind_catalogo`` y nada más.
- Crea el rol ``oip_ingesta`` ``NOLOGIN`` si no existe (``CONNECTION LIMIT 3``); si ya existe,
  solo le pone el límite: no toca su ``LOGIN`` ni su contraseña (los pone el runbook de T66 con
  un ``podman secret``). Le da ``CONNECT`` a la base, ``USAGE`` en ``public``, lo que necesita
  el cargador de la parte B (``SELECT`` en lo que lee la web más ``ingest_receipt``,
  ``store_visit`` y ``opportunity_outcome``; ``INSERT`` en las tablas que escribe una carga;
  ``UPDATE`` solo en ``load_run``) y ``SELECT, INSERT, UPDATE`` en TAB-21 a TAB-26. Nada sobre
  ``client_request`` ni ``config_version`` (escritura), ningún ``DELETE``.
- ``oip_avisos``: ``SELECT, UPDATE`` en TAB-24 (manda los 🛑 y los marca). ``oip_lector``:
  ``SELECT`` en TAB-21 a TAB-23 (para un bloque de tablero posterior).

``downgrade``: quita esos permisos, borra los mensajes ``OPERATIVO`` de TAB-13 con sus intentos
(TAB-17) para poder regresar el ``CHECK``, regresa el catálogo y borra TAB-26 a TAB-21. No borra
el rol (los roles son de todo el servidor).

**Copia congelada** de ``oip.persistencia.adquisicion.tablas`` (DEC-179): los catálogos van
escritos aquí y no se importan; ``tests/test_migraciones.py`` comprueba que coinciden.

Revision ID: 0009_adquisicion
Revises: 0008_bitacora_bot
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_adquisicion"
down_revision = "0008_bitacora_bot"
branch_labels = None
depends_on = None

#: TAB-21 a TAB-26, en el orden en que se crean.
TABLAS = (
    "crawl_job",
    "crawl_log",
    "retailer_pause",
    "acquisition_notice",
    "worker_receipt",
    "worker_heartbeat",
)
#: Lo que lee la web (CTR-15, copia de ``0006_rol_lector``) más lo que lee el cargador.
LECTURAS_CARGADOR = (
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
    "ingest_receipt",
    "store_visit",
    "opportunity_outcome",
)
#: Lo que escribe una carga de la parte B (``cargar`` y la evaluación al final).
ESCRITURAS_CARGADOR = (
    "load_run",
    "load_rejection",
    "product",
    "product_identifier",
    "listing",
    "price_observation",
    "availability_observation",
    "amazon_listing_observation",
    "ingest_receipt",
    "evaluation",
    "evaluation_channel",
)
#: Lo que lee ``oip_lector`` de la parte A.
LECTURAS_LECTOR = ("crawl_job", "crawl_log", "retailer_pause")

#: ``alert.kind`` antes (MIG-0007) y después de esta migración.
CLASES_AVISO_ANTES = ("INMEDIATO", "AGRUPADO", "RESUMEN", "TIENDA")
CLASES_AVISO = (*CLASES_AVISO_ANTES, "OPERATIVO")

TIEMPO = sa.DateTime(timezone=True)

SQL_CREAR_ROL = """DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oip_ingesta') THEN
        CREATE ROLE oip_ingesta NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
            NOBYPASSRLS CONNECTION LIMIT 3;
    ELSE
        ALTER ROLE oip_ingesta CONNECTION LIMIT 3;
    END IF;
END
$$"""

SQL_CONECTAR = """DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO oip_ingesta', current_database());
END
$$"""

SQL_DESCONECTAR = """DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM oip_ingesta', current_database());
END
$$"""


def _lista(valores: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def _no_vacio(tabla: str, columna: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"btrim({columna}) <> ''", name=op.f(f"ck_{tabla}_{columna}_no_vacio")
    )


def _crear_tablas() -> None:
    op.create_table(
        "crawl_job",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", TIEMPO, nullable=True),
        sa.Column("taken_at", TIEMPO, nullable=True),
        sa.Column("deadline_at", TIEMPO, nullable=True),
        sa.Column("created_at", TIEMPO, nullable=False),
        sa.CheckConstraint(
            "kind IN ('DISCOVER', 'TRACK', 'AMAZON', 'RECHECK', 'REQUEST')",
            name=op.f("ck_crawl_job_kind_catalogo"),
        ),
        sa.CheckConstraint(
            "state IN ('PENDIENTE', 'TOMADO', 'HECHO', 'REINTENTO', 'FALLIDO')",
            name=op.f("ck_crawl_job_state_catalogo"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_crawl_job_attempts_no_negativo")),
        sa.CheckConstraint(
            "(state = 'TOMADO') = (taken_at IS NOT NULL)",
            name=op.f("ck_crawl_job_tomado_con_instante"),
        ),
        sa.CheckConstraint(
            "(taken_at IS NULL) = (deadline_at IS NULL)", name=op.f("ck_crawl_job_plazo_con_toma")
        ),
        sa.CheckConstraint(
            "deadline_at IS NULL OR deadline_at > taken_at",
            name=op.f("ck_crawl_job_plazo_tras_toma"),
        ),
        sa.CheckConstraint(
            "state <> 'REINTENTO' OR next_attempt_at IS NOT NULL",
            name=op.f("ck_crawl_job_reintento_con_instante"),
        ),
        _no_vacio("crawl_job", "retailer"),
        _no_vacio("crawl_job", "target"),
        _no_vacio("crawl_job", "store_code"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_job")),
    )
    op.create_index(
        "ix_crawl_job_state_priority_next_attempt_at",
        "crawl_job",
        ["state", "priority", "next_attempt_at"],
    )
    op.create_table(
        "crawl_log",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("crawl_job_id", sa.UUID(), nullable=False),
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("at", TIEMPO, nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("phase", sa.SmallInteger(), nullable=False),
        sa.Column("access_mode", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('OK', 'ERROR', 'BLOQUEADA')", name=op.f("ck_crawl_log_outcome_catalogo")
        ),
        sa.CheckConstraint(
            "access_mode IN ('api_feed', 'http', 'browser', 'browser_stealth')",
            name=op.f("ck_crawl_log_access_mode_catalogo"),
        ),
        sa.CheckConstraint("phase IN (1, 2)", name=op.f("ck_crawl_log_phase_catalogo")),
        sa.CheckConstraint("duration_ms >= 0", name=op.f("ck_crawl_log_duration_ms_no_negativo")),
        _no_vacio("crawl_log", "retailer"),
        _no_vacio("crawl_log", "error_code"),
        sa.ForeignKeyConstraint(
            ["crawl_job_id"],
            ["crawl_job.id"],
            name=op.f("fk_crawl_log_crawl_job_id_crawl_job"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_log")),
    )
    op.create_index("ix_crawl_log_retailer_at", "crawl_log", ["retailer", "at"])
    op.create_table(
        "retailer_pause",
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("started_at", TIEMPO, nullable=False),
        sa.Column("until", TIEMPO, nullable=True),
        sa.Column("step", sa.SmallInteger(), nullable=False),
        sa.Column("blocked", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("authorized_at", TIEMPO, nullable=True),
        sa.Column("authorized_by", sa.Text(), nullable=True),
        sa.CheckConstraint("step >= 1", name=op.f("ck_retailer_pause_step_desde_1")),
        sa.CheckConstraint(
            "blocked >= 0 AND total >= blocked",
            name=op.f("ck_retailer_pause_bloqueadas_de_total"),
        ),
        sa.CheckConstraint(
            "until IS NULL OR until > started_at", name=op.f("ck_retailer_pause_hasta_tras_inicio")
        ),
        sa.CheckConstraint(
            "authorized_at IS NULL OR authorized_at >= started_at",
            name=op.f("ck_retailer_pause_autorizada_tras_inicio"),
        ),
        sa.CheckConstraint(
            "(authorized_at IS NULL) = (authorized_by IS NULL)",
            name=op.f("ck_retailer_pause_autorizada_con_quien"),
        ),
        _no_vacio("retailer_pause", "retailer"),
        _no_vacio("retailer_pause", "authorized_by"),
        sa.PrimaryKeyConstraint("retailer", "started_at", name=op.f("pk_retailer_pause")),
    )
    op.create_table(
        "acquisition_notice",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("retailer", sa.Text(), nullable=True),
        sa.Column("raised_at", TIEMPO, nullable=False),
        sa.Column("step", sa.SmallInteger(), nullable=True),
        sa.Column("until", TIEMPO, nullable=True),
        sa.Column("blocked", sa.Integer(), nullable=True),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("alert_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('PAUSA', 'WORKER_CAIDO', 'IDENTIDAD')",
            name=op.f("ck_acquisition_notice_kind_catalogo"),
        ),
        sa.CheckConstraint(
            "(kind = 'PAUSA') = (retailer IS NOT NULL)",
            name=op.f("ck_acquisition_notice_comercio_solo_pausa"),
        ),
        sa.CheckConstraint(
            "(kind = 'PAUSA') = (step IS NOT NULL AND blocked IS NOT NULL AND total IS NOT NULL)",
            name=op.f("ck_acquisition_notice_datos_solo_pausa"),
        ),
        sa.CheckConstraint(
            "until IS NULL OR kind = 'PAUSA'", name=op.f("ck_acquisition_notice_hasta_solo_pausa")
        ),
        sa.CheckConstraint("step >= 1", name=op.f("ck_acquisition_notice_step_desde_1")),
        sa.CheckConstraint(
            "blocked >= 0 AND total >= blocked",
            name=op.f("ck_acquisition_notice_bloqueadas_de_total"),
        ),
        _no_vacio("acquisition_notice", "retailer"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_acquisition_notice")),
    )
    op.create_index("ix_acquisition_notice_alert_id", "acquisition_notice", ["alert_id"])
    op.create_table(
        "worker_receipt",
        sa.Column("crawl_job_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("received_at", TIEMPO, nullable=False),
        sa.Column("load_run_id", sa.UUID(), nullable=True),
        sa.Column("rejected_reason", sa.Text(), nullable=True),
        _no_vacio("worker_receipt", "idempotency_key"),
        _no_vacio("worker_receipt", "rejected_reason"),
        sa.ForeignKeyConstraint(
            ["crawl_job_id"],
            ["crawl_job.id"],
            name=op.f("fk_worker_receipt_crawl_job_id_crawl_job"),
        ),
        sa.PrimaryKeyConstraint("crawl_job_id", "idempotency_key", name=op.f("pk_worker_receipt")),
    )
    op.create_table(
        "worker_heartbeat",
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("phase", sa.SmallInteger(), nullable=False),
        sa.Column("seen_at", TIEMPO, nullable=False),
        sa.PrimaryKeyConstraint("accepted", name=op.f("pk_worker_heartbeat")),
    )


def _catalogo_de_alert(clases: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_alert_kind_catalogo"), "alert", type_="check")
    op.create_check_constraint(
        op.f("ck_alert_kind_catalogo"), "alert", f"kind IN ({_lista(clases)})"
    )


def upgrade() -> None:
    _crear_tablas()
    _catalogo_de_alert(CLASES_AVISO)
    op.execute(SQL_CREAR_ROL)
    op.execute(SQL_CONECTAR)
    op.execute("GRANT USAGE ON SCHEMA public TO oip_ingesta")
    op.execute(f"GRANT SELECT ON {', '.join(LECTURAS_CARGADOR)} TO oip_ingesta")
    op.execute(f"GRANT INSERT ON {', '.join(ESCRITURAS_CARGADOR)} TO oip_ingesta")
    op.execute("GRANT UPDATE ON load_run TO oip_ingesta")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(TABLAS)} TO oip_ingesta")
    op.execute("GRANT SELECT, UPDATE ON acquisition_notice TO oip_avisos")
    op.execute(f"GRANT SELECT ON {', '.join(LECTURAS_LECTOR)} TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON {', '.join(LECTURAS_LECTOR)} FROM oip_lector")  # noqa: S608
    op.execute("REVOKE ALL ON acquisition_notice FROM oip_avisos")
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_ingesta")
    op.execute("REVOKE UPDATE ON load_run FROM oip_ingesta")
    op.execute(f"REVOKE INSERT ON {', '.join(ESCRITURAS_CARGADOR)} FROM oip_ingesta")
    op.execute(f"REVOKE SELECT ON {', '.join(LECTURAS_CARGADOR)} FROM oip_ingesta")  # noqa: S608
    op.execute("REVOKE USAGE ON SCHEMA public FROM oip_ingesta")
    op.execute(SQL_DESCONECTAR)
    op.execute(
        "DELETE FROM alert_attempt"
        " WHERE alert_id IN (SELECT id FROM alert WHERE kind = 'OPERATIVO')"
    )
    op.execute("DELETE FROM alert WHERE kind = 'OPERATIVO'")
    _catalogo_de_alert(CLASES_AVISO_ANTES)
    for tabla in reversed(TABLAS):
        op.drop_table(tabla)
