"""Pausa por bloqueo escalonada (CMP-60; RN-010 v3 §4.3; S-19, S-20; DEC-349 punto 2; A2, A3).

Reglas (design.md §4):

- **Ventana:** las consultas de los últimos ``block.window_minutes`` hasta ``ahora``, con el
  inicio incluido (``ahora − 60 min ≤ instante ≤ ahora``). Cuentan todas las consultas, también
  los reintentos y los errores temporales; solo las ``BLOQUEADA`` cuentan como bloqueadas.
- **Umbral:** se pausa si hay al menos ``block.min_requests`` consultas y las bloqueadas pasan
  **estrictamente** de ``block.max_blocked_pct`` (2 de 10 = 20% no pausa; 3 de 10 sí). La
  comparación es exacta, con enteros y ``Decimal``, sin redondear.
- **Escalón:** sin pausa previa, o si la última se reanudó hace más de
  ``block.escalation_days``, es el 1.º; si se reanudó hace ``escalation_days`` o menos, el
  siguiente de la racha. Los escalones con fin duran ``block.steps_hours`` (24 h y 48 h); el
  siguiente queda **hasta que Jesús autorice**. En la **fase 1** (IP de casa, DEC-348) el 1.º
  ya queda hasta autorizar si ``block.phase1_first_step_until_authorized``.
- **Reanudación:** el fin de la pausa, o su autorización si llegó antes.

Puro: los instantes llegan como parámetros (con zona); sin reloj, sin I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from oip.adquisicion.tipos import Resultado, a_utc
from oip.configuracion import Adquisicion

__all__ = [
    "Consulta",
    "DecisionPausa",
    "MotivoPausa",
    "Pausa",
    "autorizar",
    "contar_bloqueo",
    "duracion_si_repite",
    "en_pausa",
    "revisar_bloqueo",
]


@dataclass(frozen=True, slots=True)
class Consulta:
    """Una consulta de la bitácora (``crawl_log``): cuándo y con qué resultado."""

    instante: datetime
    resultado: Resultado


@dataclass(frozen=True, slots=True)
class Pausa:
    """Una pausa de un comercio (``retailer_pause``). ``hasta`` es ``None`` si queda hasta que
    Jesús autorice. ``escalon`` empieza en 1."""

    comercio: str
    inicio: datetime
    hasta: datetime | None
    escalon: int
    bloqueadas: int
    total: int
    autorizada_en: datetime | None = None
    autorizada_por: str | None = None

    def reanudacion(self) -> datetime | None:
        """Cuándo se reanuda (o se reanudó): su fin o su autorización, lo que llegue antes;
        ``None`` si espera autorización y no la tiene."""
        if self.autorizada_en is None:
            return self.hasta
        if self.hasta is None:
            return self.autorizada_en
        return min(a_utc(self.autorizada_en, "autorizada_en"), a_utc(self.hasta, "hasta"))

    def vigente(self, ahora: datetime) -> bool:
        """``True`` si a ``ahora`` el comercio está en esta pausa."""
        ahora = a_utc(ahora, "ahora")
        if a_utc(self.inicio, "inicio") > ahora:
            return False
        reanudacion = self.reanudacion()
        return reanudacion is None or ahora < a_utc(reanudacion, "reanudacion")


class MotivoPausa(StrEnum):
    """Por qué ``revisar_bloqueo`` decidió lo que decidió."""

    PAUSA = "PAUSA"
    YA_EN_PAUSA = "YA_EN_PAUSA"
    POCAS_CONSULTAS = "POCAS_CONSULTAS"  # menos de block.min_requests en la ventana
    BAJO_EL_UMBRAL = "BAJO_EL_UMBRAL"  # bloqueadas ≤ block.max_blocked_pct


@dataclass(frozen=True, slots=True)
class DecisionPausa:
    """Resultado de revisar la tasa de bloqueo de un comercio. Con ``pausar``, ``escalon`` y
    ``hasta`` dicen la pausa nueva (``hasta`` es ``None`` si queda hasta autorizar)."""

    pausar: bool
    motivo: MotivoPausa
    bloqueadas: int
    total: int
    escalon: int | None = None
    hasta: datetime | None = None

    @property
    def hasta_autorizar(self) -> bool:
        return self.pausar and self.hasta is None

    def pausa(self, comercio: str, ahora: datetime) -> Pausa:
        """La pausa que se guarda (TAB-23) cuando ``pausar``."""
        if not self.pausar or self.escalon is None:
            raise ValueError("la decisión no pausa el comercio")
        return Pausa(
            comercio=comercio,
            inicio=a_utc(ahora, "ahora"),
            hasta=self.hasta,
            escalon=self.escalon,
            bloqueadas=self.bloqueadas,
            total=self.total,
        )


def contar_bloqueo(
    consultas: Iterable[Consulta], ahora: datetime, cfg: Adquisicion
) -> tuple[int, int]:
    """``(bloqueadas, total)`` de las consultas en la ventana que termina en ``ahora``."""
    fin = a_utc(ahora, "ahora")
    inicio = fin - timedelta(minutes=cfg.block.window_minutes)
    bloqueadas = total = 0
    for consulta in consultas:
        instante = a_utc(consulta.instante, "consulta.instante")
        if inicio <= instante <= fin:
            total += 1
            bloqueadas += consulta.resultado is Resultado.BLOQUEADA
    return bloqueadas, total


def _ultima(pausas: Sequence[Pausa]) -> Pausa | None:
    if not pausas:
        return None
    return max(pausas, key=lambda p: a_utc(p.inicio, "inicio"))


def en_pausa(pausas: Iterable[Pausa], ahora: datetime) -> bool:
    """``True`` si alguna de las pausas está vigente a ``ahora``."""
    return any(p.vigente(ahora) for p in pausas)


def _duracion(escalon: int, fase: int, cfg: Adquisicion) -> timedelta | None:
    """Lo que dura la pausa de ese escalón; ``None`` si queda hasta autorizar."""
    if fase == 1 and escalon == 1 and cfg.block.phase1_first_step_until_authorized:
        return None
    pasos = cfg.block.steps_hours
    return timedelta(hours=pasos[escalon - 1]) if escalon <= len(pasos) else None


def duracion_si_repite(pausa: Pausa, fase: int, cfg: Adquisicion) -> timedelta | None:
    """Lo que duraría la pausa siguiente si el comercio vuelve a bloquear dentro de
    ``block.escalation_days`` desde que se reanude ``pausa``; ``None`` si quedaría hasta
    autorizar."""
    return _duracion(pausa.escalon + 1, fase, cfg)


def revisar_bloqueo(
    consultas_ultima_hora: Iterable[Consulta],
    pausas_previas: Sequence[Pausa],
    ahora: datetime,
    fase: int,
    cfg: Adquisicion,
) -> DecisionPausa:
    """Decide si el comercio se pausa a ``ahora`` (A2, A3).

    ``consultas_ultima_hora`` puede traer consultas de fuera de la ventana: se filtran aquí.
    ``pausas_previas`` son las pausas del mismo comercio, en cualquier orden.
    """
    if fase not in (1, 2):
        raise ValueError("fase debe ser 1 o 2")
    ahora = a_utc(ahora, "ahora")
    bloqueadas, total = contar_bloqueo(consultas_ultima_hora, ahora, cfg)
    if en_pausa(pausas_previas, ahora):
        return DecisionPausa(False, MotivoPausa.YA_EN_PAUSA, bloqueadas, total)
    if total < cfg.block.min_requests:
        return DecisionPausa(False, MotivoPausa.POCAS_CONSULTAS, bloqueadas, total)
    if Decimal(bloqueadas) * 100 <= cfg.block.max_blocked_pct * total:
        return DecisionPausa(False, MotivoPausa.BAJO_EL_UMBRAL, bloqueadas, total)

    escalon = 1
    ultima = _ultima(pausas_previas)
    if ultima is not None:
        reanudacion = ultima.reanudacion()
        if reanudacion is not None and ahora - a_utc(reanudacion, "reanudacion") <= timedelta(
            days=cfg.block.escalation_days
        ):
            escalon = ultima.escalon + 1
    escalon = min(escalon, len(cfg.block.steps_hours) + 1)
    dura = _duracion(escalon, fase, cfg)
    hasta = None if dura is None else ahora + dura
    return DecisionPausa(True, MotivoPausa.PAUSA, bloqueadas, total, escalon, hasta)


def autorizar(pausa: Pausa, ahora: datetime, quien: str) -> Pausa:
    """La pausa autorizada por ``quien`` a ``ahora``: el comercio se reanuda en ese instante.
    Una pausa ya reanudada (por su fin o por otra autorización) no cambia."""
    if not isinstance(quien, str) or not quien.strip():
        raise ValueError("autorizar necesita quién autoriza")
    ahora = a_utc(ahora, "ahora")
    if not pausa.vigente(ahora):
        return pausa
    return replace(pausa, autorizada_en=ahora, autorizada_por=quien)
