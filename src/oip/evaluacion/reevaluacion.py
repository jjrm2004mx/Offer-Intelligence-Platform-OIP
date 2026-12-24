"""Reevaluación de oportunidades abiertas (CMP-18; REQ §3.2.5, design.md §10 punto 5).

- **Referencias cambiadas** (``referencias_cambiadas``): una observación nueva cambia una
  referencia de precio (RN-002: precio habitual, precio de mercado hoy, mínimo de 60 días y
  precio de venta esperado en Amazon; ``ReferenciaPrecio``) si su valor al ``instante`` del
  contexto, **con y sin** la observación nueva, es distinto (design.md §10 punto 5). La
  comparación es por valor (``Decimal("60")`` es igual a ``Decimal("60.00")``); "sin valor"
  (``None``) contra un valor es un cambio. Las referencias salen de
  ``referencias.calcular_referencias``, así que el precio de mercado hoy sigue el orden del
  filtro de DEC-261 y el precio habitual excluye el día evaluado (DEC-224 b): una
  observación del mismo día no lo cambia.
- **Qué se reevalúa** (``oportunidades_a_reevaluar``): de las oportunidades abiertas del
  producto (TAB-12: la evaluación más reciente de cada publicación, con ``NIVEL_ASIGNADO``),
  las de **otra** publicación (la de la observación nueva recibe su propia evaluación) cuyo
  registro **no usó ya** la observación nueva (``observaciones_usadas``): si ya la usó, sus
  referencias ya la contaban y reevaluar daría lo mismo.
- **La reevaluación** (``reevaluar``): una evaluación nueva con la **misma oferta**, tomada
  exacta del ``input_snapshot`` de la evaluación anterior (DEC-265), y las referencias de
  ahora; guarda el id de la evaluación anterior y las referencias que cambiaron (REQ §7).
  La anterior se conserva.
- **Con otra configuración** (``con_otra_configuracion``; DEC-362): cuando Jesús cambia un
  valor en el tablero, la evaluación vigente se vuelve a calcular con **sus mismos datos** y
  los valores nuevos: lo que cambia es solo efecto del cambio, no del paso del tiempo. Si el
  resultado y los números quedan iguales, no hay evaluación nueva.
- **Con otros precios locales** (``con_otros_precios_locales``; DEC-374): lo mismo cuando Jesús
  pone, corrige o quita en el tablero en cuánto se vende el artículo cerca. Si la vigente ya se
  evaluó con esos precios, no hay evaluación nueva.
- **Ya no recomendado** (``ya_no_recomendado``; DEC-204, DEC-224 c): la anterior tenía nivel
  del aviso **con aviso** (un nivel cuyo tipo de aviso en PAR-13 no es solo tablero:
  Recomendable o más en la configuración base) y la nueva lo pierde (ya no es
  ``NIVEL_ASIGNADO`` o su nivel del aviso es solo de tablero, Vigilar). Una oportunidad en
  Vigilar que pierde el nivel no se anuncia (B2 b).

Puro (design.md §14): no lee la base (recibe los datos ya leídos; el ensamblador, CMP-21, los
lee y guarda), no usa el reloj (el instante viene en el contexto) ni la red, y no redondea
nada (los montos los calcula el motor, CMP-17). Los mensajes de error no llevan valores.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from oip.catalogos import ReferenciaPrecio, Resultado
from oip.configuracion import ConfiguracionVersionada, TipoAviso
from oip.entradas.capturas import ComparableLocal, EstimadoLocal
from oip.evaluacion import motor, referencias
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    ObservacionRegistrada,
    Referencias,
    RegistroEvaluacion,
)

__all__ = [
    "con_otra_configuracion",
    "con_otros_precios_locales",
    "oportunidades_a_reevaluar",
    "reevaluar",
    "referencias_cambiadas",
    "tiene_aviso",
    "ya_no_recomendado",
]

#: Tipos de aviso de PAR-13 que cuentan como "nivel con aviso" (REQ §3.2.5).
_CON_AVISO = frozenset({TipoAviso.IMMEDIATE, TipoAviso.DIGEST})


def _exigir_contexto(contexto: object) -> ContextoEvaluacion:
    if not isinstance(contexto, ContextoEvaluacion):
        raise TypeError("contexto: se esperaba un ContextoEvaluacion")
    return contexto


def _exigir_registro(registro: object, nombre: str) -> RegistroEvaluacion:
    if not isinstance(registro, RegistroEvaluacion):
        raise TypeError(f"{nombre}: se esperaba un RegistroEvaluacion")
    return registro


def _exigir_uuid(valor: object, nombre: str) -> UUID:
    if not isinstance(valor, UUID):
        raise TypeError(f"{nombre}: se esperaba un UUID")
    return valor


# --- Referencias cambiadas -----------------------------------------------------------------


def _sin_la_observacion(contexto: ContextoEvaluacion, id_observacion: UUID) -> ContextoEvaluacion:
    """El mismo contexto sin la observación ``id_observacion`` en el historial ni en las
    fichas de Amazon."""
    return dataclasses.replace(
        contexto,
        historial=tuple(r for r in contexto.historial if r.id != id_observacion),
        fichas_amazon=tuple(r for r in contexto.fichas_amazon if r.id != id_observacion),
    )


def _valor(refs: Referencias, referencia: ReferenciaPrecio) -> object:
    return getattr(refs, referencia.value)


def referencias_cambiadas(
    contexto: ContextoEvaluacion, id_observacion: UUID
) -> tuple[ReferenciaPrecio, ...]:
    """Las referencias de precio (``ReferenciaPrecio``, en su orden) cuyo valor al instante
    del ``contexto`` es distinto con y sin la observación ``id_observacion`` (design.md §10
    punto 5). Vacío si la observación no está en el contexto o no cambia ninguna."""
    _exigir_contexto(contexto)
    _exigir_uuid(id_observacion, "id_observacion")
    con = referencias.calcular_referencias(contexto)
    sin = referencias.calcular_referencias(_sin_la_observacion(contexto, id_observacion))
    return tuple(r for r in ReferenciaPrecio if _valor(con, r) != _valor(sin, r))


# --- Qué se reevalúa -----------------------------------------------------------------------


def oportunidades_a_reevaluar(
    abiertas: Sequence[RegistroEvaluacion], nueva: ObservacionRegistrada
) -> tuple[RegistroEvaluacion, ...]:
    """De las oportunidades ``abiertas`` (TAB-12), en su orden, las que la observación
    ``nueva`` puede hacer reevaluar: del mismo producto, de **otra** publicación y cuyo
    registro no usó ya la observación nueva (design.md §10 punto 5)."""
    if not isinstance(nueva, ObservacionRegistrada):
        raise TypeError("nueva: se esperaba una ObservacionRegistrada")
    if None in (nueva.id, nueva.id_publicacion, nueva.id_producto):
        raise ValueError("nueva: una observación guardada lleva sus ids")
    salida: list[RegistroEvaluacion] = []
    for i, anterior in enumerate(abiertas):
        _exigir_registro(anterior, f"abiertas[{i}]")
        if anterior.resultado is not Resultado.NIVEL_ASIGNADO:
            continue
        if anterior.id_producto != nueva.id_producto:
            continue
        if anterior.id_publicacion == nueva.id_publicacion:
            continue
        if any(usada.id == nueva.id for usada in anterior.observaciones_usadas):
            continue
        salida.append(anterior)
    return tuple(salida)


# --- Ya no recomendado ---------------------------------------------------------------------


def tiene_aviso(registro: RegistroEvaluacion) -> bool:
    """``NIVEL_ASIGNADO`` con un nivel del aviso cuyo tipo de aviso, en la configuración de
    **ese** registro (PAR-13, ``levels.thresholds.<nivel>.alert``), es inmediato o de
    resumen; un nivel solo de tablero (Vigilar en la configuración base) no tiene aviso."""
    _exigir_registro(registro, "registro")
    if registro.resultado is not Resultado.NIVEL_ASIGNADO or registro.nivel_aviso is None:
        return False
    umbrales = registro.entrada.configuracion.contenido.levels.thresholds
    return umbrales[registro.nivel_aviso].alert in _CON_AVISO


def ya_no_recomendado(anterior: RegistroEvaluacion, nueva: RegistroEvaluacion) -> bool:
    """REQ §3.2.5: la anterior tenía nivel con aviso y la nueva ya no (DEC-224 c)."""
    return tiene_aviso(anterior) and not tiene_aviso(nueva)


# --- La reevaluación -----------------------------------------------------------------------


def reevaluar(
    anterior: RegistroEvaluacion,
    contexto: ContextoEvaluacion,
    cambiadas: Sequence[ReferenciaPrecio],
) -> RegistroEvaluacion:
    """La reevaluación de ``anterior`` con el ``contexto`` de ahora (que ya trae el id de la
    evaluación nueva) y las referencias ``cambiadas`` (de ``referencias_cambiadas``): evalúa
    con el motor y marca ``ya_no_recomendado``. La oferta del contexto debe ser la del
    ``input_snapshot`` de la anterior (DEC-265); si no, ``ValueError``. Sin referencias
    cambiadas no hay reevaluación: ``ValueError``."""
    _exigir_registro(anterior, "anterior")
    _exigir_contexto(contexto)
    if anterior.resultado is not Resultado.NIVEL_ASIGNADO:
        raise ValueError("anterior: solo se reevalúa una oportunidad abierta (NIVEL_ASIGNADO)")
    if contexto.oferta != anterior.entrada.oferta:
        raise ValueError("contexto: la oferta debe ser la del input_snapshot anterior (DEC-265)")
    if contexto.id_evaluacion == anterior.id:
        raise ValueError("contexto: la reevaluación lleva un id de evaluación nuevo")
    cambiadas = tuple(cambiadas)
    if not cambiadas:
        raise ValueError("cambiadas: sin referencias cambiadas no hay reevaluación (§3.2.5)")
    for i, referencia in enumerate(cambiadas):
        if not isinstance(referencia, ReferenciaPrecio):
            raise TypeError(f"cambiadas[{i}]: se esperaba una ReferenciaPrecio")
    entrada = dataclasses.replace(
        contexto, id_evaluacion_anterior=anterior.id, referencias_cambiadas=cambiadas
    )
    registro = motor.evaluar(entrada)
    return dataclasses.replace(registro, ya_no_recomendado=ya_no_recomendado(anterior, registro))


# --- Con otra configuración (DEC-362) -------------------------------------------------------

#: Lo que cambia siempre en una evaluación nueva aunque dé lo mismo: sus ids, su fecha y su
#: configuración.
_DE_CADA_EVALUACION = frozenset(
    {
        "id",
        "evaluado_en",
        "id_version_configuracion",
        "versiones_rn",
        "entrada",
        "id_evaluacion_anterior",
        "referencias_cambiadas",
        "ya_no_recomendado",
        "id_carga",
    }
)


def _mismo_resultado(a: RegistroEvaluacion, b: RegistroEvaluacion) -> bool:
    return all(
        getattr(a, campo.name) == getattr(b, campo.name)
        for campo in dataclasses.fields(RegistroEvaluacion)
        if campo.name not in _DE_CADA_EVALUACION
    )


def _recalcular(
    anterior: RegistroEvaluacion, id_evaluacion: UUID, ahora: dt.datetime, **cambios: Any
) -> RegistroEvaluacion:
    """``anterior`` vuelta a calcular a ``ahora`` con sus mismos datos, salvo los ``cambios`` de su
    entrada."""
    _exigir_registro(anterior, "anterior")
    _exigir_uuid(id_evaluacion, "id_evaluacion")
    if id_evaluacion == anterior.id:
        raise ValueError("id_evaluacion: la evaluación nueva lleva un id nuevo")
    if ahora <= anterior.evaluado_en:
        raise ValueError("ahora: debe ser posterior a la evaluación anterior")
    entrada = dataclasses.replace(
        anterior.entrada,
        id_evaluacion=id_evaluacion,
        id_evaluacion_anterior=anterior.id,
        referencias_cambiadas=(),
        id_carga=None,
        recalculado_en=ahora,
        **cambios,
    )
    registro = motor.evaluar(entrada)
    return dataclasses.replace(registro, ya_no_recomendado=ya_no_recomendado(anterior, registro))


def con_otra_configuracion(
    anterior: RegistroEvaluacion,
    configuracion: ConfiguracionVersionada,
    id_version: int,
    *,
    id_evaluacion: UUID,
    ahora: dt.datetime,
) -> RegistroEvaluacion | None:
    """``anterior`` vuelta a calcular con ``configuracion`` y sus mismos datos (DEC-362), o
    ``None`` si el resultado y los números quedan iguales. ``ahora`` es cuándo se calcula y debe
    ser posterior a la anterior; ``id_evaluacion``, el id de la nueva."""
    registro = _recalcular(
        anterior,
        id_evaluacion,
        ahora,
        configuracion=configuracion,
        id_version_configuracion=id_version,
    )
    return None if _mismo_resultado(anterior, registro) else registro


# --- Con otros precios locales (DEC-374) ----------------------------------------------------


def con_otros_precios_locales(
    anterior: RegistroEvaluacion,
    comparables: Sequence[ComparableLocal],
    estimados: Sequence[EstimadoLocal],
    configuracion: ConfiguracionVersionada,
    id_version: int,
    *,
    id_evaluacion: UUID,
    ahora: dt.datetime,
) -> RegistroEvaluacion | None:
    """``anterior`` vuelta a calcular con los precios locales de ahora y la ``configuracion``
    activa (DEC-374), o ``None`` si ya se había evaluado con esos precios. La nueva se guarda
    aunque dé lo mismo: sus datos son los que usará el siguiente cambio de configuración."""
    _exigir_registro(anterior, "anterior")
    comparables, estimados = tuple(comparables), tuple(estimados)
    if (comparables, estimados) == (anterior.entrada.comparables, anterior.entrada.estimados):
        return None
    return _recalcular(
        anterior,
        id_evaluacion,
        ahora,
        comparables=comparables,
        estimados=estimados,
        configuracion=configuracion,
        id_version_configuracion=id_version,
    )
