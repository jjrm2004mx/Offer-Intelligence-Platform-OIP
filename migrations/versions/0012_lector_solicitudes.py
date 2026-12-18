"""0012_lector_solicitudes: el tablero lee la solicitud de cada búsqueda (MIG-0012).

Parte D, cambio ``req-2026-0001-d-busqueda-articulo`` (design.md §2 CMP-79 y §9; T74). La
pantalla Solicitudes muestra el alias del cliente, la cantidad, los estados aceptados, la
modalidad capturada y el código postal (el del impuesto). El tablero es para Jesús (§9: "en el
tablero sí"); la API y el CSV no llevan el alias ni el código postal.

``upgrade``: ``oip_lector`` recibe ``SELECT`` **solo** en esas columnas de ``client_request``
(TAB-09) y en ``id``. No lee ``items`` (TAB-30 ya los guarda), ni la carga, la llave de
idempotencia o la fecha de la captura. ``client_search`` y ``client_search_option`` ya las lee
desde MIG-0011.

``downgrade``: quita ese ``SELECT``.

Sin tablas nuevas: no hay copia congelada.

Revision ID: 0012_lector_solicitudes
Revises: 0011_busqueda
"""

from __future__ import annotations

from alembic import op

revision = "0012_lector_solicitudes"
down_revision = "0011_busqueda"
branch_labels = None
depends_on = None

#: Las columnas de ``client_request`` que lee el tablero (``oip.persistencia.lectura.
#: _solicitudes.COLUMNAS_SOLICITUD``; ``tests/test_t74_solicitudes.py`` comprueba que coinciden).
COLUMNAS_LECTOR = (
    "id",
    "client_alias",
    "quantity",
    "accepted_conditions",
    "modality",
    "postal_code",
)


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({', '.join(COLUMNAS_LECTOR)}) ON client_request TO oip_lector")


def downgrade() -> None:
    columnas = ", ".join(COLUMNAS_LECTOR)
    op.execute(f"REVOKE SELECT ({columnas}) ON client_request FROM oip_lector")  # noqa: S608
