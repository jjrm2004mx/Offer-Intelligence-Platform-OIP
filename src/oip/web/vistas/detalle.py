"""Detalle "cómo se evaluó" de una evaluación (CMP-38; design.md §10)."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Resultado
from oip.lectura import textos
from oip.lectura.desglose import desglose
from oip.lectura.modelos import CanalLeido, DetalleEvaluacion
from oip.lectura.requisitos import requisitos
from oip.web.api import _existe, _uuid
from oip.web.barras import cascada, comparacion_de_precios
from oip.web.busqueda import busquedas
from oip.web.vistas._comun import (
    _consultas,
    _Formulario,
    _pantalla,
    _responder,
    enlace_seguro,
)
from oip.web.vistas._motivos import en_concreto, explicaciones

router = APIRouter()

_CON_CANAL_ELEGIDO = frozenset({Resultado.NIVEL_ASIGNADO.value, Resultado.SIN_NIVEL.value})

# Renglones del Eje 2 (mapa §3): el concepto y el campo de ``CanalLeido``.
_CONCEPTOS = (
    ("Estado", "estado"),
    ("Causas", "causas"),
    ("Nivel", "nivel"),
    ("Margen ajustado", "margen_ajustado"),
    ("Margen ajustado %", "margen_ajustado_pct"),
    ("Unidades", "unidades"),
    ("Ganancia total", "ganancia_total"),
    ("Rendimiento mensual", "rendimiento_mensual"),
    ("Días para recuperar", "dias_para_recuperar"),
    ("Precio de venta", "precio_venta"),
    ("Costo de venta", "costo_venta"),
    ("Margen neto", "margen_neto"),
    ("Margen neto %", "margen_neto_pct"),
    ("Devoluciones", "devoluciones"),
    ("Castigo por baja", "castigo"),
    ("Nivel calculado", "nivel_calculado"),
    ("Marcas", "marcas"),
)


def _canal_del_nivel(d: DetalleEvaluacion) -> CanalLeido | None:
    """El canal cuyas cifras van arriba: el del nivel o, sin nivel, el elegido."""
    codigo = d.canal_del_nivel or d.canal_elegido
    if codigo is None:
        return None
    return next((c for c in d.canales if c.canal.codigo == codigo.codigo), None)


def _conceptos(d: DetalleEvaluacion) -> tuple[list[tuple[str, str]], list[str]]:
    """Los renglones del Eje 2 con dato en algún canal y los nombres de los que no lo tienen
    en ninguno: se dicen juntos, sin ocupar un renglón de rayas cada uno."""
    con_dato, sin_dato = [], []
    for concepto, campo in _CONCEPTOS:
        if any(getattr(c, campo) not in (None, ()) for c in d.canales):
            con_dato.append((concepto, campo))
        elif campo not in ("causas", "marcas"):
            sin_dato.append(concepto)
    return con_dato, sin_dato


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
    entrada = None if rechazada else consultas.entrada(id_)
    cifras = desglose(entrada, modelo)
    conceptos, sin_dato = _conceptos(modelo)
    # Los enlaces a otras evaluaciones conservan el instante que se pidió.
    sufijo = f"?{urlencode({'al': parametros.uno('al')})}" if al is not None else ""
    motivo = modelo.motivo_principal
    en_revision = modelo.resultado.codigo == Resultado.REVISION_MANUAL.value
    return _responder(
        solicitud,
        "detalle.html",
        activa="oportunidades",
        d=modelo,
        rechazada=rechazada,
        canal=_canal_del_nivel(modelo),
        desglose=cifras,
        cascadas=[
            {"canal": c.canal, "barras": cascada(c.margen)}
            for c in (cifras.canales if cifras is not None else ())
            if c.margen is not None
        ],
        precios=comparacion_de_precios(modelo),
        requisitos=requisitos(entrada, modelo),
        conceptos=conceptos,
        sin_dato=sin_dato,
        motivos=explicaciones(modelo, entrada),
        en_concreto=en_concreto(modelo),
        fuente=textos.fuente_de_precio(modelo.referencias.fuente_precio_habitual)
        if modelo.referencias is not None and modelo.referencias.fuente_precio_habitual
        else None,
        # Qué le falta para poder recomendarse (mapa §5), solo si espera revisión.
        resolveria=textos.que_la_resolveria(motivo.codigo) if en_revision and motivo else None,
        elegido_visible=modelo.resultado.codigo in _CON_CANAL_ELEGIDO,
        mezcla=mezcla,
        enlace=enlace_seguro(modelo.enlace_comercio),
        enlace_amazon=enlace_seguro(modelo.enlace_amazon),
        busquedas=()
        if rechazada
        else busquedas(modelo.gtin, modelo.producto, solicitud.app.state.dominio_amazon),
        sufijo=sufijo,
    )
