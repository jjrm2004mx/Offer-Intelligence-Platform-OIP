"""TAB-32 ``config_change`` en SQLAlchemy Core (CMP-93; CTR-36; DEC-361, DEC-362).

Quién cambió qué desde el tablero. El contenido de cada versión sigue en TAB-01
``config_version``; aquí va lo que un archivo no trae: la versión que se estaba viendo, el
autor, la nota y, si se volvió a una versión anterior, a cuál. Las columnas ``recalc_*`` son el
avance de ``oip-ingesta`` al volver a calcular las ofertas con los valores nuevos.

Va en su **propio** ``MetaData``, como las de las partes A, C y D: los metadatos de B, sus copias
congeladas y sus pruebas no cambian. Este módulo es la **fuente**; la migración guarda su copia
congelada (DEC-179) y ``tests/test_t79_migracion.py`` comprueba que coinciden.

Sin llaves foráneas hacia TAB-01 (como las demás partes): la fila se guarda en la misma
transacción que su versión, y ninguna versión se borra.
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Integer, MetaData, Text

from oip.persistencia.tablas import CONVENCION_NOMBRES, TIEMPO, _en, _tabla

__all__ = ["MAX_NOTA", "TABLAS", "TipoCambio", "config_change", "metadata"]

metadata = MetaData(naming_convention=CONVENCION_NOMBRES)

MAX_NOTA = 500


class TipoCambio(StrEnum):
    """``config_change.kind``: valores nuevos o el regreso a una versión anterior."""

    CAMBIO = "CAMBIO"
    REGRESO = "REGRESO"


config_change = _tabla(
    "config_change",
    Column("config_version_id", BigInteger, primary_key=True, autoincrement=False),
    Column("base_version_id", BigInteger, nullable=False),
    Column("kind", Text, nullable=False),
    Column("restored_version_id", BigInteger),
    Column("author", Text, nullable=False),
    Column("note", Text),
    Column("created_at", TIEMPO, nullable=False),
    Column("recalculates", Boolean, nullable=False),
    Column("recalc_total", Integer),
    Column("recalc_done", Integer),
    Column("recalc_changed", Integer),
    Column("recalc_finished_at", TIEMPO),
    _en("kind", TipoCambio),
    CheckConstraint(f"char_length(note) <= {MAX_NOTA}", name="note_tope"),
    CheckConstraint("base_version_id < config_version_id", name="base_anterior"),
    CheckConstraint(
        f"(kind = '{TipoCambio.REGRESO.value}') = (restored_version_id IS NOT NULL)",
        name="regreso_con_version",
    ),
    CheckConstraint(
        "(recalc_total IS NULL) = (recalc_done IS NULL)"
        " AND (recalc_total IS NULL) = (recalc_changed IS NULL)",
        name="avance_completo",
    ),
    CheckConstraint(
        "recalc_total IS NULL OR (recalculates AND recalc_changed >= 0"
        " AND recalc_changed <= recalc_done AND recalc_done <= recalc_total)",
        name="avance_valido",
    ),
    CheckConstraint(
        "recalc_finished_at IS NULL OR recalc_done = recalc_total", name="fin_con_todo_hecho"
    ),
    md=metadata,
)

#: Las tablas de este módulo, en el orden en que se crean.
TABLAS = ("config_change",)
