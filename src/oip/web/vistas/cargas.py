"""Pantallas Cargas y detalle de una carga (CMP-38; design.md §4 y §10): qué archivos entraron,
cuántos renglones se cargaron, se rechazaron o se repitieron, y por qué.

Nunca se muestra el contenido de un renglón: solo lo que trae el modelo de lectura (DEC-181,
DEC-250).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura.columnas import COLUMNAS_CARGAS, COLUMNAS_RECHAZOS, iso_utc
from oip.lectura.filtros import FiltroCargas
from oip.web.api import _P_CARGAS, _coincide, _existe, _motivo_de_rechazo, _uuid
from oip.web.vistas._comun import (
    _consultas,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _tabla,
    _url,
)

router = APIRouter()

_RUTA = "/cargas"
_RUTA_API = "/api/v1/cargas"
_P_PANTALLA = _P_CARGAS - {"formato"}
_VACIO = "Sin cargas con estos filtros"
_VACIO_RECHAZOS = "Sin renglones rechazados"
_FORMATOS = (("jsonl", "JSONL"), ("csv", "CSV"))
_CLAVES_NUMERICAS = frozenset({"duracion_segundos", "cargados", "rechazados", "duplicados"})


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def cargas(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    zona = solicitud.app.state.zona
    filtro = FiltroCargas(
        desde=p.instante("desde", zona, fin=False),
        hasta=p.instante("hasta", zona, fin=True),
        con_rechazos=p.booleano("con_rechazos"),
        formatos=p.varios("formato_archivo"),
    )
    pedido = p.pagina(solicitud)
    al_pedido = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    for nombre in ("desde", "hasta", "con_rechazos", "limite"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    if filtro.formatos:
        pares["formato_archivo"] = sorted(filtro.formatos)

    consultas = _consultas(solicitud)
    pagina = consultas.cargas(filtro, pedido, al_pedido)
    al = iso_utc(pagina.al)
    siguiente = _url(_RUTA, pares, al=al, despues_de=pagina.siguiente) if pagina.siguiente else None
    tabla = _tabla(
        COLUMNAS_CARGAS,
        pagina.filas,
        None,
        _VACIO,
        siguiente,
        columna_de_orden={},
        numericas=_CLAVES_NUMERICAS,
        enlace=lambda fila: f"{_RUTA}/{fila.id}",
        columna_enlace="archivo",
    )
    contexto: dict[str, Any] = {
        "tabla": tabla,
        "exportar": _url(_RUTA_API, pares, al=al, formato="csv"),
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_cargas_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "cargas.html",
            activa="cargas",
            al=al,
            grupos=[_grupo_de_chips("formato_archivo", "Formato", _FORMATOS, filtro.formatos)],
            con_rechazos=filtro.con_rechazos is True,
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


@router.get(f"{_RUTA}/{{id_texto}}", include_in_schema=False)
@_pantalla
def carga(solicitud: Request, id_texto: str) -> Response:
    p = _Formulario(solicitud, frozenset({"motivo"}))
    motivo = _motivo_de_rechazo(p)
    id_ = _uuid(id_texto)
    detalle = _existe(_consultas(solicitud).carga(id_))
    filas = tuple(
        sorted(
            (r for r in detalle.rechazos if motivo is None or _coincide(r, motivo)),
            key=lambda r: r.renglon,
        )
    )
    tabla = _tabla(
        COLUMNAS_RECHAZOS,
        filas,
        None,
        _VACIO_RECHAZOS,
        columna_de_orden={},
        numericas=frozenset({"renglon"}),
    )
    consulta_csv = {"formato": "csv", **({"motivo": motivo} if motivo is not None else {})}
    return _responder(
        solicitud,
        "carga.html",
        activa="cargas",
        c=detalle.carga,
        motivos=[
            {
                "texto": m.texto,
                "cantidad": cantidad,
                "href": f"{_RUTA}/{id_}?{urlencode({'motivo': m.codigo})}",
                "activo": m.codigo == motivo,
            }
            for m, cantidad in detalle.rechazados_por_motivo
        ],
        todos=f"{_RUTA}/{id_}",
        hay_filtro=motivo is not None,
        tabla=tabla,
        exportar=f"{_RUTA_API}/{id_}/rechazos?{urlencode(consulta_csv)}",
        evaluaciones=detalle.evaluaciones,
    )
