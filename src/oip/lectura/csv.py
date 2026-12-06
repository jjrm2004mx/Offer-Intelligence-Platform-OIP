"""Exportación a CSV de las listas de la parte C (CMP-37; design.md §3 y §16).

Arma el texto con el módulo ``csv`` de la biblioteca estándar: UTF-8 con BOM (para que Excel
lea bien los acentos), los encabezados de ``oip.lectura.columnas`` aplanados y una fila por
registro con las cifras guardadas. La neutralización de fórmulas vive en ``columnas.celdas_csv``
(solo toca el texto, no las cifras). Nunca exporta a medias: el límite de filas lo vigila quien
llama.
"""

import csv
import io
from collections.abc import Iterable
from typing import Any

from oip.lectura.columnas import Columna, celdas_csv, encabezados_csv

__all__ = ["BOM", "TIPO_CSV", "a_csv"]

BOM = "\ufeff"
TIPO_CSV = "text/csv; charset=utf-8"


def a_csv(columnas: tuple[Columna, ...], filas: Iterable[Any]) -> bytes:
    """El CSV de ``filas`` con ``columnas``, en UTF-8 con BOM."""
    salida = io.StringIO(newline="")
    escritor = csv.writer(salida)
    escritor.writerow(encabezados_csv(columnas))
    for fila in filas:
        escritor.writerow(celdas_csv(columnas, fila))
    return (BOM + salida.getvalue()).encode("utf-8")
