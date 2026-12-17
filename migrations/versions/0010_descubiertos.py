"""0010_descubiertos: TAB-28 y TAB-29, el catálogo de descubiertos de la parte A (MIG-0010).

Parte A, cambio ``req-2026-0001-a-adquisicion`` (design.md §13.5; DEC-355; T77).

``upgrade``:

- Crea TAB-28 ``discovery_page`` (cada página de ofertas recibida por
  ``POST /v1/descubrimientos``, con lo que se respondió, para responder lo mismo a una
  repetición) y TAB-29 ``discovered_item`` (el catálogo de descubiertos: un producto por
  comercio, ``item_id`` y tienda, con el último precio, las veces que se vio, si pasó el filtro
  previo y, cuando ya tiene observación, su publicación de TAB-04 sin ``FOREIGN KEY``). Sin
  HTML, cookies ni IP.
- ``crawl_job.category``: la ``category`` de OIP de un ``TRACK`` por SerpApi (el Worker la pone
  en la observación).
- ``crawl_log``: ``crawl_job_id`` deja de ser obligatorio (solo el ``ALTO`` de la fuente externa
  de descubrimiento va sin trabajo, con ``access_mode`` = ``navegador``) y el catálogo de
  ``access_mode`` suma ``api`` y ``navegador``.
- ``acquisition_notice``: la clase ``DESCUBRIMIENTO_ALTO`` con su comercio y su motivo
  (``reason``).
- Permisos: ``oip_ingesta`` ``SELECT, INSERT, UPDATE`` en TAB-28 y TAB-29; ``oip_lector``
  ``SELECT`` en las dos (la lista "Descubiertos" del tablero). Nada más.

``downgrade``: quita esos permisos, borra los avisos ``DESCUBRIMIENTO_ALTO``, la bitácora sin
trabajo y los escalones nuevos de la bitácora (así se puede regresar cada ``CHECK``), regresa
las columnas y los catálogos de MIG-0009 y borra TAB-29 y TAB-28. Los mensajes ``OPERATIVO`` de
TAB-13 que ya llevaron un 🛑 se quedan (son de 0009).

**Copia congelada** de ``oip.persistencia.adquisicion.tablas`` (DEC-179): los catálogos van
escritos aquí y no se importan; ``tests/test_t77_migracion.py`` comprueba que coinciden.

Revision ID: 0010_descubiertos
Revises: 0009_adquisicion
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_descubiertos"
down_revision = "0009_adquisicion"
branch_labels = None
depends_on = None

#: TAB-28 y TAB-29, en el orden en que se crean.
TABLAS = ("discovery_page", "discovered_item")

CATEGORIAS = (
    "tools",
    "home_lighting",
    "home_kitchen",
    "electronics",
    "video_game_consoles",
    "video_games",
    "toys",
    "watches",
    "jewelry",
    "beauty",
)
MOTIVOS_ALTO = (
    "CAPTCHA",
    "ACCESO_NEGADO",
    "PAGINA_EN_BLANCO",
    "ERROR_DE_PAGINA",
    "TIENDA_DISTINTA",
    "OTRO",
)
MODOS_ANTES = ("api_feed", "http", "browser", "browser_stealth")
MODOS = ("api_feed", "api", "http", "browser", "browser_stealth", "navegador")
CLASES_ANTES = ("PAUSA", "WORKER_CAIDO", "IDENTIDAD")
CLASES = (*CLASES_ANTES, "DESCUBRIMIENTO_ALTO")

TIEMPO = sa.DateTime(timezone=True)


def _lista(valores: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def _no_vacio(tabla: str, columna: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"btrim({columna}) <> ''", name=op.f(f"ck_{tabla}_{columna}_no_vacio")
    )


def _catalogo(tabla: str, columna: str, valores: tuple[str, ...]) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"{columna} IN ({_lista(valores)})", name=op.f(f"ck_{tabla}_{columna}_catalogo")
    )


def _cambiar_check(tabla: str, nombre: str, texto: str) -> None:
    op.drop_constraint(op.f(f"ck_{tabla}_{nombre}"), tabla, type_="check")
    op.create_check_constraint(op.f(f"ck_{tabla}_{nombre}"), tabla, texto)


def _crear_tablas() -> None:
    op.create_table(
        "discovery_page",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("oip_category", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("nao", sa.Integer(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=False),
        sa.Column("seen_at", TIEMPO, nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("received_at", TIEMPO, nullable=False),
        sa.Column("accepted", sa.Integer(), nullable=False),
        sa.Column("new_items", sa.Integer(), nullable=False),
        sa.Column("to_track", sa.Integer(), nullable=False),
        sa.Column("rejected", postgresql.ARRAY(sa.Text()), nullable=False),
        _catalogo("discovery_page", "source", ("navegador", "api")),
        _catalogo("discovery_page", "oip_category", CATEGORIAS),
        _catalogo("discovery_page", "state", ("OK", "VACIA", "ALTO")),
        _catalogo("discovery_page", "reason", MOTIVOS_ALTO),
        sa.CheckConstraint("nao >= 0", name=op.f("ck_discovery_page_nao_no_negativo")),
        sa.CheckConstraint(
            "(state = 'ALTO') = (reason IS NOT NULL)",
            name=op.f("ck_discovery_page_motivo_solo_alto"),
        ),
        sa.CheckConstraint(
            "accepted >= 0 AND new_items >= 0 AND new_items <= accepted AND to_track >= 0"
            " AND to_track <= accepted",
            name=op.f("ck_discovery_page_cuentas_coherentes"),
        ),
        sa.CheckConstraint(
            "state = 'OK' OR accepted = 0", name=op.f("ck_discovery_page_productos_solo_ok")
        ),
        _no_vacio("discovery_page", "idempotency_key"),
        _no_vacio("discovery_page", "retailer"),
        _no_vacio("discovery_page", "category"),
        _no_vacio("discovery_page", "url"),
        _no_vacio("discovery_page", "store_code"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discovery_page")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_discovery_page_idempotency_key")),
    )
    op.create_index("ix_discovery_page_retailer_seen_at", "discovery_page", ["retailer", "seen_at"])
    op.create_table(
        "discovered_item",
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("price_was", sa.Numeric(12, 2), nullable=True),
        sa.Column("price_current", sa.Numeric(12, 2), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("oip_category", sa.Text(), nullable=True),
        sa.Column("passes_prefilter", sa.Boolean(), nullable=False),
        sa.Column("first_seen_at", TIEMPO, nullable=False),
        sa.Column("last_seen_at", TIEMPO, nullable=False),
        sa.Column("times_seen", sa.Integer(), nullable=False),
        sa.Column("last_page_id", sa.UUID(), nullable=False),
        sa.Column("listing_id", sa.UUID(), nullable=True),
        _catalogo("discovered_item", "oip_category", CATEGORIAS),
        sa.CheckConstraint(
            "item_id ~ '^[0-9]{9}$'", name=op.f("ck_discovered_item_item_id_9_digitos")
        ),
        sa.CheckConstraint("price_current > 0", name=op.f("ck_discovered_item_precio_positivo")),
        sa.CheckConstraint(
            "price_was IS NULL OR price_was > 0",
            name=op.f("ck_discovered_item_precio_anterior_positivo"),
        ),
        sa.CheckConstraint(
            "last_seen_at >= first_seen_at", name=op.f("ck_discovered_item_vista_ordenada")
        ),
        sa.CheckConstraint("times_seen >= 1", name=op.f("ck_discovered_item_vista_al_menos_una")),
        sa.CheckConstraint(
            "NOT passes_prefilter OR oip_category IS NOT NULL",
            name=op.f("ck_discovered_item_filtro_con_categoria"),
        ),
        _no_vacio("discovered_item", "retailer"),
        _no_vacio("discovered_item", "item_id"),
        _no_vacio("discovered_item", "store_code"),
        _no_vacio("discovered_item", "url"),
        _no_vacio("discovered_item", "model"),
        _no_vacio("discovered_item", "name"),
        _no_vacio("discovered_item", "category"),
        sa.ForeignKeyConstraint(
            ["last_page_id"],
            ["discovery_page.id"],
            name=op.f("fk_discovered_item_last_page_id_discovery_page"),
        ),
        sa.PrimaryKeyConstraint(
            "retailer", "item_id", "store_code", name=op.f("pk_discovered_item")
        ),
    )
    op.create_index("ix_discovered_item_url", "discovered_item", ["url"])


def _ampliar_tablas_de_0009() -> None:
    op.add_column("crawl_job", sa.Column("category", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_crawl_job_category_catalogo"), "crawl_job", f"category IN ({_lista(CATEGORIAS)})"
    )
    op.alter_column("crawl_log", "crawl_job_id", existing_type=sa.UUID(), nullable=True)
    _cambiar_check("crawl_log", "access_mode_catalogo", f"access_mode IN ({_lista(MODOS)})")
    op.create_check_constraint(
        op.f("ck_crawl_log_sin_trabajo_solo_navegador"),
        "crawl_log",
        "(crawl_job_id IS NULL) = (access_mode IS NOT DISTINCT FROM 'navegador')",
    )
    op.add_column("acquisition_notice", sa.Column("reason", sa.Text(), nullable=True))
    _cambiar_check("acquisition_notice", "kind_catalogo", f"kind IN ({_lista(CLASES)})")
    op.create_check_constraint(
        op.f("ck_acquisition_notice_reason_catalogo"),
        "acquisition_notice",
        f"reason IN ({_lista(MOTIVOS_ALTO)})",
    )
    op.drop_constraint(
        op.f("ck_acquisition_notice_comercio_solo_pausa"), "acquisition_notice", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_acquisition_notice_comercio_pausa_o_alto"),
        "acquisition_notice",
        "(kind IN ('PAUSA', 'DESCUBRIMIENTO_ALTO')) = (retailer IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_acquisition_notice_motivo_solo_alto"),
        "acquisition_notice",
        "(kind = 'DESCUBRIMIENTO_ALTO') = (reason IS NOT NULL)",
    )


def _regresar_tablas_de_0009() -> None:
    op.execute("DELETE FROM acquisition_notice WHERE kind = 'DESCUBRIMIENTO_ALTO'")
    op.drop_constraint(
        op.f("ck_acquisition_notice_motivo_solo_alto"), "acquisition_notice", type_="check"
    )
    op.drop_constraint(
        op.f("ck_acquisition_notice_comercio_pausa_o_alto"), "acquisition_notice", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_acquisition_notice_comercio_solo_pausa"),
        "acquisition_notice",
        "(kind = 'PAUSA') = (retailer IS NOT NULL)",
    )
    op.drop_constraint(
        op.f("ck_acquisition_notice_reason_catalogo"), "acquisition_notice", type_="check"
    )
    _cambiar_check("acquisition_notice", "kind_catalogo", f"kind IN ({_lista(CLASES_ANTES)})")
    op.drop_column("acquisition_notice", "reason")
    # La bitácora sin trabajo (los ALTO) y la de los escalones nuevos no caben en MIG-0009.
    modos = _lista(MODOS_ANTES)
    op.execute(f"DELETE FROM crawl_log WHERE crawl_job_id IS NULL OR access_mode NOT IN ({modos})")  # noqa: S608
    op.drop_constraint(op.f("ck_crawl_log_sin_trabajo_solo_navegador"), "crawl_log", type_="check")
    _cambiar_check("crawl_log", "access_mode_catalogo", f"access_mode IN ({_lista(MODOS_ANTES)})")
    op.alter_column("crawl_log", "crawl_job_id", existing_type=sa.UUID(), nullable=False)
    op.drop_constraint(op.f("ck_crawl_job_category_catalogo"), "crawl_job", type_="check")
    op.drop_column("crawl_job", "category")


def upgrade() -> None:
    _crear_tablas()
    _ampliar_tablas_de_0009()
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(TABLAS)} TO oip_ingesta")
    op.execute(f"GRANT SELECT ON {', '.join(TABLAS)} TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_lector")
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_ingesta")
    _regresar_tablas_de_0009()
    for tabla in reversed(TABLAS):
        op.drop_table(tabla)
