"""Pantalla Descubiertos (T77, DEC-355; DEC-358): el catálogo de lo que la fuente externa vio en
las páginas de ofertas, con el descuento anunciado y en qué va su seguimiento.

La lectura entrega la lista completa (hasta ``MAX_DESCUBIERTOS``, lo último visto primero); aquí
solo se filtra y se ordena lo que ya viene armado: ningún monto ni porcentaje se calcula. Por
omisión, lo visto más recientemente va arriba. Cada columna se puede ordenar con su encabezado.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.lectura.filtros import FiltroInvalido
from oip.lectura.modelos import DescubiertoLeido
from oip.web.api import _SOLO_AL
from oip.web.vistas._comun import (
    _consultas,
    _es_fragmento,
    _Formulario,
    _pantalla,
    _responder,
    _url,
)

router = APIRouter()

_RUTA = "/descubiertos"
_SIN_CATEGORIA = "ninguna"
_FILTROS = ("q", "pagina", "categoria", "comercio", "seguimiento")
_P_PANTALLA = _SOLO_AL | frozenset({*_FILTROS, "orden"})
_ORDEN_POR_OMISION = "-visto"
_VACIO_CON_FILTROS = "Sin descubiertos con estos filtros"


@dataclass(frozen=True, slots=True)
class _Columna:
    clave: str
    encabezado: str
    valor: Callable[[DescubiertoLeido], Any]
    numerica: bool = False


def _texto(valor: str | None) -> str | None:
    return None if valor is None else valor.casefold()


_COLUMNAS = (
    _Columna("comercio", "Comercio", lambda d: _texto(d.comercio.texto)),
    _Columna("pagina", "Página", lambda d: _texto(d.categoria)),
    _Columna(
        "categoria",
        "Categoría",
        lambda d: None if d.categoria_oip is None else _texto(d.categoria_oip.texto),
    ),
    _Columna("producto", "Producto", lambda d: _texto(d.nombre)),
    _Columna(
        "antes",
        "Antes",
        lambda d: None if d.precio_anterior is None else d.precio_anterior.valor,
        True,
    ),
    _Columna("ahora", "Ahora", lambda d: d.precio_actual.valor, True),
    _Columna(
        "descuento",
        "Descuento anunciado",
        lambda d: None if d.descuento is None else d.descuento.valor,
        True,
    ),
    _Columna("seguimiento", "Seguimiento", lambda d: _texto(d.seguimiento.texto)),
    _Columna("visto", "Última vez", lambda d: d.visto.utc),
    _Columna("veces", "Veces", lambda d: d.veces, True),
)
_POR_CLAVE = {c.clave: c for c in _COLUMNAS}
# Atajos del menú "Orden"; cualquier otra columna se ordena desde su encabezado.
_ORDENES = (
    ("-visto", "Visto más reciente"),
    ("-descuento", "Descuento mayor primero"),
    ("descuento", "Descuento menor primero"),
    ("ahora", "Precio más bajo primero"),
    ("-ahora", "Precio más alto primero"),
    ("-veces", "Visto más veces"),
    ("producto", "Producto (A a Z)"),
)


def _leer_orden(crudo: str | None) -> tuple[str, bool]:
    """``(clave, descendente)``; una clave que no existe es ``400``."""
    texto = crudo or _ORDEN_POR_OMISION
    descendente = texto.startswith("-")
    clave = texto.removeprefix("-")
    if clave not in _POR_CLAVE:
        raise FiltroInvalido("orden", "no es una columna de la lista")
    return clave, descendente


def ordenar(
    filas: tuple[DescubiertoLeido, ...], clave: str, descendente: bool
) -> list[DescubiertoLeido]:
    """Ordena por la columna ``clave``; un valor ausente (sin precio antes, sin categoría) va
    siempre al final. El orden de la lectura desempata (estable)."""
    valor = _POR_CLAVE[clave].valor
    con = [f for f in filas if valor(f) is not None]
    sin = [f for f in filas if valor(f) is None]
    return sorted(con, key=valor, reverse=descendente) + sin  # type: ignore[arg-type]


def filtrar(
    filas: tuple[DescubiertoLeido, ...], elegidos: dict[str, str]
) -> tuple[DescubiertoLeido, ...]:
    """Las filas que cumplen todos los filtros elegidos (``q`` busca en nombre, modelo e ID)."""

    def cumple(d: DescubiertoLeido) -> bool:
        q = elegidos.get("q")
        if q is not None:
            donde = " ".join(x for x in (d.nombre, d.modelo, d.item_id) if x).casefold()
            if q.casefold() not in donde:
                return False
        if "pagina" in elegidos and d.categoria != elegidos["pagina"]:
            return False
        if "categoria" in elegidos:
            codigo = _SIN_CATEGORIA if d.categoria_oip is None else d.categoria_oip.codigo
            if codigo != elegidos["categoria"]:
                return False
        if "comercio" in elegidos and d.comercio.codigo != elegidos["comercio"]:
            return False
        return not ("seguimiento" in elegidos and d.seguimiento.codigo != elegidos["seguimiento"])

    return tuple(d for d in filas if cumple(d))


def _opciones(pares: list[tuple[str, str]], elegido: str | None) -> list[dict[str, Any]]:
    return [
        {"valor": valor, "texto": texto, "elegida": valor == elegido}
        for valor, texto in sorted(set(pares), key=lambda p: p[1].casefold())
    ]


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def descubiertos(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    al = p.al(solicitud)
    elegidos = {n: v for n in _FILTROS if (v := p.uno(n)) is not None}
    crudo_orden = p.uno("orden")
    clave, descendente = _leer_orden(crudo_orden)
    orden = f"-{clave}" if descendente else clave

    todas = _consultas(solicitud).descubiertos(al)
    filas = ordenar(filtrar(todas, elegidos), clave, descendente)

    pares: dict[str, list[str]] = {n: [v] for n, v in elegidos.items()}
    al_pedido = p.uno("al")
    extra = {"al": al_pedido} if al_pedido is not None else {}
    columnas = []
    for c in _COLUMNAS:
        actual = c.clave == clave
        # Primer clic: las cifras y la fecha de mayor a menor; el texto de la A a la Z.
        if actual:
            siguiente = c.clave if descendente else f"-{c.clave}"
        else:
            siguiente = f"-{c.clave}" if c.numerica or c.clave == "visto" else c.clave
        columnas.append(
            {
                "clave": c.clave,
                "encabezado": c.encabezado,
                "href": _url(_RUTA, pares, **extra, orden=siguiente),
                "aria_sort": ("descending" if descendente else "ascending") if actual else None,
                "numerica": c.numerica,
            }
        )
    contexto: dict[str, Any] = {
        "descubiertos": filas,
        "columnas": columnas,
        "cuantos": len(filas),
        "total": len(todas),
        "sin_descubiertos": textos.SIN_DESCUBIERTOS if not todas else _VACIO_CON_FILTROS,
        "ausente": textos.AUSENTE,
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_descubiertos_resultados.html", **contexto)
    else:
        ordenes = list(_ORDENES)
        if orden not in {v for v, _ in ordenes}:
            columna = _POR_CLAVE[clave].encabezado
            ordenes.append((orden, f"{columna} ({'mayor' if descendente else 'menor'} primero)"))
        activos = len(elegidos.keys() - {"q"})
        respuesta = _responder(
            solicitud,
            "descubiertos.html",
            activa="descubiertos",
            al=al_pedido or "",
            q=elegidos.get("q", ""),
            activos=activos,
            paginas=_opciones([(d.categoria, d.categoria) for d in todas], elegidos.get("pagina")),
            categorias=_opciones(
                [
                    (_SIN_CATEGORIA, "Sin categoría de OIP")
                    if d.categoria_oip is None
                    else (d.categoria_oip.codigo, d.categoria_oip.texto)
                    for d in todas
                ],
                elegidos.get("categoria"),
            ),
            comercios=_opciones(
                [(d.comercio.codigo, d.comercio.texto) for d in todas], elegidos.get("comercio")
            ),
            seguimientos=_opciones(
                [(d.seguimiento.codigo, d.seguimiento.texto) for d in todas],
                elegidos.get("seguimiento"),
            ),
            ordenes=[{"valor": v, "texto": t, "elegida": v == orden} for v, t in ordenes],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta
