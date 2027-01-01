"""Pantalla Descubiertos (T77, DEC-355; DEC-358, DEC-360, DEC-382): lo que la fuente externa vio en
las páginas de ofertas y llega al descuento mínimo de su comercio, y en qué va su seguimiento.

La lectura entrega la lista completa (hasta ``MAX_DESCUBIERTOS`` de cada comercio, lo último
visto primero); aquí solo se filtra, se cuenta y se ordena lo que ya viene armado: ningún monto
ni porcentaje se calcula. Por omisión, lo visto más recientemente va arriba. Las columnas se
ordenan con su encabezado y los demás datos, desde el menú "Orden". Se pintan de ``limite`` en
``limite``: "Ver más" alarga la misma lista.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.lectura.filtros import FiltroInvalido
from oip.lectura.modelos import DescubiertoLeido
from oip.web.api import _SOLO_AL
from oip.web.busqueda import atajos
from oip.web.vistas._comun import (
    _consultas,
    _elegidos,
    _es_fragmento,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/descubiertos"
_SIN_CATEGORIA = "ninguna"
_MULTIPLES = ("categoria", "pagina", "comercio")
_FILTROS = ("q", *_MULTIPLES, "seguimiento")
_P_PANTALLA = _SOLO_AL | frozenset({*_FILTROS, "orden", "limite"})
_ORDEN_POR_OMISION = "-visto"
_VACIO_CON_FILTROS = "Sin descubiertos con estos filtros"


@dataclass(frozen=True, slots=True)
class _Columna:
    clave: str
    encabezado: str
    valor: Callable[[DescubiertoLeido], Any]
    numerica: bool = False
    # Si tiene su propia columna; si no, se ordena desde el menú.
    en_tabla: bool = True


def _texto(valor: str | None) -> str | None:
    return None if valor is None else valor.casefold()


_COLUMNAS = (
    _Columna("producto", "Producto", lambda d: _texto(d.nombre)),
    _Columna("ahora", "Precio", lambda d: d.precio_actual.valor, True),
    _Columna(
        "descuento",
        "Descuento anunciado",
        lambda d: None if d.descuento is None else d.descuento.valor,
        True,
    ),
    _Columna(
        "categoria",
        "Categoría",
        lambda d: None if d.categoria_oip is None else _texto(d.categoria_oip.texto),
    ),
    _Columna("seguimiento", "Seguimiento", lambda d: _texto(d.seguimiento.texto)),
    _Columna("visto", "Visto", lambda d: d.visto.utc),
    _Columna("comercio", "Comercio", lambda d: _texto(d.comercio.texto), en_tabla=False),
    _Columna("pagina", "Página", lambda d: _texto(d.categoria), en_tabla=False),
    _Columna(
        "antes",
        "Precio de antes",
        lambda d: None if d.precio_anterior is None else d.precio_anterior.valor,
        True,
        False,
    ),
    _Columna("veces", "Veces visto", lambda d: d.veces, True, False),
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
# En qué va cada producto, en el orden en que avanza: su pestaña y su texto corto en la lista
# (DEC-360; el texto completo de ``SEGUIMIENTO_DESCUBIERTO`` va al pasar el cursor).
_PASOS = (
    ("CON_OBSERVACION", "Con precio leído", "Con precio leído"),
    ("EN_SEGUIMIENTO", "En seguimiento", "En seguimiento"),
    ("PASA_FILTRO", "Por leer", "Por leer"),
    ("NO_PASA", "No pasan el filtro", "No pasa el filtro"),
    ("SIN_CATEGORIA", "Sin categoría", "Sin categoría"),
    # Aparte de "Todos": solo sale en su pestaña (DEC-385).
    ("HISTORICO", "Histórico", "Ya no aparece"),
)
_CORTO = {codigo: corto for codigo, _, corto in _PASOS}


def _leer_orden(crudo: str | None) -> tuple[str, bool]:
    """``(clave, descendente)``; una clave que no existe es ``400``."""
    texto = crudo or _ORDEN_POR_OMISION
    descendente = texto.startswith("-")
    clave = texto.removeprefix("-")
    if clave not in _POR_CLAVE:
        raise FiltroInvalido("orden", "no es una columna de la lista")
    return clave, descendente


def _leer_limite(crudo: str | None, paso: int) -> int:
    if crudo is None:
        return paso
    if not (crudo.isascii() and crudo.isdigit() and len(crudo) <= 4) or int(crudo) < 1:
        raise FiltroInvalido("limite", "debe ser un entero entre 1 y 9999")
    return int(crudo)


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
    filas: tuple[DescubiertoLeido, ...], elegidos: dict[str, frozenset[str]]
) -> tuple[DescubiertoLeido, ...]:
    """Las filas que cumplen todos los filtros elegidos, con cualquiera de los valores de cada
    uno (``q`` busca en nombre, modelo e ID)."""

    def cumple(d: DescubiertoLeido) -> bool:
        datos = {
            "pagina": d.categoria,
            "categoria": _SIN_CATEGORIA if d.categoria_oip is None else d.categoria_oip.codigo,
            "comercio": d.comercio.codigo,
            "seguimiento": d.seguimiento.codigo,
        }
        donde = " ".join(x for x in (d.nombre, d.modelo, d.item_id) if x).casefold()
        if d.seguimiento.codigo == "HISTORICO" and "seguimiento" not in elegidos:
            return False
        return all(
            any(v.casefold() in donde for v in valores)
            if nombre == "q"
            else datos[nombre] in valores
            for nombre, valores in elegidos.items()
        )

    return tuple(d for d in filas if cumple(d))


def _opciones(pares: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Las opciones de un filtro: los valores que hay en la lista, de la A a la Z."""
    return sorted(set(pares), key=lambda p: p[1].casefold())


