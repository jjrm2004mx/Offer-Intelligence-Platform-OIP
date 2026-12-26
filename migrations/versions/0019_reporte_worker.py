"""0019_reporte_worker: TAB-36, lo que la PC dice de sus consultas y su horario (MIG-0019; DEC-378;
T93).

``upgrade`` crea ``worker_report``, de un solo renglón. ``oip_ingesta`` lo lee y lo reemplaza con
cada ``POST /v1/ajustes``; ``oip_lector`` lo lee para la pantalla Tu PC.

``downgrade`` borra la tabla: el Worker la vuelve a llenar en un minuto si se sube otra vez.

**Copia congelada** de ``oip.persistencia.adquisicion.tablas`` (DEC-179);
``tests/test_t93_tu_pc.py`` comprueba que coinciden.

Revision ID: 0019_reporte_worker
Revises: 0018_precios_locales
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_reporte_worker"
down_revision = "0018_precios_locales"
branch_labels = None
depends_on = None


def _ck(nombre: str, texto: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(texto, name=op.f(f"ck_worker_report_{nombre}"))


def upgrade() -> None:
    op.create_table(
        "worker_report",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("used_today", sa.Integer(), nullable=False),
        sa.Column("used_month", sa.Integer(), nullable=False),
        sa.Column("daily_cap", sa.Integer(), nullable=True),
        sa.Column("client_reserve", sa.Integer(), nullable=True),
        sa.Column("monthly_cap", sa.Integer(), nullable=True),
        sa.Column("start_hour", sa.SmallInteger(), nullable=True),
        sa.Column("end_hour", sa.SmallInteger(), nullable=True),
        _ck("un_renglon", "id = 1"),
        _ck("usadas_no_negativas", "used_today >= 0 AND used_month >= 0"),
        _ck(
            "topes_completos",
            "(daily_cap IS NULL) = (client_reserve IS NULL)"
            " AND (daily_cap IS NULL) = (monthly_cap IS NULL)",
        ),
        _ck("horario_completo", "(start_hour IS NULL) = (end_hour IS NULL)"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_report")),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON worker_report TO oip_ingesta")
    op.execute("GRANT SELECT ON worker_report TO oip_lector")


def downgrade() -> None:
    op.drop_table("worker_report")
