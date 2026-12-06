"""CMP-25: la evaluación vigente de cada publicación a un instante, en un solo lugar.

Es la definición de la vista TAB-12 (DEC-291) pero hasta un instante, con el resultado como
filtro opcional. La usan ``RepositorioPostgres.oportunidades_abiertas`` y
``RepositorioMemoria.oportunidades_abiertas`` (parte B) y la lectura de la parte C
(``design.md`` de ``req-2026-0001-c-tablero``, §4 y §5). Solo decide **cuáles** son las
vigentes: devuelve ids, no columnas.

La vigente de una publicación, a un instante:

- Solo cuentan las evaluaciones con ``evaluated_at`` ≤ el instante.
- Una evaluación que ya tiene una reevaluación (otra evaluación la cita en
  ``previous_evaluation_id``, también ≤ el instante) no cuenta: la reevaluación gana siempre
  a su anterior. Una reevaluación posterior al instante no oculta a la que estaba vigente.
- De las demás gana la de la oferta observada más reciente (el menor ``observed_at`` de su
  ``offer_observation_id`` en TAB-05, como ``leer_observacion``; sin oferta, al final), después
  la de ``evaluated_at`` más reciente y después la de ``id`` mayor.
- El filtro de ``resultados`` y el de ``id_producto`` se aplican **después** de elegir la
  vigente: una publicación cuya vigente es ``REVISION_MANUAL`` no aparece con
  ``{NIVEL_ASIGNADO}`` aunque una evaluación anterior lo fuera.

Las evaluaciones sin publicación (``listing_id`` nulo, los rechazos) nunca son vigentes.

Este módulo no importa nada de ``oip.persistencia.repositorios``: los repositorios lo importan
a él.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select

from oip.catalogos import Resultado
from oip.persistencia import tablas

__all__ = ["consulta_vigentes", "vigentes_en_memoria"]


def _en_utc(instante: dt.datetime) -> dt.datetime:
    # El mismo criterio que ``instante_utc`` de los repositorios (siempre lo pasa quien llama).
    if not isinstance(instante, dt.datetime) or instante.utcoffset() is None:
        raise TypeError("instante: se esperaba una fecha y hora con desfase")
    return instante.astimezone(dt.UTC)


def _codigos(resultados: Iterable[Resultado] | None) -> frozenset[str] | None:
    if resultados is None:
        return None
    if isinstance(resultados, str):
        raise TypeError("resultados: se esperaba un conjunto de Resultado")
    codigos = []
    for resultado in resultados:
        if not isinstance(resultado, Resultado):
            raise TypeError("resultados: se esperaba un conjunto de Resultado")
        codigos.append(resultado.value)
    return frozenset(codigos)


def consulta_vigentes(
    instante: dt.datetime,
    *,
    resultados: Iterable[Resultado] | None = None,
    id_producto: UUID | None = None,
) -> Select[tuple[UUID]]:
    """El ``Select`` de ``evaluation.id`` de la vigente de cada publicación a ``instante``,
    ordenado por ``listing_id``. ``resultados`` (``None``: todos) e ``id_producto`` filtran
    después de elegir la vigente."""
    limite = _en_utc(instante)
    codigos = _codigos(resultados)
    e = tablas.evaluation
    r = tablas.evaluation.alias("r")
    p = tablas.price_observation
    reevaluada = (
        select(r.c.id)
        .where(r.c.previous_evaluation_id == e.c.id, r.c.evaluated_at <= limite)
        .exists()
    )
    observada = (
        select(func.min(p.c.observed_at))
        .where(p.c.observation_id == e.c.offer_observation_id)
        .scalar_subquery()
    )
    orden = func.row_number().over(
        partition_by=e.c.listing_id,
        order_by=(observada.desc().nulls_last(), e.c.evaluated_at.desc(), e.c.id.desc()),
    )
    ultima = (
        select(e.c.id, e.c.listing_id, e.c.product_id, e.c.result, orden.label("n"))
        .where(e.c.listing_id.is_not(None), e.c.evaluated_at <= limite, ~reevaluada)
        .subquery()
    )
    consulta = select(ultima.c.id).where(ultima.c.n == 1)
    if codigos is not None:
        consulta = consulta.where(ultima.c.result.in_(sorted(codigos)))
    if id_producto is not None:
        consulta = consulta.where(ultima.c.product_id == id_producto)
    return consulta.order_by(ultima.c.listing_id)


def vigentes_en_memoria(
    evaluaciones: Iterable[Mapping[str, Any]],
    observaciones: Iterable[Mapping[str, Any]],
    instante: dt.datetime,
    *,
    resultados: Iterable[Resultado] | None = None,
    id_producto: UUID | None = None,
) -> tuple[UUID, ...]:
    """Lo mismo que ``consulta_vigentes`` sobre filas de TAB-10 (``evaluaciones``) y de TAB-05
    (``observaciones``): los ids, en el mismo orden (por ``listing_id``)."""
    limite = _en_utc(instante)
    codigos = _codigos(resultados)
    hasta_el_instante = [f for f in evaluaciones if f["evaluated_at"] <= limite]
    reevaluadas = {f["previous_evaluation_id"] for f in hasta_el_instante}
    observada: dict[UUID, dt.datetime] = {}
    for f in observaciones:
        id_ = f["observation_id"]
        if id_ not in observada or f["observed_at"] < observada[id_]:
            observada[id_] = f["observed_at"]

    def orden(fila: Mapping[str, Any]) -> tuple[Any, ...]:
        momento = observada.get(fila["offer_observation_id"])
        sin_oferta = (0,) if momento is None else (1, momento)  # NULLS LAST
        return (sin_oferta, fila["evaluated_at"], fila["id"])

    ultima: dict[UUID, Mapping[str, Any]] = {}
    for fila in hasta_el_instante:
        if fila["listing_id"] is None or fila["id"] in reevaluadas:
            continue
        actual = ultima.get(fila["listing_id"])
        if actual is None or orden(fila) > orden(actual):
            ultima[fila["listing_id"]] = fila
    return tuple(
        f["id"]
        for _, f in sorted(ultima.items(), key=lambda par: par[0])
        if (codigos is None or f["result"] in codigos)
        and (id_producto is None or f["product_id"] == id_producto)
    )
