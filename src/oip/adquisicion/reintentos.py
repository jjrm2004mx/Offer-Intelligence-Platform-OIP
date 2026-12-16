"""Reintentos ante error temporal (CMP-61; RN-010 v3 §4.3; S-19; A4).

- ``ERROR`` (sin respuesta en el tiempo de espera o error del servidor): nuevo intento a
  ``retry_minutes`` (1, 5 y 15 min) **desde el fallo anterior**; agotados, ``FALLIDO`` (se
  registra en la bitácora y se pasa a lo siguiente). Cada reintento cuenta como consulta.
- ``BLOQUEADA``: **no** se reintenta; el trabajo queda ``FALLIDO`` y la consulta cuenta para la
  pausa (``pausas``).
- ``OK``: ``HECHO``.
- Un ``ERROR`` **sin consulta** (``hubo_consulta=False``: robots.txt lo prohíbe, no hay
  extractor…; ``tipos.CODIGOS_SIN_CONSULTA``) no se reintenta: ``FALLIDO`` (precisión de T66).

Puro: los instantes llegan como parámetros (con zona); sin reloj, sin I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from oip.adquisicion.tipos import EstadoTrabajo, Resultado, a_utc
from oip.configuracion import Adquisicion

__all__ = ["SiguienteIntento", "siguiente_intento"]


@dataclass(frozen=True, slots=True)
class SiguienteIntento:
    """Estado del trabajo tras un resultado; ``cuando`` solo con ``REINTENTO``."""

    estado: EstadoTrabajo
    cuando: datetime | None = None


def siguiente_intento(
    intentos: int,
    resultado: Resultado,
    ahora: datetime,
    cfg: Adquisicion,
    *,
    hubo_consulta: bool = True,
) -> SiguienteIntento:
    """Qué sigue tras el intento número ``intentos`` (1 = el primero), terminado a ``ahora``
    con ``resultado``; ``hubo_consulta=False`` si el Worker no llegó a consultar."""
    if isinstance(intentos, bool) or not isinstance(intentos, int) or intentos < 1:
        raise ValueError("intentos debe ser un entero de 1 en adelante")
    ahora = a_utc(ahora, "ahora")
    resultado = Resultado(resultado)
    if resultado is Resultado.OK:
        return SiguienteIntento(EstadoTrabajo.HECHO)
    if resultado is Resultado.BLOQUEADA or not hubo_consulta:
        return SiguienteIntento(EstadoTrabajo.FALLIDO)
    esperas = cfg.retry_minutes
    if intentos > len(esperas):
        return SiguienteIntento(EstadoTrabajo.FALLIDO)
    return SiguienteIntento(
        EstadoTrabajo.REINTENTO, ahora + timedelta(minutes=esperas[intentos - 1])
    )
