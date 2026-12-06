"""0006_rol_lector: rol de solo lectura ``oip_lector`` para el tablero y la API (MIG-0006).

Parte C (design.md CTR-15, §16, RNF-3): la web nunca se conecta como el dueño de la base.

``upgrade``:

- Crea el rol ``oip_lector`` ``NOLOGIN`` si no existe (``CONNECTION LIMIT 5``). Si ya existe,
  solo le pone el límite de conexiones: no toca su ``LOGIN`` ni su contraseña.
- ``default_transaction_read_only = on`` y ``statement_timeout = '5s'`` para el rol.
- Quita ``CONNECT`` y ``TEMPORARY`` de la base a ``PUBLIC`` y da ``CONNECT`` al dueño actual
  (``current_user``) y al lector. La base se nombra con ``current_database()``, nunca a mano.
- ``USAGE`` en el esquema ``public`` y ``SELECT`` solo en las 16 de CTR-15. Nada sobre
  ``ingest_receipt``, ``store_visit``, ``opportunity_outcome`` ni ``client_request``.
  TimescaleDB propaga el ``GRANT`` de una hypertable a sus chunks.

``downgrade``: quita al lector ``SELECT``, ``USAGE`` y ``CONNECT``, restablece sus dos ajustes y
devuelve ``CONNECT, TEMPORARY`` a ``PUBLIC``. **No borra el rol**: los roles son de todo el
servidor y otra base puede usarlo. Tampoco quita ``CONNECT`` al dueño.

``LOGIN`` y la contraseña **no** se ponen aquí: los pone el runbook (§1.12) leyendo el
``podman secret`` ``oip_lector_password``; así la contraseña no entra en la migración.

El puente de Metabase del Inc. 1 usa otra base (``oip_demo``) y su rol propio con su propio
``GRANT CONNECT`` (``demo/sql/reporting.sql``): esta migración no se lo quita.

Revision ID: 0006_rol_lector
Revises: 0005_tab12_por_observacion
"""

from __future__ import annotations

from alembic import op

revision = "0006_rol_lector"
down_revision = "0005_tab12_por_observacion"
branch_labels = None
depends_on = None

#: Tablas y vista que lee la web (CTR-15).
LECTURAS = (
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

_TABLAS = ", ".join(LECTURAS)

SQL_CREAR_ROL = """DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oip_lector') THEN
        CREATE ROLE oip_lector NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
            NOBYPASSRLS CONNECTION LIMIT 5;
    ELSE
        ALTER ROLE oip_lector CONNECTION LIMIT 5;
    END IF;
END
$$"""

SQL_ACCESO_A_LA_BASE = """DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO %I, oip_lector', current_database(), current_user
    );
END
$$"""

SQL_RETIRAR_ACCESO_A_LA_BASE = """DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM oip_lector', current_database());
    EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO PUBLIC', current_database());
END
$$"""


def upgrade() -> None:
    op.execute(SQL_CREAR_ROL)
    op.execute("ALTER ROLE oip_lector SET default_transaction_read_only = on")
    op.execute("ALTER ROLE oip_lector SET statement_timeout = '5s'")
    op.execute(SQL_ACCESO_A_LA_BASE)
    op.execute("GRANT USAGE ON SCHEMA public TO oip_lector")
    op.execute(f"GRANT SELECT ON {_TABLAS} TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON {_TABLAS} FROM oip_lector")  # noqa: S608
    op.execute("REVOKE USAGE ON SCHEMA public FROM oip_lector")
    op.execute("ALTER ROLE oip_lector RESET default_transaction_read_only")
    op.execute("ALTER ROLE oip_lector RESET statement_timeout")
    op.execute(SQL_RETIRAR_ACCESO_A_LA_BASE)
