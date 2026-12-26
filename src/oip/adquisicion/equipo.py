"""Los ajustes de la PC de Jesús que decide el tablero (CMP-111; DEC-378; CTR-24 v1.4; T93).

El Core nunca abre conexiones hacia la PC (DEC-178): el Worker manda cada minuto lo que tiene
(``ReporteWorker``) y recibe lo que debe tener (``ajustes``). Lo que aquí es ``None`` se queda como
lo tiene la PC, y sin respuesta del Core el Worker sigue con lo último que tomó.

El tope diario y la reserva de clientes **no** se piden aparte: son la suma de lo que Jesús le dio a
cada comercio encendido, así que el Core y la PC nunca pueden decir números distintos.
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass

from oip.configuracion import Configuracion

__all__ = ["Ajustes", "ReporteWorker", "Topes", "ajustes", "dia_en_que_se_acaban", "ya_los_tomo"]


@dataclass(frozen=True, slots=True)
class Topes:
    """Consultas de SerpApi: al día, de esas las de clientes, y al mes."""

    diario: int
    clientes: int
    mensual: int | None


@dataclass(frozen=True, slots=True)
class Ajustes:
    """Lo que la PC debe usar. ``topes`` es ``None`` si ningún comercio encendido usa SerpApi."""

    topes: Topes | None
    horario: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class ReporteWorker:
    """Lo que la PC dice que tiene (TAB-36). ``dia`` es el de su contador. Una PC sin SerpApi no
    trae ``topes`` ni usadas, y con ``descubrimiento.toml`` dañado no trae ``horario``."""

    recibido_en: dt.datetime
    dia: dt.date | None = None
    usadas_hoy: int = 0
    usadas_mes: int = 0
    topes: Topes | None = None
    horario: tuple[int, int] | None = None


def ajustes(c: Configuracion) -> Ajustes:
    a = c.acquisition
    if a is None:
        return Ajustes(None, None)
    encendidas = [f for k, f in (a.tracking.sources or {}).items() if c.retailers[k].active]
    w = a.worker
    topes = None
    if encendidas:
        topes = Topes(
            sum(f.daily_cap for f in encendidas),
            sum(f.client_reserve or 0 for f in encendidas),
            None if w is None else w.monthly_cap,
        )
    horario = None
    if w is not None and w.start_hour is not None and w.end_hour is not None:
        horario = (w.start_hour, w.end_hour)
    return Ajustes(topes, horario)


def ya_los_tomo(r: ReporteWorker, a: Ajustes) -> bool:
    """Si la PC ya usa todo lo que pide el tablero."""
    if a.horario is not None and r.horario != a.horario:
        return False
    if a.topes is None or r.topes is None:
        return True
    mensual = r.topes.mensual if a.topes.mensual is None else a.topes.mensual
    diario = a.topes.diario if mensual is None else min(a.topes.diario, mensual)
    return r.topes == Topes(diario, min(a.topes.clientes, diario - 1), mensual)


def dia_en_que_se_acaban(
    hoy: dt.date, usadas_hoy: int, usadas_mes: int, diario: int, mensual: int
) -> dt.date | None:
    """El primer día de este mes sin ninguna consulta, si se gasta todo el tope cada día."""
    quedan = mensual - usadas_mes
    if quedan <= 0:
        return hoy
    quedan -= max(0, diario - usadas_hoy)
    ultimo = calendar.monthrange(hoy.year, hoy.month)[1]
    for dia in range(hoy.day + 1, ultimo + 1):
        if quedan <= 0:
            return hoy.replace(day=dia)
        quedan -= diario
    return None