def _pestanas(
    todas: tuple[DescubiertoLeido, ...],
    elegidos: dict[str, frozenset[str]],
    pares: dict[str, list[str]],
    extra: dict[str, str],
) -> list[dict[str, Any]]:
    """Todos y cada paso del seguimiento, con su cuenta bajo los demás filtros."""
    resto = {k: v for k, v in elegidos.items() if k != "seguimiento"}
    pasos = {codigo for codigo, _, _ in _PASOS}
    cuentas = Counter(
        d.seguimiento.codigo for d in filtrar(todas, {**resto, "seguimiento": frozenset(pasos)})
    )
    base = {k: v for k, v in pares.items() if k != "seguimiento"}
    elegido = elegidos.get("seguimiento", frozenset())
    return [
        {
            "texto": "Todos",
            "href": _url(_RUTA, base, **extra),
            "activa": not elegido,
            "cuenta": sum(cuentas.values()) - cuentas["HISTORICO"],
        },
        *(
            {
                "texto": texto,
                "href": _url(_RUTA, {**base, "seguimiento": [codigo]}, **extra),
                "activa": elegido == {codigo},
                "cuenta": cuentas[codigo],
            }
            for codigo, texto, _ in _PASOS
            if cuentas[codigo] or codigo in elegido
        ),
    ]


