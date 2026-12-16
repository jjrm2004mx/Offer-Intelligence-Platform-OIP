"""0008_bitacora_bot: TAB-20 ``bot_event`` y los permisos del bot (MIG-0008; CMP-57; T62).

Parte C, cambio ``req-2026-0001-c-avisos-viajes`` (design.md §10, §16 "Bot", CTR-17 y CTR-21;
DEC-343).

``upgrade``:

- Crea TAB-20 ``bot_event`` (bitácora del bot) con sus ``CHECK`` y su índice: una fila por
  actualización de Telegram, con clave ``update_id``. **Sin** texto, ``callback_data`` ni
  ``chat_id``: lo de otro chat queda con ``allowed`` falso y sin acción, tienda ni evaluación.
  Sin llaves foráneas (como TAB-13 a TAB-19 hacia la parte B).
- Da a ``oip_avisos`` ``SELECT, INSERT`` en ``bot_event`` (sin ``UPDATE`` ni ``DELETE``: la
  bitácora solo crece) e ``INSERT`` en ``store_visit`` y ``load_run``: cada visita por botón
  (T63) es una captura ``store_visit`` con su propia carga ``load_run``, como una captura por
  archivo. ``SELECT`` en esas dos ya lo dio ``0007_avisos_y_viajes``. Ninguna otra escritura en
  TAB-01 a TAB-12.
- Da a ``oip_lector`` ``SELECT`` en ``bot_event`` (el tablero puede mostrar la bitácora).
- Sube el ``CONNECTION LIMIT`` de ``oip_avisos`` de 3 a 5: el servicio ocupa 2 (candado y
  vuelta), un ``tick`` a mano 1 y ``oip-bot`` 1; queda 1 de holgura. No toca su ``LOGIN`` ni
  su contraseña.

``downgrade``: quita esos permisos, regresa el límite a 3 y borra ``bot_event``. No borra el
rol (los roles son de todo el servidor).

**Copia congelada** de ``oip.persistencia.avisos.tablas.bot_event`` (DEC-179): los catálogos
van escritos aquí y no se importan; ``tests/test_migraciones.py`` comprueba que coinciden.

Revision ID: 0008_bitacora_bot
Revises: 0007_avisos_y_viajes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_bitacora_bot"
down_revision = "0007_avisos_y_viajes"
branch_labels = None
depends_on = None

#: TAB-20.
TABLAS = ("bot_event",)
#: Capturas de la parte B en las que escribe el bot (T63): la visita y su carga.
ESCRITURAS_B = ("store_visit", "load_run")
#: Límite de conexiones de ``oip_avisos`` antes (MIG-0007) y después de esta migración.
LIMITE_ANTES = 3
LIMITE = 5

TIEMPO = sa.DateTime(timezone=True)


def _crear_bot_event() -> None:
    op.create_table(
        "bot_event",
        sa.Column("update_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("received_at", TIEMPO, nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=True),
        sa.Column("store_code", sa.Text(), nullable=True),
        sa.Column("evaluation_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('MENSAJE', 'BOTON', 'OTRO')", name=op.f("ck_bot_event_kind_catalogo")
        ),
        sa.CheckConstraint(
            "action IN ('RECONSULTAR', 'REGISTRAR_VISITA', 'VISITA_FOUND', 'VISITA_NOT_FOUND',"
            " 'VISITA_DIFFERENT_PRICE', 'VISITA_CONFIRMED_BY_CALL', 'DATO_INVALIDO')",
            name=op.f("ck_bot_event_action_catalogo"),
        ),
        sa.CheckConstraint("update_id >= 0", name=op.f("ck_bot_event_update_id_no_negativo")),
        sa.CheckConstraint(
            "allowed OR (action IS NULL AND store_code IS NULL AND evaluation_id IS NULL)",
            name=op.f("ck_bot_event_ajeno_sin_datos"),
        ),
        sa.CheckConstraint(
            "action IS NULL OR kind = 'BOTON'", name=op.f("ck_bot_event_accion_solo_boton")
        ),
        sa.CheckConstraint(
            "btrim(store_code) <> ''", name=op.f("ck_bot_event_store_code_no_vacio")
        ),
        sa.PrimaryKeyConstraint("update_id", name=op.f("pk_bot_event")),
    )
    op.create_index("ix_bot_event_received_at", "bot_event", ["received_at"])


def upgrade() -> None:
    _crear_bot_event()
    op.execute(f"ALTER ROLE oip_avisos CONNECTION LIMIT {LIMITE}")
    op.execute("GRANT SELECT, INSERT ON bot_event TO oip_avisos")
    op.execute(f"GRANT INSERT ON {', '.join(ESCRITURAS_B)} TO oip_avisos")
    op.execute("GRANT SELECT ON bot_event TO oip_lector")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON bot_event FROM oip_lector")
    op.execute(f"REVOKE INSERT ON {', '.join(ESCRITURAS_B)} FROM oip_avisos")
    op.execute("REVOKE ALL ON bot_event FROM oip_avisos")
    op.execute(f"ALTER ROLE oip_avisos CONNECTION LIMIT {LIMITE_ANTES}")
    op.drop_table("bot_event")
