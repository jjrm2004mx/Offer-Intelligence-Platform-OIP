"""0011_busqueda: TAB-30 y TAB-31, la búsqueda por artículo de la parte D (MIG-0011).

Parte D, cambio ``req-2026-0001-d-busqueda-articulo`` (design.md §5; DEC-350, DEC-351; T73).
Renumerada: MIG-0010 y TAB-26 a TAB-29 ya las usó la parte A (T65, T77).

``upgrade``:

- Crea TAB-30 ``client_search`` (una búsqueda de una solicitud de cliente: estado, plan por
  comercio, resultado y cuándo se avisó; ``id`` es el número que se muestra, una identidad) y
  TAB-31 ``client_search_option`` (cada opción de su lista). Sin el alias del cliente: TAB-30
  guarda solo los modelos o códigos (``items``) para el aviso 🔎.
- ``crawl_job.search_id`` y ``crawl_job.query``: la búsqueda de un ``REQUEST`` y el GTIN o
  modelo que busca (los dos o ninguno; solo en ``REQUEST``). Sin ``FOREIGN KEY`` hacia TAB-30:
  la parte D se baja sin tocar la cola.
- Permisos: ``oip_ingesta`` ``SELECT, INSERT, UPDATE`` en TAB-30, también ``DELETE`` en TAB-31
  (la lista se vuelve a armar) y ``SELECT`` en ``client_request`` **sin** ``client_alias``;
  ``oip_avisos`` ``SELECT`` en TAB-30 y TAB-31 y ``UPDATE`` solo de ``late_notified_at`` y
  ``ready_notified_at``; ``oip_lector`` ``SELECT`` en las dos (Solicitudes del tablero, T74).

``downgrade``: quita esos permisos, borra los ``REQUEST`` de una búsqueda con su bitácora y sus
recibos (no caben sin ``search_id``), quita las columnas de TAB-21 y borra TAB-31 y TAB-30. Los
mensajes ``OPERATIVO`` de TAB-13 que ya llevaron un 🔎 o un 🛑 se quedan (son de 0009).

**Copia congelada** de ``oip.persistencia.busqueda.tablas`` (DEC-179): los catálogos van
escritos aquí y no se importan; ``tests/test_t73_migracion.py`` comprueba que coinciden.

Revision ID: 0011_busqueda
Revises: 0010_descubiertos
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_busqueda"
down_revision = "0010_descubiertos"
branch_labels = None
depends_on = None

#: TAB-30 y TAB-31, en el orden en que se crean.
TABLAS = ("client_search", "client_search_option")

ESTADOS = ("BUSCANDO", "PARCIAL", "LISTA")
RESULTADOS = ("CON_OPCIONES", "SIN_DISPONIBLES", "SIN_RESULTADOS")
MODALIDADES = ("link_only", "buy_and_deliver")
GRUPOS = ("DISPONIBLE", "OTRA", "PAR")
CONDICIONES = ("new", "open_box", "refurbished", "used", "for_parts")
MODOS_COMPRA = ("envio", "recoleccion", "tienda", "particular")
DISPONIBILIDADES = (
    "in_stock_confirmed",
    "in_stock",
    "limited_stock",
    "unconfirmed",
    "out_of_stock",
    "listed",
)
CONFIANZAS = ("ALTA", "MEDIA", "BAJA")
CALIDADES = (
    "DESCUENTO_CUESTIONABLE",
    "OFERTA_EXCEPCIONAL",
    "BUENA_OFERTA",
    "PRECIO_COMPETITIVO",
    "PRECIO_NORMAL",
    "NO_APLICA",
)
MOTIVOS = (
    "ESTADO_NO_ACEPTADO",
    "SOLO_POR_NOMBRE",
    "VENDEDOR_EXTERNO",
    "CUENTA_ESPECIAL",
    "MEMBRESIA",
    "NO_DISPONIBLE",
    "CONFIANZA_BAJA",
    "PIEZAS_INSUFICIENTES",
)
MARCAS = ("CONFIRMAR_PIEZAS", "CONFIRMAR_MODELO")
#: Columnas de ``client_request`` que lee ``oip_ingesta``: todas menos ``client_alias``.
SOLICITUD_SIN_ALIAS = (
    "id",
    "load_run_id",
    "idempotency_key",
    "captured_at",
    "items",
    "quantity",
    "accepted_conditions",
    "modality",
    "postal_code",
    "date",
)

TIEMPO = sa.DateTime(timezone=True)
MONTO = sa.Numeric(12, 2)
TEXTOS = postgresql.ARRAY(sa.Text())


def _lista(valores: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def _catalogo(tabla: str, columna: str, valores: tuple[str, ...]) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"{columna} IN ({_lista(valores)})", name=op.f(f"ck_{tabla}_{columna}_catalogo")
    )


def _no_vacio(tabla: str, columna: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"btrim({columna}) <> ''", name=op.f(f"ck_{tabla}_{columna}_no_vacio")
    )


def _ck(tabla: str, nombre: str, texto: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(texto, name=op.f(f"ck_{tabla}_{nombre}"))


def _client_search() -> None:
    t = "client_search"
    op.create_table(
        t,
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=False),
            nullable=False,
        ),
        sa.Column("client_request_id", sa.UUID(), nullable=False),
        sa.Column("config_version_id", sa.BigInteger(), nullable=False),
        sa.Column("items", TEXTOS, nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("started_at", TIEMPO, nullable=False),
        sa.Column("planned_at", TIEMPO, nullable=True),
        sa.Column("finished_at", TIEMPO, nullable=True),
        sa.Column("late_notified_at", TIEMPO, nullable=True),
        sa.Column("ready_notified_at", TIEMPO, nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("retailer_states", postgresql.JSONB(), nullable=True),
        sa.Column("suggested_modality", sa.Text(), nullable=True),
        sa.Column("tax_rate_pct", sa.Numeric(), nullable=True),
        _catalogo(t, "state", ESTADOS),
        _catalogo(t, "outcome", RESULTADOS),
        _catalogo(t, "suggested_modality", MODALIDADES),
        _ck(t, "retailer_states_objeto", "jsonb_typeof(retailer_states) = 'object'"),
        _ck(t, "items_de_1_a_3", "cardinality(items) BETWEEN 1 AND 3"),
        _ck(t, "plan_con_estados", "(planned_at IS NULL) = (retailer_states IS NULL)"),
        _ck(t, "plan_tras_inicio", "planned_at IS NULL OR planned_at >= started_at"),
        _ck(t, "terminada_con_instante", "(state = 'BUSCANDO') = (finished_at IS NULL)"),
        _ck(t, "resultado_al_terminar", "(state = 'BUSCANDO') = (outcome IS NULL)"),
        _ck(t, "tasa_al_terminar", "(state = 'BUSCANDO') = (tax_rate_pct IS NULL)"),
        _ck(t, "fin_tras_inicio", "finished_at IS NULL OR finished_at >= started_at"),
        _ck(t, "aviso_lista_solo_lista", "ready_notified_at IS NULL OR state = 'LISTA'"),
        _ck(
            t,
            "aviso_tarde_al_terminar",
            "late_notified_at IS NULL OR state IN ('PARCIAL', 'LISTA')",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_search")),
    )
    op.create_index("ix_client_search_client_request_id", t, ["client_request_id"])
    op.create_index("ix_client_search_state", t, ["state"])


def _client_search_option() -> None:
    t = "client_search_option"
    op.create_table(
        t,
        sa.Column("search_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("option_group", sa.Text(), nullable=False),
        sa.Column("recommended", sa.Boolean(), nullable=False),
        sa.Column("item", sa.Text(), nullable=True),
        sa.Column("observation_ids", TEXTOS, nullable=False),
        sa.Column("retailer", sa.Text(), nullable=False),
        sa.Column("chain", sa.Text(), nullable=False),
        sa.Column("store_code", sa.Text(), nullable=True),
        sa.Column("seller", sa.Text(), nullable=False),
        sa.Column("condition", sa.Text(), nullable=False),
        sa.Column("purchase_mode", sa.Text(), nullable=False),
        sa.Column("price", MONTO, nullable=False),
        sa.Column("shipping", MONTO, nullable=False),
        sa.Column("pieces", sa.Integer(), nullable=False),
        sa.Column("available_quantity", sa.Integer(), nullable=True),
        sa.Column("total", MONTO, nullable=False),
        sa.Column("tax_estimate", MONTO, nullable=False),
        sa.Column("availability", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column("price_quality", sa.Text(), nullable=True),
        sa.Column("extracted_at", TIEMPO, nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("marks", TEXTOS, nullable=False),
        sa.Column("savings", MONTO, nullable=True),
        sa.Column("savings_pct", sa.Numeric(), nullable=True),
        sa.Column("trip_cost", MONTO, nullable=True),
        sa.Column("delivery_cost", MONTO, nullable=True),
        _catalogo(t, "option_group", GRUPOS),
        _catalogo(t, "condition", CONDICIONES),
        _catalogo(t, "purchase_mode", MODOS_COMPRA),
        _catalogo(t, "availability", DISPONIBILIDADES),
        _catalogo(t, "confidence", CONFIANZAS),
        _catalogo(t, "price_quality", CALIDADES),
        _catalogo(t, "reason", MOTIVOS),
        _ck(t, "marks_catalogo", f"marks <@ ARRAY[{_lista(MARCAS)}]::text[]"),
        _ck(t, "position_desde_1", "position >= 1"),
        _ck(t, "pieces_positivas", "pieces >= 1"),
        _ck(t, "cantidad", "available_quantity IS NULL OR available_quantity >= 0"),
        _ck(t, "observaciones_1_o_2", "cardinality(observation_ids) BETWEEN 1 AND 2"),
        _ck(t, "montos_validos", "price > 0 AND shipping >= 0 AND total > 0"),
        _ck(t, "impuesto_no_negativo", "tax_estimate >= 0"),
        _ck(t, "recomendada_disponible", "NOT recommended OR option_group = 'DISPONIBLE'"),
        _ck(t, "motivo_solo_otra", "(option_group = 'OTRA') = (reason IS NOT NULL)"),
        _ck(t, "porcentaje_solo_par", "(option_group = 'PAR') = (savings_pct IS NOT NULL)"),
        _ck(
            t,
            "costos_aparte_en_la_recomendada",
            "(trip_cost IS NULL AND delivery_cost IS NULL) OR recommended",
        ),
        sa.ForeignKeyConstraint(
            ["search_id"],
            ["client_search.id"],
            name=op.f("fk_client_search_option_search_id_client_search"),
        ),
        *(_no_vacio(t, c) for c in ("item", "retailer", "chain", "store_code", "seller", "url")),
        sa.PrimaryKeyConstraint("search_id", "position", name=op.f("pk_client_search_option")),
    )


def _ampliar_crawl_job() -> None:
    op.add_column("crawl_job", sa.Column("search_id", sa.BigInteger(), nullable=True))
    op.add_column("crawl_job", sa.Column("query", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_crawl_job_busqueda_con_consulta"),
        "crawl_job",
        "(search_id IS NULL) = (query IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_crawl_job_busqueda_solo_request"),
        "crawl_job",
        "search_id IS NULL OR kind = 'REQUEST'",
    )
    op.create_check_constraint(
        op.f("ck_crawl_job_query_no_vacio"), "crawl_job", "btrim(query) <> ''"
    )


def _regresar_crawl_job() -> None:
    # Los REQUEST de una búsqueda, con su bitácora y sus recibos, no caben sin search_id.
    de_busqueda = "SELECT id FROM crawl_job WHERE search_id IS NOT NULL"
    op.execute(f"DELETE FROM worker_receipt WHERE crawl_job_id IN ({de_busqueda})")  # noqa: S608
    op.execute(f"DELETE FROM crawl_log WHERE crawl_job_id IN ({de_busqueda})")  # noqa: S608
    op.execute("DELETE FROM crawl_job WHERE search_id IS NOT NULL")
    for nombre in ("query_no_vacio", "busqueda_solo_request", "busqueda_con_consulta"):
        op.drop_constraint(op.f(f"ck_crawl_job_{nombre}"), "crawl_job", type_="check")
    op.drop_column("crawl_job", "query")
    op.drop_column("crawl_job", "search_id")


def upgrade() -> None:
    _client_search()
    _client_search_option()
    _ampliar_crawl_job()
    op.execute("GRANT SELECT, INSERT, UPDATE ON client_search TO oip_ingesta")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON client_search_option TO oip_ingesta")
    op.execute(f"GRANT SELECT ({', '.join(SOLICITUD_SIN_ALIAS)}) ON client_request TO oip_ingesta")
    op.execute(f"GRANT SELECT ON {', '.join(TABLAS)} TO oip_avisos")
    op.execute("GRANT UPDATE (late_notified_at, ready_notified_at) ON client_search TO oip_avisos")
    op.execute(f"GRANT SELECT ON {', '.join(TABLAS)} TO oip_lector")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_lector")
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_avisos")
    columnas = ", ".join(SOLICITUD_SIN_ALIAS)
    op.execute(f"REVOKE SELECT ({columnas}) ON client_request FROM oip_ingesta")  # noqa: S608
    op.execute(f"REVOKE ALL ON {', '.join(TABLAS)} FROM oip_ingesta")
    _regresar_crawl_job()
    for tabla in reversed(TABLAS):
        op.drop_table(tabla)
