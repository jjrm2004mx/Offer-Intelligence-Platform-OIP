"""0014_solicitud_en_tablero: el tablero puede guardar la solicitud de un cliente (MIG-0014;
DEC-364; T80).

``upgrade`` da al rol ``oip_config``, el único con el que escribe el tablero (MIG-0013), lo mínimo
para pedir una búsqueda en la pantalla Solicitudes:

- ``INSERT`` en ``load_run`` (TAB-02), ``client_request`` (TAB-09) y ``client_search`` (TAB-30).
- ``SELECT`` solo de las columnas con que se reconoce una solicitud repetida: ni el alias ni el
  código postal de un cliente se leen con este rol.

No crea tablas ni cambia las que hay. ``downgrade`` quita esos permisos; las solicitudes guardadas
se quedan.

Revision ID: 0014_solicitud_en_tablero
Revises: 0013_configuracion
"""

from __future__ import annotations

from alembic import op

revision = "0014_solicitud_en_tablero"
down_revision = "0013_configuracion"
branch_labels = None
depends_on = None

INSERTA = ("load_run", "client_request", "client_search")
LEE = {
    "client_request": ("id", "idempotency_key"),
    "client_search": ("id", "client_request_id", "state"),
}


def upgrade() -> None:
    op.execute(f"GRANT INSERT ON {', '.join(INSERTA)} TO oip_config")
    for tabla, columnas in LEE.items():
        op.execute(f"GRANT SELECT ({', '.join(columnas)}) ON {tabla} TO oip_config")


def downgrade() -> None:
    for tabla, columnas in LEE.items():
        op.execute(f"REVOKE SELECT ({', '.join(columnas)}) ON {tabla} FROM oip_config")  # noqa: S608
    op.execute(f"REVOKE INSERT ON {', '.join(INSERTA)} FROM oip_config")
