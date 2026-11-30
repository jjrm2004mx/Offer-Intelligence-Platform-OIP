"""0005_tab12_por_observacion: TAB-12 por la observación de la oferta (CMP-19).

DEC-291 (T22-tester-2 y 3 del #34): la vista ``open_opportunity`` (TAB-12, "la evaluación
más reciente de cada publicación", REQ §3.2.5) cambia su orden:

- Una evaluación que ya tiene una reevaluación (otra evaluación la cita en
  ``previous_evaluation_id``) no cuenta: la reevaluación gana siempre a su anterior, aunque
  tengan el mismo ``evaluated_at`` (dos ``oip cargar`` con el mismo ``--instante``).
- De las demás, la de la oferta observada más reciente (``observed_at`` de la oferta en
  TAB-05, el primero de su ``observation_id``) y después la de ``evaluated_at`` más
  reciente: una observación vieja evaluada tarde (DEC-284 o un respaldo cargado tarde) no
  cierra la oportunidad. Sin oferta, al final. ``id`` desempata lo que queda.

Solo cambia la vista: las columnas son las mismas (``evaluation``), sin tablas, columnas ni
índices nuevos (el índice para el volumen de la parte A queda fuera, tasks.md T27).

Copia congelada (DEC-179): el texto va escrito aquí y no se importa;
``tests/test_t27_open_opportunity.py`` comprueba que coincide con
``oip.persistencia.tablas``. ``0001`` a ``0004`` no se editan (DEC-272).

**Reversión:** vuelve a crear la vista como la dejan ``0001_esquema`` y
``0003_registro_de_rechazo`` (por ``evaluated_at`` e ``id``). No toca datos.

Revision ID: 0005_tab12_por_observacion
Revises: 0004_price_usd_sin_escala
"""

from __future__ import annotations

from alembic import op

revision = "0005_tab12_por_observacion"
down_revision = "0004_price_usd_sin_escala"
branch_labels = None
depends_on = None

#: TAB-12 con DEC-291.
SQL_OPEN_OPPORTUNITY = (
    "SELECT latest.* FROM ("
    "SELECT DISTINCT ON (e.listing_id) e.* FROM evaluation AS e"
    " WHERE e.listing_id IS NOT NULL"
    " AND NOT EXISTS (SELECT 1 FROM evaluation AS r WHERE r.previous_evaluation_id = e.id)"
    " ORDER BY e.listing_id,"
    " (SELECT min(p.observed_at) FROM price_observation AS p"
    " WHERE p.observation_id = e.offer_observation_id) DESC NULLS LAST,"
    " e.evaluated_at DESC, e.id DESC"
    ") AS latest WHERE latest.result = 'NIVEL_ASIGNADO'"
)

#: TAB-12 como la dejan ``0001_esquema`` y ``0003_registro_de_rechazo``.
SQL_OPEN_OPPORTUNITY_ANTERIOR = (
    "SELECT latest.* FROM ("
    "SELECT DISTINCT ON (listing_id) * FROM evaluation"
    " WHERE listing_id IS NOT NULL"
    " ORDER BY listing_id, evaluated_at DESC, id DESC"
    ") AS latest WHERE latest.result = 'NIVEL_ASIGNADO'"
)


def upgrade() -> None:
    op.execute("DROP VIEW open_opportunity")
    op.execute(f"CREATE VIEW open_opportunity AS {SQL_OPEN_OPPORTUNITY}")


def downgrade() -> None:
    op.execute("DROP VIEW open_opportunity")
    op.execute(f"CREATE VIEW open_opportunity AS {SQL_OPEN_OPPORTUNITY_ANTERIOR}")
