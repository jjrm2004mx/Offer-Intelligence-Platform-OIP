"""Pantallas Cargas y detalle de una carga (CMP-38, DEC-360; design.md §4 y §10): qué archivos
entraron, cuántos renglones se cargaron, se rechazaron o se repitieron, por qué, y qué se evaluó
con ellos.

Nunca se muestra el contenido de un renglón: solo lo que trae el modelo de lectura (DEC-181,
DEC-250).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura.columnas import iso_utc
from oip.lectura.filtros import FiltroCargas
from oip.web.api import _P_CARGAS, _coincide, _existe, _motivo_de_rechazo, _uuid
from oip.web.vistas._comun import (
    _consultas,
    _elegidos,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
)

router = APIRouter()

_RUTA = "/cargas"
_RUTA_API = "/api/v1/cargas"
_P_PANTALLA = _P_CARGAS - {"formato"}
_VACIO = "Sin cargas con estos filtros"
_FORMATOS = (("jsonl", "JSONL"), ("csv", "CSV"))
# Las lecturas que entrega el Worker llegan con el identificador de su trabajo por nombre
# (``oip.ingesta.recepcion``): en la pantalla se dice qué son.
_DEL_WORKER = re.compile(r"worker-[0-9a-f-]{27}([0-9a-f]{9})\.jsonl")
_COLUMNAS = (
    ("archivo", "Archivo", False),
    ("cargados", "Cargados", True),
    ("rechazados", "Rechazados", True),
    ("duplicados", "Duplicados", True),
    ("version_configuracion", "Configuración", False),
    ("inicio", "Cuándo", False),
)


def _nombre(archivo: str) -> tuple[str, str | None]:
    """El nombre de una carga en la pantalla y, si no es el del archivo, su referencia corta."""
    del_worker = _DEL_WORKER.fullmatch(archivo)
    if del_worker is None:
        return archivo, None
    return "Lectura del Worker", f"…{del_worker[1]}"


def _duracion(segundos: int | None) -> str | None:
    """ "45 s", "12 min", "1 h 5 min"; ``None`` si la carga no ha terminado."""
    if segundos is None:
        return None
    if segundos < 60:
        return f"{segundos} s" if segundos > 0 else "menos de 1 s"
    horas, minutos = divmod(segundos // 60, 60)
    return " ".join(f"{n} {unidad}" for n, unidad in ((horas, "h"), (minutos, "min")) if n)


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

    pagina = _consultas(solicitud).cargas(filtro, pedido, al_pedido)
    al = iso_utc(pagina.al)
    grupos = [_grupo_de_chips("formato_archivo", "Formato", _FORMATOS, filtro.formatos)]
    con_rechazos = filtro.con_rechazos is True
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "titulos_de_tabla": _titulos_de(_COLUMNAS, None),
        "filas": [
            {"c": f, "nombre": _nombre(f.archivo), "duracion": _duracion(f.duracion_segundos)}
            for f in pagina.filas
        ],
        "elegidos": _elegidos(
            _RUTA,
            pares,
            grupos,
            (
                ("desde", "Desde {}"),
                ("hasta", "Hasta {}"),
                *((("con_rechazos", "Con rechazos"),) if con_rechazos else ()),
            ),
            al=al,
        ),
        "limpiar": _RUTA,
        "sin_cargas": _VACIO,
        "siguiente_href": _url(_RUTA, pares, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None,
        "exportar": _url(_RUTA_API, pares, al=al, formato="csv"),
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_cargas_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "cargas.html",
            activa="cargas",
            al=al,
            grupos=grupos,
            casilla_de_rechazos={
                "parametro": "con_rechazos",
                "texto": "Con rechazos",
                "marcada": con_rechazos,
            },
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
    # Con el instante de la página, "hace…" cuenta desde ahora y no desde que terminó la carga.
    detalle = _existe(_consultas(solicitud).carga(id_, al=p.al(solicitud)))
    consulta_csv = {"formato": "csv", **({"motivo": motivo} if motivo is not None else {})}
    return _responder(
        solicitud,
        "carga.html",
        activa="cargas",
        c=detalle.carga,
        nombre=_nombre(detalle.carga.archivo)[0],
        duracion=_duracion(detalle.carga.duracion_segundos),
        pestanas=[
            {
                "texto": "Todos",
                "href": f"{_RUTA}/{id_}",
                "activa": motivo is None,
                "cuenta": len(detalle.rechazos),
            },
            *(
                {
                    "texto": m.texto,
                    "href": f"{_RUTA}/{id_}?{urlencode({'motivo': m.codigo})}",
                    "activa": m.codigo == motivo,
                    "cuenta": cantidad,
                }
                for m, cantidad in detalle.rechazados_por_motivo
            ),
        ],
        rechazos=sorted(
            (r for r in detalle.rechazos if motivo is None or _coincide(r, motivo)),
            key=lambda r: r.renglon,
        ),
        hay_rechazos=bool(detalle.rechazos),
        exportar=f"{_RUTA_API}/{id_}/rechazos?{urlencode(consulta_csv)}",
        evaluaciones=detalle.evaluaciones,
    )
