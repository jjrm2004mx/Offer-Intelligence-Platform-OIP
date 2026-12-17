"""Pantalla Artículos (CMP-38 y CMP-39; design.md §10; mapa de pantallas §4): la lista de
artículos y la ficha de cada uno, con su gráfica de precio por comercio."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Categoria
from oip.lectura.columnas import COLUMNAS_ARTICULOS, iso_utc
from oip.lectura.filtros import CLAVES_ARTICULOS, ORDEN_ARTICULOS, FiltroArticulos, FiltroInvalido
from oip.lectura.modelos import (
    DetalleArticulo,
    PublicacionLeida,
    ReferenciasLeidas,
    SerieDisponibilidad,
)
from oip.web.api import _P_ARTICULOS, _existe, _uuid
from oip.web.busqueda import busqueda_rapida, busquedas, codigo_para_buscar, marca_y_modelo
from oip.web.grafica import grafica_de_precios
from oip.web.vistas._comun import (
    _consultas,
    _de_enum,
    _es_fragmento,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _tabla,
    _url,
    dominio_amazon,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/articulos"
_RUTA_API = "/api/v1/articulos"
_P_PANTALLA = _P_ARTICULOS - {"formato"}
_P_FICHA = frozenset({"rango", "comercio", "al"})
_VACIO = "Sin artículos con estos filtros"
_ORDENES = (
    ("-visto", "Visto más reciente"),
    ("nombre", "Nombre"),
    ("-descuento", "Mejor descuento real"),
)
# "descuento" no tiene columna propia: no lleva ``aria-sort``.
_COLUMNA_DE_ORDEN = {"visto": "visto", "nombre": "nombre"}
_CLAVES_NUMERICAS = frozenset({"comercios", "precio_mas_bajo"})
_MULTIPLES = (("categoria", "categorias"), ("comercio", "comercios"))
_CASILLAS = (
    ("con_oportunidad", "Con oportunidad abierta"),
    ("en_revision", "En revisión manual"),
)
_RANGOS = (7, 30, 60, 90)
# DEC-357: qué búsqueda va junto a cada clase de identificador en la ficha.
_POR_CLASE = {"gtin": "código de barras", "brand_model": "marca y modelo"}
_RANGO_POR_OMISION = 60


# --- Lista -----------------------------------------------------------------------------------


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def articulos(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    filtro = FiltroArticulos(
        texto=p.uno("q"),
        categorias=p.varios("categoria"),
        comercios=p.varios("comercio"),
        con_oportunidad=p.booleano("con_oportunidad"),
        en_revision=p.booleano("en_revision"),
    )
    orden = p.orden(ORDEN_ARTICULOS, CLAVES_ARTICULOS)
    pedido = p.pagina(solicitud)
    al_pedido = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    if filtro.texto is not None:
        pares["q"] = [p.uno("q") or ""]
    for parametro, campo in _MULTIPLES:
        valores = getattr(filtro, campo)
        if valores:
            pares[parametro] = sorted(valores)
    for nombre in ("con_oportunidad", "en_revision", "limite"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    pares["orden"] = [orden.texto]

    consultas = _consultas(solicitud)
    pagina = consultas.articulos(filtro, orden, pedido, al_pedido)
    al = iso_utc(pagina.al)
    siguiente = _url(_RUTA, pares, al=al, despues_de=pagina.siguiente) if pagina.siguiente else None
    tabla = _tabla(
        COLUMNAS_ARTICULOS,
        pagina.filas,
        orden,
        _VACIO,
        siguiente,
        columna_de_orden=_COLUMNA_DE_ORDEN,
        numericas=_CLAVES_NUMERICAS,
        enlace=lambda fila: f"{_RUTA}/{fila.id}",
        columna_enlace="nombre",
        externos=_externos,
    )
    contexto: dict[str, Any] = {
        "tabla": tabla,
        "cuantas": len(pagina.filas),
        "exportar": _url(_RUTA_API, pares, al=al, formato="csv"),
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_articulos_resultados.html", **contexto)
    else:
        comercios = [(c.codigo, c.texto) for c in consultas.comercios()]
        respuesta = _responder(
            solicitud,
            "articulos.html",
            activa="articulos",
            al=al,
            q=p.uno("q") or "",
            grupos=[
                _grupo_de_chips("categoria", "Categoría", _de_enum(Categoria), filtro.categorias),
                _grupo_de_chips("comercio", "Comercio", comercios, filtro.comercios),
            ],
            casillas=[
                {"parametro": nombre, "texto": texto, "marcada": p.uno(nombre) == "true"}
                for nombre, texto in _CASILLAS
            ],
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


def _externos(fila: Any) -> tuple[tuple[str, str], ...]:
    """DEC-357: debajo del nombre, el comercio del precio más bajo y el atajo "Buscar"."""
    salida: list[tuple[str, str]] = []
    comercio = enlace_seguro(getattr(fila, "enlace_comercio", None))
    if comercio is not None and fila.comercio_mas_bajo is not None:
        salida.append((fila.comercio_mas_bajo.texto, comercio))
    buscar = busqueda_rapida(fila.nombre, fila.identificadores)
    if buscar is not None:
        salida.append(("Buscar", buscar))
    return tuple(salida)


# --- Ficha -----------------------------------------------------------------------------------


def _rango(p: _Formulario) -> int:
    crudo = p.uno("rango")
    if crudo is None:
        return _RANGO_POR_OMISION
    if crudo not in {str(r) for r in _RANGOS}:
        raise FiltroInvalido("rango", "debe ser 7, 30, 60 o 90")
    return int(crudo)


def _referencias(publicaciones: tuple[PublicacionLeida, ...]) -> ReferenciasLeidas | None:
    """Las de la publicación cuya última evaluación es la más reciente; ``None`` si ninguna
    tiene evaluación (o la más reciente no guardó referencias)."""
    evaluadas = [p for p in publicaciones if p.ultima_evaluacion is not None]
    if not evaluadas:
        return None
    reciente = max(evaluadas, key=lambda p: p.ultima_evaluacion.evaluada.utc)  # type: ignore[union-attr]
    return reciente.referencias


def _iso(instante: datetime) -> str:
    """Como ``iso_utc``, pero de un ``datetime``."""
    return instante.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _etiqueta(comercio: Any, sucursal: str | None) -> str:
    return f"{comercio.texto} · {sucursal}" if sucursal else comercio.texto


def _franjas(series: tuple[SerieDisponibilidad, ...]) -> list[dict[str, Any]]:
    return [
        {
            "etiqueta": _etiqueta(s.comercio, s.sucursal),
            "puntos": sorted(s.puntos, key=lambda d: d.observada.utc),
        }
        for s in series
        if s.puntos
    ]


def _comercios_de(modelo: DetalleArticulo) -> list[tuple[str, str]]:
    vistos: dict[str, str] = {}
    for publicacion in modelo.publicaciones:
        vistos.setdefault(publicacion.comercio.codigo, publicacion.comercio.texto)
    return sorted(vistos.items(), key=lambda par: par[1])


@router.get(_RUTA + "/{id_texto}", include_in_schema=False)
@_pantalla
def articulo(solicitud: Request, id_texto: str) -> Response:
    p = _Formulario(solicitud, _P_FICHA)
    rango = _rango(p)
    comercio = p.uno("comercio")
    al = p.al(solicitud)
    id_: UUID = _uuid(id_texto)
    consultas = _consultas(solicitud)
    modelo: DetalleArticulo = _existe(consultas.articulo(id_, al))
    desde, hasta = al - timedelta(days=rango), al
    precios = _existe(consultas.precios(id_, desde, hasta, comercio, al))
    disponibilidad = _existe(consultas.disponibilidad(id_, desde, hasta, comercio, al))
    amazon = _existe(consultas.amazon(id_, desde, hasta, al))
    capturas = _existe(consultas.capturas(id_, al))

    # Las fechas cortas del eje x salen en la zona de PAR-01 (si está configurada).
    zona = solicitud.app.state.zona
    local = ZoneInfo(zona) if zona is not None else UTC
    grafica = grafica_de_precios(
        precios,
        _referencias(modelo.publicaciones),
        desde.astimezone(local),
        hasta.astimezone(local),
    )

    al_texto = _iso(al)
    ruta = f"{_RUTA}/{modelo.id}"
    base = {"comercio": [comercio]} if comercio is not None else {}
    rangos = [
        {
            "dias": r,
            "href": _url(ruta, {**base, "rango": [str(r)]}, al=al_texto),
            "activo": r == rango,
        }
        for r in _RANGOS
    ]
    evaluaciones = sorted(modelo.evaluaciones, key=lambda e: e.evaluada.utc, reverse=True)
    # DEC-357: cada identificador como se lee y se busca, con sus búsquedas.
    dominio = dominio_amazon(consultas)
    identificadores = []
    for ident in modelo.identificadores:
        if ident.clase.codigo == "gtin":
            valor = codigo_para_buscar(ident.valor)
        elif ident.clase.codigo == "brand_model":
            valor = marca_y_modelo(ident.valor, modelo.nombre)
        else:
            valor = ident.valor
        identificadores.append(
            {
                "clase": ident.clase.texto,
                "valor": valor,
                "busquedas": [
                    b
                    for b in busquedas(modelo.nombre, (ident,), dominio)
                    if b.por == _POR_CLASE.get(ident.clase.codigo)
                ],
            }
        )
    return _responder(
        solicitud,
        "articulo.html",
        activa="articulos",
        a=modelo,
        identificadores=identificadores,
        rango=rango,
        rangos=rangos,
        al=al_texto,
        comercio=comercio,
        comercios=_comercios_de(modelo),
        grafica=grafica,
        publicaciones=[
            {
                "p": pub,
                "etiqueta": _etiqueta(pub.comercio, pub.sucursal),
                "enlace": enlace_seguro(pub.enlace),
            }
            for pub in modelo.publicaciones
        ],
        franjas=_franjas(disponibilidad),
        amazon=sorted(amazon, key=lambda punto: punto.observada.utc, reverse=True),
        capturas=capturas,
        evaluaciones=evaluaciones,
    )
