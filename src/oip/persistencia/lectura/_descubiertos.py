"""La lista "Descubiertos" del tablero (DEC-355, design.md §13.5; T77), en un solo lugar.

Las dos implementaciones de ``ConsultasLectura`` leen las filas de TAB-29 vistas por primera
vez a ``al`` o antes y los ``TRACK`` abiertos (TAB-21), y las arman aquí. Orden: de la vista más
reciente a la más vieja, y después por comercio, categoría de la página e ``item_id``. Solo salen
los que llegan al descuento mínimo de su comercio en la configuración activa (DEC-382); con
``todos``, todos y sin tope, para la vista previa de Configuración. El tope es
**por comercio** y se queda con lo último visto de cada uno: así el que más lee no saca a los demás
de la pantalla. La pantalla puede reordenar.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from oip.adquisicion.filtro import cumple_filtro_previo, precio_en_rango
from oip.adquisicion.tipos import descuento_anunciado
from oip.configuracion import Configuracion
from oip.lectura import textos
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import DescubiertoLeido

__all__ = ["MAX_DESCUBIERTOS", "armar", "seguimiento"]

#: Tope de filas de cada comercio en la lista (se quedan las vistas más recientes).
MAX_DESCUBIERTOS = 500


def seguimiento(
    fila: Mapping[str, Any], en_seguimiento: bool, pasa: bool, cfg: Configuracion
) -> str:
    """El código de ``textos.SEGUIMIENTO_DESCUBIERTO`` de un producto; ``pasa``: llega al descuento
    mínimo."""
    if fila["listing_id"] is not None:
        return "CON_OBSERVACION"
    if en_seguimiento:
        return "EN_SEGUIMIENTO"
    if not pasa:
        if not precio_en_rango(cfg, fila["retailer"], fila["price_current"]):
            return "FUERA_DE_PRECIO"
        return "NO_PASA"
    propio = None if cfg.acquisition is None else cfg.acquisition.discovery.get(fila["retailer"])
    if fila["oip_category"] is None and (propio is None or propio.default_category is None):
        return "SIN_CATEGORIA"
    return "PASA_FILTRO"


def armar(
    filas: Iterable[Mapping[str, Any]],
    abiertos: Iterable[tuple[str, str, str | None]],
    momento: Callable[[dt.datetime], Momento],
    cfg: Configuracion,
    *,
    todos: bool = False,
    viejo: Callable[[Mapping[str, Any]], bool] = lambda f: False,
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
    )
    salida = []
    por_comercio: Counter[tuple[str, bool]] = Counter()
    for f in ordenadas:
        anunciado = descuento_anunciado(f["price_was"], f["price_current"])
        pasa = cumple_filtro_previo(cfg, f["retailer"], anunciado, f["price_current"])
        historico = not todos and viejo(f)
        grupo = (f["retailer"], historico)  # los históricos no le quitan lugar a los activos
        if not todos and (not pasa or por_comercio[grupo] == MAX_DESCUBIERTOS):
            continue
        por_comercio[grupo] += 1
        abierto = (f["retailer"], f["url"], f["store_code"]) in con_track
        codigo = "HISTORICO" if historico else seguimiento(f, abierto, pasa, cfg)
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
