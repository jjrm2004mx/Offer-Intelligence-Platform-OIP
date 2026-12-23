"""Pantalla Revisión manual (CMP-38, DEC-360; design.md §4 y §10): la cola de publicaciones cuya
evaluación vigente quedó en ``REVISION_MANUAL``: por qué está ahí, qué la resolvería, el nivel que
alcanzaría y lo que deja en cada canal. El CSV trae todas las columnas de CTR-10."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Canal, Categoria, Motivo, Resultado
from oip.lectura.columnas import iso_utc
from oip.lectura.filtros import CLAVES_REVISION, ORDEN_REVISION, FiltroRevision
from oip.lectura.modelos import FilaRevision
from oip.web.api import _P_REVISION
from oip.web.vistas._comun import (
    _consultas,
    _de_enum,
    _elegidos,
    _es_fragmento,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/revision-manual"
_RUTA_API = "/api/v1/revision-manual"
_P_PANTALLA = _P_REVISION - {"formato"}
_VACIO = "Nada en revisión manual"
_ORDENES = (
    ("nivel_calculado,desde", "Nivel más alto primero"),
    ("desde", "Más antigua primero"),
    ("-evaluada", "Evaluada más reciente"),
)
_COLUMNAS = (
    ("producto", "Producto", False),
    ("precio", "Precio", True),
    ("motivo", "Por qué está aquí", False),
    ("nivel_calculado", "Si se resuelve", False),
    ("ganancia", "Ganaría por unidad", True),
    ("desde", "Desde", False),
)
_COLUMNA_DE_ORDEN = {"evaluada": "desde"}
# Solo los motivos que llevan aquí: los demás nunca tendrían resultados.
_MOTIVOS = [(m, t) for m, t in _de_enum(Motivo) if Motivo(m).lleva_a is Resultado.REVISION_MANUAL]
# Parámetro de la pantalla -> campo del filtro.
_MULTIPLES = (
    ("motivo", "motivos"),
    ("comercio", "comercios"),
    ("categoria", "categorias"),
    ("canal_por_revisar", "canales_por_revisar"),
)


def _ganancias(fila: FilaRevision) -> list[tuple[str, str]]:
    """``(cifra, dónde)`` de cada canal con ganancia calculada, la mayor primero."""
    con = [
        (c.margen_ajustado, donde)
        for c, donde in ((fila.amazon, "en Amazon"), (fila.local, "en venta local"))
        if c is not None and c.margen_ajustado is not None
    ]
    return [(m.texto, donde) for m, donde in sorted(con, key=lambda g: -g[0].valor)]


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
    grupos = [
        _grupo_de_chips("motivo", "Motivo", _MOTIVOS, filtro.motivos),
        _grupo_de_chips(
            "comercio",
            "Comercio",
            [(c.codigo, c.texto) for c in consultas.comercios()],
            filtro.comercios,
        ),
        _grupo_de_chips("categoria", "Categoría", _de_enum(Categoria), filtro.categorias),
        _grupo_de_chips("canal_por_revisar", "Canal", _de_enum(Canal), filtro.canales_por_revisar),
    ]
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "titulos_de_tabla": _titulos_de(_COLUMNAS, orden, _COLUMNA_DE_ORDEN),
        "filas": [
            {
                "f": f,
                "ganancias": _ganancias(f),
                # Sin historial no hay descuento real, y sin él el nivel no se puede saber.
                "por_calcular": Motivo.SIN_HISTORIAL_SUFICIENTE.value
                in {m.codigo for m in f.motivos},
                "otros_motivos": [m for m in f.motivos if m != f.motivo_principal],
                "enlace": enlace_seguro(f.enlace_comercio),
            }
            for f in pagina.filas
        ],
        "elegidos": _elegidos(_RUTA, pares, grupos, al=al),
        "limpiar": _RUTA,
        "vacio_texto": _VACIO,
        "siguiente_href": _url(_RUTA, pares, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None,
        "exportar": _url(_RUTA_API, pares, al=al, formato="csv"),
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_revision_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "revision.html",
            activa="revision_manual",
            al=al,
            grupos=grupos,
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta
