"""La lista "Descubiertos" del tablero (DEC-355, design.md §13.5; T77), en un solo lugar.

Las dos implementaciones de ``ConsultasLectura`` leen las filas de TAB-29 vistas por primera
vez a ``al`` o antes y los ``TRACK`` abiertos (TAB-21), y las arman aquí. Orden: de la vista más
reciente a la más vieja, y después por comercio, categoría de la página e ``item_id`` (el tope se
queda con lo último visto; la pantalla puede reordenar).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from oip.adquisicion.tipos import descuento_anunciado
from oip.lectura import textos
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import DescubiertoLeido

__all__ = ["MAX_DESCUBIERTOS", "armar", "seguimiento"]

#: Tope de filas de la lista (las vistas más recientes salen primero).
MAX_DESCUBIERTOS = 500


def seguimiento(fila: Mapping[str, Any], en_seguimiento: bool) -> str:
    """El código de ``textos.SEGUIMIENTO_DESCUBIERTO`` de un producto."""
    if fila["listing_id"] is not None:
        return "CON_OBSERVACION"
    if fila["oip_category"] is None:
        return "SIN_CATEGORIA"
    if en_seguimiento:
        return "EN_SEGUIMIENTO"
    return "PASA_FILTRO" if fila["passes_prefilter"] else "NO_PASA"


def armar(
    filas: Iterable[Mapping[str, Any]],
    abiertos: Iterable[tuple[str, str, str | None]],
    momento: Callable[[dt.datetime], Momento],
) -> tuple[DescubiertoLeido, ...]:
    """``filas`` de TAB-29 y ``abiertos`` = ``(comercio, URL, tienda)`` de los ``TRACK``
    abiertos."""

    con_track = set(abiertos)
    ordenadas = sorted(
        filas,
        key=lambda f: (
            -f["last_seen_at"].timestamp(),
            f["retailer"],
            f["category"],
            f["item_id"],
        ),
    )[:MAX_DESCUBIERTOS]
    salida = []
    for f in ordenadas:
        codigo = seguimiento(f, (f["retailer"], f["url"], f["store_code"]) in con_track)
        anunciado = descuento_anunciado(f["price_was"], f["price_current"])
        salida.append(
            DescubiertoLeido(
                comercio=Codigo.de_comercio(f["retailer"]),
                tienda=f["store_code"],
                categoria=f["category"],
                categoria_oip=None if f["oip_category"] is None else Codigo.de(f["oip_category"]),
                item_id=f["item_id"],
                nombre=f["name"],
                modelo=f["model"],
                precio_anterior=None if f["price_was"] is None else Monto.de(f["price_was"]),
                precio_actual=Monto.de(f["price_current"]),
                descuento=None if f["price_was"] is None else Porcentaje.de(anunciado),
                visto=momento(f["last_seen_at"]),
                primera_vez=momento(f["first_seen_at"]),
                veces=f["times_seen"],
                seguimiento=Codigo(codigo, textos.SEGUIMIENTO_DESCUBIERTO[codigo]),
                url=f["url"],
            )
        )
    return tuple(salida)
