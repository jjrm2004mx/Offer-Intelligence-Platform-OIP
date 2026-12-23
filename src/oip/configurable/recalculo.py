"""Las ofertas se vuelven a calcular con los valores nuevos (CMP-92; DEC-362).

Cuando la versión activa se guardó en el tablero y cambió algo que mueve la evaluación, cada
vuelta de ``oip-ingesta`` avanza un poco: toma las ofertas vigentes, las vuelve a calcular con sus
mismos datos (``reevaluacion.con_otra_configuracion``) y guarda una evaluación nueva **solo** de las
que dan otro resultado u otros números. El avance queda en TAB-32 para que el tablero lo muestre.

Si el servicio se reinicia, empieza otra vez con la lista: lo ya guardado cita la versión nueva y no
se repite. Si Jesús guarda otro cambio a la mitad, sigue con la versión más nueva: ese cambio hereda
lo que faltaba (``falta_recalcular``), aunque sus valores no muevan ninguna oferta.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from oip.evaluacion.contexto import ErrorSerializacion, RegistroEvaluacion
from oip.evaluacion.reevaluacion import con_otra_configuracion
from oip.persistencia.configurable import Avance, RepositorioCambios
from oip.persistencia.repositorios import Repositorio, VersionConfiguracion

__all__ = ["Recalculador", "falta_recalcular"]

_log = logging.getLogger("oip.configurable")


def falta_recalcular(cambios: RepositorioCambios, id_version: int) -> bool:
    """Si el cambio que hizo esa versión todavía no termina de volver a calcular las ofertas."""
    cambio = cambios.cambio(id_version)
    return cambio is not None and cambio.recalculando


class Recalculador:
    """Lleva el recálculo de la versión activa. ``limite_s`` es cuánto trabaja en una vuelta."""

    def __init__(
        self,
        repositorio: Repositorio,
        cambios: RepositorioCambios,
        *,
        limite_s: float = 20.0,
        nuevo_id: Callable[[], UUID] = uuid4,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repo = repositorio
        self._cambios = cambios
        self._limite_s = limite_s
        self._nuevo_id = nuevo_id
        self._cronometro = cronometro
        self._version: int | None = None
        self._pendientes: deque[UUID] = deque()

    def __repr__(self) -> str:
        return "Recalculador()"

    def tick(self, ahora: datetime) -> bool:
        """Una vuelta a ``ahora``. Devuelve si queda trabajo."""
        version = self._repo.version_configuracion_activa(ahora)
        cambio = None if version is None else self._cambios.cambio(version.id)
        if version is None or cambio is None or not cambio.recalculando:
            self._version = None
            self._pendientes.clear()
            return False
        vigentes = [o.id for o in self._cambios.ofertas(ahora)]
        cambiaron = 0 if cambio.avance is None else cambio.avance.cambiaron
        if self._version != version.id:
            self._version = version.id
            self._pendientes = deque(vigentes)
        else:
            # Una lectura nueva ya evaluó con los valores nuevos: esa oferta no hace falta.
            siguen = set(vigentes)
            self._pendientes = deque(i for i in self._pendientes if i in siguen)
        cambiaron += self._avanzar(version, ahora)
        faltan = len(self._pendientes)
        hechas = max(len(vigentes) - faltan, cambiaron)
        self._cambios.anotar_avance(
            version.id,
            Avance(
                total=hechas + faltan,
                hechas=hechas,
                cambiaron=cambiaron,
                terminado_en=None if faltan else ahora,
            ),
        )
        return faltan > 0

    def _avanzar(self, version: VersionConfiguracion, ahora: datetime) -> int:
        """Calcula mientras haya tiempo (al menos una). Devuelve cuántas cambiaron de nivel o de
        resultado."""
        fin = self._cronometro() + self._limite_s
        cambiaron = 0
        while self._pendientes:
            cambiaron += self._recalcular(self._pendientes.popleft(), version, ahora)
            if self._cronometro() > fin:
                break
        return cambiaron

    def _recalcular(self, id_: UUID, version: VersionConfiguracion, ahora: datetime) -> bool:
        try:
            anterior = self._repo.leer_evaluacion(id_)
            if (
                not isinstance(anterior, RegistroEvaluacion)
                or anterior.id_version_configuracion == version.id
                or anterior.evaluado_en >= ahora
            ):
                return False
            nueva = con_otra_configuracion(
                anterior,
                version.configuracion,
                version.id,
                id_evaluacion=self._nuevo_id(),
                ahora=ahora,
            )
            if nueva is None:
                return False
            self._repo.guardar_evaluacion(nueva)
        except (ArithmeticError, LookupError, TypeError, ValueError) as error:
            # Una evaluación que no se puede leer, un dato raro o un número que no cabe no detiene
            # a las demás: esa oferta se queda como estaba (DEC-327, DEC-363).
            # El error de lectura cita la ruta del campo, nunca su valor (DEC-181).
            causa = error if isinstance(error, ErrorSerializacion) else type(error).__name__
            _log.warning("oip-ingesta: una oferta no se recalculó (%s)", causa)
            return False
        return (nueva.resultado, nueva.nivel_aviso) != (anterior.resultado, anterior.nivel_aviso)
