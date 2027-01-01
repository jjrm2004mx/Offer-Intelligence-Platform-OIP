"""Qué ofertas ya no aparecen y pasan a histórico (DEC-385, T100). No borra ni cambia filas: se
calcula al leer, y si el artículo vuelve a aparecer deja de ser histórico solo.

Un descubierto es histórico cuando pasaron más de ``dias`` sin verlo **y** su página de ofertas se
leyó completa después: cada una de sus páginas (``nao``) tiene una lectura ``OK`` posterior. Así no
se oculta algo solo porque su página no se ha vuelto a leer. Sin verlo en ``VENTANA_DIAS`` es
histórico de todos modos.

Una oferta del día vence esa noche: lo visto en una de las ``PAGINAS_DEL_DIA`` es histórico desde el
día siguiente, con la fecha de ``general.timezone`` (DEC-388).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from oip.configuracion import Configuracion

__all__ = [
    "DIAS_POR_OMISION",
    "PAGINAS_DEL_DIA",
    "VENTANA_DIAS",
    "dias_de_vigencia",
    "es_historico",
    "paso_a_historico",
    "publicaciones_historicas",
    "vueltas",
]

DIAS_POR_OMISION = 3
#: Las lecturas más viejas no cuentan para la vuelta completa (una página que ya no existe no la
#: detiene), y es la antigüedad máxima de una oferta sin volver a verse.
VENTANA_DIAS = 14
#: ``(comercio, category)`` de las páginas cuyas ofertas duran solo ese día.
PAGINAS_DEL_DIA = frozenset({("homedepot", "daily-deals")})

Vueltas = Mapping[tuple[str, str], dt.datetime]


def dias_de_vigencia(cfg: Configuracion) -> int:
    dias = None if cfg.acquisition is None else cfg.acquisition.offer_expiry_days
    return DIAS_POR_OMISION if dias is None else dias


def vueltas(paginas: Iterable[Mapping[str, Any]], al: dt.datetime) -> Vueltas:
    """De las páginas ``OK`` de TAB-28, por ``(comercio, category)``: el instante desde el cual
    todas sus páginas se volvieron a leer (la más atrasada de las últimas lecturas)."""
    ultimas: dict[tuple[str, str, int], dt.datetime] = {}
    desde = al - dt.timedelta(days=VENTANA_DIAS)
    for p in paginas:
        if p["state"] != "OK" or not desde <= p["seen_at"] <= al:
            continue
        clave = (p["retailer"], p["category"], p["nao"])
        ultimas[clave] = max(ultimas.get(clave, p["seen_at"]), p["seen_at"])
    salida: dict[tuple[str, str], dt.datetime] = {}
    for (comercio, categoria, _), visto in ultimas.items():
        clave_c = (comercio, categoria)
        salida[clave_c] = min(salida.get(clave_c, visto), visto)
    return salida


def es_historico(
    visto: dt.datetime, vuelta: dt.datetime | None, al: dt.datetime, dias: int
) -> bool:
    edad = al - visto
    if edad > dt.timedelta(days=VENTANA_DIAS):
        return True
    return edad > dt.timedelta(days=dias) and vuelta is not None and visto < vuelta


def _es_de_hoy(momento: dt.datetime, al: dt.datetime, zona: ZoneInfo) -> bool:
    return momento.astimezone(zona).date() == al.astimezone(zona).date()


def paso_a_historico(
    pagina: tuple[str, str],
    visto: dt.datetime,
    lecturas: Vueltas,
    al: dt.datetime,
    dias: int,
    zona: ZoneInfo,
) -> bool:
    """``es_historico`` para lo visto en ``pagina`` (``(comercio, category)``); una oferta del día
    solo está activa el día en que se vio."""
    if pagina in PAGINAS_DEL_DIA:
        return not _es_de_hoy(visto, al, zona)
    return es_historico(visto, lecturas.get(pagina), al, dias)


def publicaciones_historicas(
    descubiertos: Iterable[Mapping[str, Any]],
    precios: Iterable[tuple[UUID, dt.datetime]],
    paginas: Iterable[Mapping[str, Any]],
    al: dt.datetime,
    dias: int,
    zona: ZoneInfo,
) -> frozenset[UUID]:
    """Las publicaciones ligadas a descubiertos (TAB-29) todos históricos y sin un precio leído en
    los últimos ``dias`` (hoy, si todos son ofertas del día). Las que no vienen de un
    descubrimiento nunca lo son. ``precios``: ``(publicación, observed_at)``."""
    lecturas = vueltas(paginas, al)
    viejas: dict[UUID, bool] = {}
    del_dia: dict[UUID, bool] = {}
    for f in descubiertos:
        if f["listing_id"] is None or f["first_seen_at"] > al:
            continue
        pagina = (f["retailer"], f["category"])
        vieja = paso_a_historico(pagina, f["last_seen_at"], lecturas, al, dias, zona)
        viejas[f["listing_id"]] = vieja and viejas.get(f["listing_id"], True)
        del_dia[f["listing_id"]] = pagina in PAGINAS_DEL_DIA and del_dia.get(f["listing_id"], True)
    reciente = al - dt.timedelta(days=dias)
    leidas = {
        publicacion
        for publicacion, visto in precios
        if reciente <= visto <= al
        and (not del_dia.get(publicacion, False) or _es_de_hoy(visto, al, zona))
    }
    return frozenset(p for p, vieja in viejas.items() if vieja and p not in leidas)
