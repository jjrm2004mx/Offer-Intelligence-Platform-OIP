"""Pantalla Revisión manual (CMP-38; design.md §4 y §10): la cola de publicaciones cuya evaluación
vigente quedó en ``REVISION_MANUAL``, con lo que haría falta para resolverlas."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Canal, Categoria, Motivo
from oip.lectura.columnas import COLUMNAS_REVISION, iso_utc
from oip.lectura.filtros import CLAVES_REVISION, ORDEN_REVISION, FiltroRevision
from oip.web.api import _P_REVISION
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
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/revision-manual"
_RUTA_API = "/api/v1/revision-manual"
_P_PANTALLA = _P_REVISION - {"formato"}
_VACIO = "Nada en revisión manual"
_ORDENES = (
    ("nivel_calculado,desde", "Nivel calculado y antigüedad"),
    ("desde", "Más antigua primero"),
    ("-evaluada", "Más reciente"),
)
_COLUMNA_DE_ORDEN = {"nivel_calculado": "nivel_calculado", "desde": "desde", "evaluada": "evaluada"}
_CLAVES_NUMERICAS = frozenset({"precio"})
# Parámetro de la pantalla -> campo del filtro.
_MULTIPLES = (
    ("motivo", "motivos"),
    ("comercio", "comercios"),
    ("categoria", "categorias"),
    ("canal_por_revisar", "canales_por_revisar"),
)


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def revision_manual(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    filtro = FiltroRevision(
        motivos=p.varios("motivo"),
        comercios=p.varios("comercio"),
        categorias=p.varios("categoria"),
        canales_por_revisar=p.varios("canal_por_revisar"),
    )
    orden = p.orden(ORDEN_REVISION, CLAVES_REVISION)
    pedido = p.pagina(solicitud)
    al_pedido = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    for parametro, campo in _MULTIPLES:
        valores = getattr(filtro, campo)
        if valores:
            pares[parametro] = sorted(valores)
    limite = p.uno("limite")
    if limite is not None:
        pares["limite"] = [limite]
    pares["orden"] = [orden.texto]

    consultas = _consultas(solicitud)
    pagina = consultas.revision_manual(filtro, orden, pedido, al_pedido)
    al = iso_utc(pagina.al)
    siguiente = _url(_RUTA, pares, al=al, despues_de=pagina.siguiente) if pagina.siguiente else None
    tabla = _tabla(
        COLUMNAS_REVISION,
        pagina.filas,
        orden,
        _VACIO,
        siguiente,
        columna_de_orden=_COLUMNA_DE_ORDEN,
        numericas=_CLAVES_NUMERICAS,
        enlace=lambda fila: f"/evaluaciones/{fila.id}",
        enlace_comercio=lambda fila: enlace_seguro(fila.enlace_comercio),
    )
    contexto: dict[str, Any] = {
        "tabla": tabla,
        "cuantas": len(pagina.filas),
        "exportar": _url(_RUTA_API, pares, al=al, formato="csv"),
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_revision_resultados.html", **contexto)
    else:
        comercios = [(c.codigo, c.texto) for c in consultas.comercios()]
        respuesta = _responder(
            solicitud,
            "revision.html",
            activa="revision_manual",
            al=al,
            grupos=[
                _grupo_de_chips("motivo", "Motivo", _de_enum(Motivo), filtro.motivos),
                _grupo_de_chips("comercio", "Comercio", comercios, filtro.comercios),
                _grupo_de_chips("categoria", "Categoría", _de_enum(Categoria), filtro.categorias),
                _grupo_de_chips(
                    "canal_por_revisar",
                    "Canal por revisar",
                    _de_enum(Canal),
                    filtro.canales_por_revisar,
                ),
            ],
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta
