"""0013_configuracion: TAB-32 y el rol ``oip_config``, los valores que Jesús cambia en el tablero
(MIG-0013; DEC-361, DEC-362; T79).

``upgrade``:

- Crea TAB-32 ``config_change``: quién cambió qué desde el tablero (la versión que se estaba
  viendo, el autor, la nota y, en un regreso, la versión a la que se volvió) y el avance de volver
  a calcular las ofertas con los valores nuevos. El contenido de cada versión sigue en
  ``config_version`` (TAB-01).
- Crea el rol ``oip_config`` (sin ``LOGIN``: se activa al instalar, runbook §1.19). Es el único que
  guarda desde el tablero: ``SELECT`` e ``INSERT`` en ``config_version`` y ``config_change``, y nada
  más. No puede borrar ni modificar una versión.
- ``oip_ingesta`` lee ``config_change`` y actualiza **solo** las columnas del avance.
- ``oip_lector`` lee ``config_change`` y ``worker_heartbeat`` (TAB-26): la pantalla Inicio dice
  cuándo se supo del Worker por última vez.

``downgrade``: quita esos permisos y borra TAB-32. Las versiones que se guardaron desde el tablero
se quedan en ``config_version``. El rol se queda, sin permisos, como los demás.

**Copia congelada** de ``oip.persistencia.configurable.tablas`` (DEC-179): los catálogos van
escritos aquí y no se importan; ``tests/test_t79_migracion.py`` comprueba que coinciden.

Revision ID: 0013_configuracion
Revises: 0012_lector_solicitudes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_configuracion"
down_revision = "0012_lector_solicitudes"
branch_labels = None
depends_on = None

TABLA = "config_change"
TIPOS = ("CAMBIO", "REGRESO")
MAX_NOTA = 500
#: Las únicas columnas que actualiza ``oip_ingesta``.
AVANCE = ("recalc_total", "recalc_done", "recalc_changed", "recalc_finished_at")
SECUENCIA = "config_version_id_seq"

TIEMPO = sa.DateTime(timezone=True)

SQL_CREAR_ROL = """DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oip_config') THEN
        CREATE ROLE oip_config NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
            NOBYPASSRLS CONNECTION LIMIT 2;
    ELSE
        ALTER ROLE oip_config CONNECTION LIMIT 2;
    END IF;
END
$$"""

SQL_CONECTAR = """DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO oip_config', current_database());
END
$$"""

SQL_DESCONECTAR = """DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM oip_config', current_database());
END
$$"""


def _ck(nombre: str, texto: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(texto, name=op.f(f"ck_{TABLA}_{nombre}"))


def _config_change() -> None:
    tipos = ", ".join(f"'{t}'" for t in TIPOS)
    op.create_table(
        TABLA,
        sa.Column("config_version_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("base_version_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("restored_version_id", sa.BigInteger(), nullable=True),
        sa.Column("author", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", TIEMPO, nullable=False),
        sa.Column("recalculates", sa.Boolean(), nullable=False),
        sa.Column("recalc_total", sa.Integer(), nullable=True),
        sa.Column("recalc_done", sa.Integer(), nullable=True),
        sa.Column("recalc_changed", sa.Integer(), nullable=True),
        sa.Column("recalc_finished_at", TIEMPO, nullable=True),
        _ck("kind_catalogo", f"kind IN ({tipos})"),
        _ck("note_tope", f"char_length(note) <= {MAX_NOTA}"),
        _ck("base_anterior", "base_version_id < config_version_id"),
        _ck("regreso_con_version", "(kind = 'REGRESO') = (restored_version_id IS NOT NULL)"),
        _ck(
            "avance_completo",
            "(recalc_total IS NULL) = (recalc_done IS NULL)"
            " AND (recalc_total IS NULL) = (recalc_changed IS NULL)",
        ),
        _ck(
            "avance_valido",
            "recalc_total IS NULL OR (recalculates AND recalc_changed >= 0"
            " AND recalc_changed <= recalc_done AND recalc_done <= recalc_total)",
        ),
        _ck("fin_con_todo_hecho", "recalc_finished_at IS NULL OR recalc_done = recalc_total"),
        _ck("author_no_vacio", "btrim(author) <> ''"),
        _ck("note_no_vacio", "btrim(note) <> ''"),
        sa.PrimaryKeyConstraint("config_version_id", name=op.f(f"pk_{TABLA}")),
    )


def upgrade() -> None:
    _config_change()
    op.execute(SQL_CREAR_ROL)
    op.execute("ALTER ROLE oip_config SET statement_timeout = '5s'")
    op.execute(SQL_CONECTAR)
    op.execute("GRANT USAGE ON SCHEMA public TO oip_config")
    op.execute(f"GRANT SELECT, INSERT ON config_version, {TABLA} TO oip_config")
    op.execute(f"GRANT USAGE ON SEQUENCE {SECUENCIA} TO oip_config")
    op.execute(f"GRANT SELECT, UPDATE ({', '.join(AVANCE)}) ON {TABLA} TO oip_ingesta")
    op.execute(f"GRANT SELECT ON {TABLA}, worker_heartbeat TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON {TABLA}, worker_heartbeat FROM oip_lector")  # noqa: S608
    op.execute(f"REVOKE ALL ON {TABLA} FROM oip_ingesta")
    op.execute(f"REVOKE ALL ON SEQUENCE {SECUENCIA} FROM oip_config")
    op.execute(f"REVOKE ALL ON config_version, {TABLA} FROM oip_config")
    op.execute("REVOKE USAGE ON SCHEMA public FROM oip_config")
    op.execute("ALTER ROLE oip_config RESET statement_timeout")
    op.execute(SQL_DESCONECTAR)
    op.drop_table(TABLA)
