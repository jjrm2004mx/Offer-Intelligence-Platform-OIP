"""Qué cambia con los precios de venta local que pone Jesús (CMP-107; DEC-374).

- ``medir``: qué pasaría con cada oferta del artículo, sin guardar nada (la vista previa).
- ``RecalculadorLocal``: en cada vuelta de ``oip-ingesta``, las ofertas de los artículos con un
  precio nuevo, corregido o quitado se vuelven a calcular con sus mismos datos y los precios de
  ahora (``reevaluacion.con_otros_precios_locales``). Ningún comercio se consulta.

Las cuentas son las del motor: aquí no se repite ninguna regla.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from oip.catalogos import Canal, TipoRegistro
from oip.configuracion import ConfiguracionVersionada
from oip.entradas.capturas import ComparableLocal, EstimadoLocal
from oip.evaluacion import motor
from oip.evaluacion.canales import precio_venta_local
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    ErrorSerializacion,
    EvaluacionCanal,
    RegistroEvaluacion,
)
from oip.evaluacion.reevaluacion import con_otros_precios_locales
from oip.persistencia.locales import RepositorioLocales
from oip.persistencia.repositorios import Repositorio, VersionConfiguracion

__all__ = ["Efecto", "RecalculadorLocal", "medir"]

_log = logging.getLogger("oip.configurable")


@dataclass(frozen=True, slots=True)
class Efecto:
    """Una oferta con esos precios. ``tope`` es el anuncio más barato de la zona, en dólares, solo
    si es el que fija el precio de venta (RN-016 §4)."""

    registro: RegistroEvaluacion
    local: EvaluacionCanal | None
    tope: Decimal | None


def medir(
    entrada: ContextoEvaluacion,
    comparables: Sequence[ComparableLocal],
    estimados: Sequence[EstimadoLocal],
    configuracion: ConfiguracionVersionada,
) -> Efecto | None:
    """La oferta de ``entrada`` con esos precios locales; ``None`` si no se pudo calcular: un dato
    raro no detiene la página."""
    nueva = dataclasses.replace(
        entrada,
        comparables=tuple(comparables),
        estimados=tuple(estimados),
        configuracion=configuracion,
    )
    try:
        registro = motor.evaluar(nueva)
        tope = _tope(nueva, registro)
    except (ArithmeticError, LookupError, RuntimeError, TypeError, ValueError):
        return None
    local = next((c for c in registro.canales if c.canal is Canal.LOCAL), None)
    return Efecto(registro, local, tope)


def _tope(entrada: ContextoEvaluacion, registro: RegistroEvaluacion) -> Decimal | None:
    refs = registro.referencias
    if refs is None:
        return None
    datos = refs.precio_mercado_hoy, refs.valor_referencia_usados
    con = precio_venta_local(entrada, *datos)
    sin = precio_venta_local(dataclasses.replace(entrada, comparables=()), *datos)
    if con is None or sin is None or con.precio >= sin.precio:
        return None
    return con.techo


class RecalculadorLocal:
    """Vuelve a calcular las ofertas de los artículos con cambios. ``limite_s`` es cuánto trabaja
    en una vuelta."""

    def __init__(
        self,
        repositorio: Repositorio,
        locales: RepositorioLocales,
        *,
        limite_s: float = 20.0,
        nuevo_id: Callable[[], UUID] = uuid4,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repo = repositorio
        self._locales = locales
        self._limite_s = limite_s
        self._nuevo_id = nuevo_id
        self._cronometro = cronometro

    def __repr__(self) -> str:
        return "RecalculadorLocal()"

    def tick(self, ahora: datetime) -> bool:
        """Una vuelta a ``ahora``. Devuelve si queda trabajo."""
        pendientes = self._locales.pendientes(ahora)
        version = self._repo.version_configuracion_activa(ahora) if pendientes else None
        if version is None:
            return bool(pendientes)
        fin = self._cronometro() + self._limite_s
        faltan = False
        for producto in dict.fromkeys(p.producto for p in pendientes):
            if self._cronometro() > fin:
                return True
            if self._recalcular(producto, version, ahora):
                usados = [p for p in pendientes if p.producto == producto]
                self._locales.marcar(usados, ahora)
            else:
                faltan = True
        return faltan

    def _recalcular(self, producto: UUID, version: VersionConfiguracion, ahora: datetime) -> bool:
        """Todas las ofertas vigentes del artículo. Falso si alguna se evaluó en este mismo
        instante: se deja para la siguiente vuelta."""
        comparables = self._repo.capturas(
            TipoRegistro.LOCAL_COMPARABLE, instante=ahora, id_producto=producto
        )
        estimados = self._repo.capturas(
            TipoRegistro.LOCAL_ESTIMATE, instante=ahora, id_producto=producto
        )
        listo = True
        for id_ in self._locales.vigentes(producto, ahora):
            try:
                anterior = self._repo.leer_evaluacion(id_)
                if not isinstance(anterior, RegistroEvaluacion):
                    continue
                if anterior.evaluado_en >= ahora:
                    listo = False
                    continue
                nueva = con_otros_precios_locales(
                    anterior,
                    [c.captura for c in comparables],  # type: ignore[misc]
                    [e.captura for e in estimados],  # type: ignore[misc]
                    version.configuracion,
                    version.id,
                    id_evaluacion=self._nuevo_id(),
                    ahora=ahora,
                )
                if nueva is not None:
                    self._repo.guardar_evaluacion(nueva)
            except (ArithmeticError, LookupError, TypeError, ValueError) as error:
                # Una oferta con un dato raro no detiene a las demás (DEC-327, DEC-363). El error de
                # lectura cita la ruta del campo, nunca su valor (DEC-181).
                causa = error if isinstance(error, ErrorSerializacion) else type(error).__name__
                _log.warning("oip-ingesta: una oferta no se recalculó (%s)", causa)
        return listo
