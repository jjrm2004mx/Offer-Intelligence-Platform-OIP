"""Detalle "cómo se evaluó" de una evaluación (CMP-38; design.md §10)."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Resultado
from oip.lectura.desglose import desglose
from oip.lectura.modelos import DetalleEvaluacion
from oip.web.api import _existe, _uuid
from oip.web.busqueda import busquedas
from oip.web.vistas._comun import (
    _consultas,
    _Formulario,
    _pantalla,
    _responder,
    dominio_amazon,
    enlace_seguro,
)

router = APIRouter()

_CON_CANAL_ELEGIDO = frozenset({Resultado.NIVEL_ASIGNADO.value, Resultado.SIN_NIVEL.value})


@router.get("/evaluaciones/{id_texto}", include_in_schema=False)
@_pantalla
def detalle(solicitud: Request, id_texto: str) -> Response:
    parametros = _Formulario(solicitud, frozenset({"al"}))
    al = parametros.fecha("al")
    id_ = _uuid(id_texto)
    consultas = _consultas(solicitud)
    modelo: DetalleEvaluacion = _existe(
        consultas.evaluacion(id_, al=al) if al is not None else consultas.evaluacion(id_)
    )
    mezcla = (
        modelo.canal_del_nivel is not None
        and modelo.canal_elegido is not None
        and modelo.canal_del_nivel.codigo != modelo.canal_elegido.codigo
    )
    rechazada = modelo.resultado.codigo == Resultado.RECHAZADA_VALIDACION.value
    # DEC-340: el desglose se recalcula de la entrada; una falla del puerto es un 500 normal.
    cifras = None if rechazada else desglose(consultas.entrada(id_), modelo)
    # Los enlaces a otras evaluaciones conservan el instante que se pidió.
    sufijo = f"?{urlencode({'al': parametros.uno('al')})}" if al is not None else ""
    # DEC-357: buscar el artículo; la primera de cada sitio (por código de barras si lo hay).
    todas = (
        ()
        if rechazada
        else busquedas(
            modelo.producto,
            getattr(modelo, "identificadores", ()),
            dominio_amazon(consultas),
        )
    )
    buscar_google = next((b for b in todas if b.donde == "Google"), None)
    buscar_amazon = next((b for b in todas if b.donde == "Amazon"), None)
    return _responder(
        solicitud,
        "detalle.html",
        activa="",
        d=modelo,
        rechazada=rechazada,
        desglose=cifras,
        elegido_visible=modelo.resultado.codigo in _CON_CANAL_ELEGIDO,
        mezcla=mezcla,
        enlace=enlace_seguro(modelo.enlace_comercio),
        enlace_amazon=enlace_seguro(modelo.enlace_amazon),
        buscar_google=buscar_google,
        buscar_amazon=buscar_amazon,
        sufijo=sufijo,
    )