def _encabezados(
    pares: dict[str, list[str]], extra: dict[str, str], clave: str, descendente: bool
) -> list[dict[str, Any]]:
    """Las columnas de la tabla con el enlace que las ordena. Primer clic: las cifras y la fecha
    de mayor a menor; el texto, de la A a la Z."""
    sin_orden = {k: v for k, v in pares.items() if k != "orden"}
    titulos = []
    for c in _COLUMNAS:
        if not c.en_tabla:
            continue
        actual = c.clave == clave
        baja = not descendente if actual else c.numerica or c.clave == "visto"
        siguiente = f"-{c.clave}" if baja else c.clave
        titulos.append(
            {
                "clave": c.clave,
                "encabezado": c.encabezado,
                "num": c.numerica,
                "href": _url(_RUTA, sin_orden, **extra, orden=siguiente),
                "aria_sort": ("descending" if descendente else "ascending") if actual else None,
            }
        )
    return titulos


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def descubiertos(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    al = p.al(solicitud)
    elegidos = {n: v for n in _FILTROS if (v := p.varios(n))}
    crudo_orden = p.uno("orden")
    clave, descendente = _leer_orden(crudo_orden)
    orden = f"-{clave}" if descendente else clave
    paso = int(solicitud.app.state.ajustes.limite)
    limite = _leer_limite(p.uno("limite"), paso)

    todas = _consultas(solicitud).descubiertos(al)
    filas = ordenar(filtrar(todas, elegidos), clave, descendente)

    pares: dict[str, list[str]] = {n: sorted(v) for n, v in elegidos.items()}
    if crudo_orden is not None:
        pares["orden"] = [orden]
    al_pedido = p.uno("al")
    extra = {"al": al_pedido} if al_pedido is not None else {}
    grupos = [
        _grupo_de_chips(
            "categoria",
            "Categoría",
            _opciones(
                [
                    (_SIN_CATEGORIA, "Sin categoría de OIP")
                    if d.categoria_oip is None
                    else (d.categoria_oip.codigo, d.categoria_oip.texto)
                    for d in todas
                ]
            ),
            elegidos.get("categoria", frozenset()),
        ),
        _grupo_de_chips(
            "pagina",
            "Página",
            _opciones([(d.categoria, d.categoria) for d in todas]),
            elegidos.get("pagina", frozenset()),
        ),
        _grupo_de_chips(
            "comercio",
            "Comercio",
            _opciones([(d.comercio.codigo, d.comercio.texto) for d in todas]),
            elegidos.get("comercio", frozenset()),
        ),
    ]
    dominio_amazon = solicitud.app.state.dominio_amazon
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "filas": [
            {
                "d": d,
                "enlace": enlace_seguro(d.url),
                "atajos": atajos(None, d.modelo or d.nombre, dominio_amazon),
                "en_que_va": _CORTO.get(d.seguimiento.codigo, d.seguimiento.texto),
                # Ya tiene precio leído: su ficha se encuentra por el modelo.
                "ficha": _url("/articulos", {"q": [d.modelo]})
                if d.modelo and d.seguimiento.codigo == "CON_OBSERVACION"
                else None,
            }
            for d in filas[:limite]
        ],
        "titulos_de_tabla": _encabezados(pares, extra, clave, descendente),
        "pestanas": _pestanas(todas, elegidos, pares, extra),
        "elegidos": _elegidos(_RUTA, pares, grupos, (("q", "“{}”"),), **extra),
        "limpiar": _RUTA,
        "cuantos": len(filas),
        "ver_mas": _url(_RUTA, pares, **extra, limite=str(limite + paso))
        if len(filas) > limite
        else None,
        "faltan": min(paso, len(filas) - limite),
        "total": len(todas),
        "sin_descubiertos": textos.SIN_DESCUBIERTOS if not todas else _VACIO_CON_FILTROS,
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_descubiertos_resultados.html", **contexto)
    else:
        ordenes = list(_ORDENES)
        if orden not in {v for v, _ in ordenes}:
            columna = _POR_CLAVE[clave].encabezado
            ordenes.append((orden, f"{columna} ({'mayor' if descendente else 'menor'} primero)"))
        respuesta = _responder(
            solicitud,
            "descubiertos.html",
            activa="descubiertos",
            al=al_pedido or "",
            q=p.uno("q") or "",
            seguimiento=p.uno("seguimiento") or "",
            # Un filtro de una sola opción no filtra nada: no se pinta.
            grupos=[g for g in grupos if len(g["opciones"]) > 1],
            ordenes=[{"valor": v, "texto": t, "elegida": v == orden} for v, t in ordenes],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta
