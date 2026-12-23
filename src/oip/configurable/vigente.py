"""La configuración activa, al día sin reiniciar el servicio (CMP-95; DEC-361).

Los servicios leen el archivo al arrancar, pero manda la versión activa de la base (TAB-01): es la
que ya usan las cargas y las evaluaciones, y la que Jesús cambia desde el tablero.
``ConfiguracionVigente`` la revisa de vez en cuando y, si es otra, la entrega al servicio.

Nada de esto detiene un servicio: si la base no responde o la versión nueva no le sirve, sigue con
la que tenía y lo deja en el registro, sin valores.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime

from oip.configuracion import ConfiguracionVersionada
from oip.persistencia.repositorios import VersionConfiguracion

__all__ = ["ConfiguracionVigente"]

_log = logging.getLogger("oip.configurable")


class ConfiguracionVigente:
    """``leer`` da la versión activa a un instante y ``usar`` la pone en el servicio; si ``usar``
    levanta, esa versión no se vuelve a intentar. ``cada_s`` es lo mínimo entre dos lecturas.
    Se puede llamar desde varios hilos."""

    def __init__(
        self,
        leer: Callable[[datetime], VersionConfiguracion | None],
        usar: Callable[[ConfiguracionVersionada], None],
        *,
        cada_s: float = 0.0,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        self._leer = leer
        self._usar = usar
        self._cada_s = cada_s
        self._cronometro = cronometro
        self._siguiente = float("-inf")
        self._sha256: str | None = None
        self._candado = threading.Lock()

    def __repr__(self) -> str:
        return "ConfiguracionVigente()"

    def al_dia(self, ahora: datetime) -> bool:
        """Revisa la base si ya toca. Devuelve si el servicio cambió de configuración."""
        if self._cronometro() < self._siguiente or not self._candado.acquire(blocking=False):
            return False
        try:
            self._siguiente = self._cronometro() + self._cada_s
            try:
                activa = self._leer(ahora)
            except Exception as error:  # noqa: BLE001 - sin base se sigue con la que hay
                _log.warning("no se pudo leer la configuración activa (%s)", type(error).__name__)
                return False
            return activa is not None and self._poner(activa.configuracion)
        finally:
            self._candado.release()

    def usar(self, configuracion: ConfiguracionVersionada) -> None:
        """La configuración que se acaba de guardar, sin esperar a la siguiente revisión."""
        with self._candado:
            self._poner(configuracion)

    def _poner(self, configuracion: ConfiguracionVersionada) -> bool:
        if configuracion.sha256 == self._sha256:
            return False
        self._sha256 = configuracion.sha256
        try:
            self._usar(configuracion)
        except Exception as error:  # noqa: BLE001 - una versión que no sirve no detiene el servicio
            _log.error(
                "la configuración %s no se puede usar aquí (%s): se sigue con la anterior",
                configuracion.version,
                type(error).__name__,
            )
            return False
        return True
