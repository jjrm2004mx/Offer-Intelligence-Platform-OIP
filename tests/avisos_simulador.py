"""Simulador de la ventana de avisos para las pruebas de T55 (C7, C11, C15).

Recorre los eventos en orden de tiempo sobre una ``Ventana`` (CMP-50) con un guion de entregas:

- cada oportunidad se decide a la hora de su evaluación, en el orden dado;
- un aviso individual se intenta ``demora`` después de su decisión (2 min en C7 y C15);
- un agrupado se intenta en el instante en que se libera;
- ``fallos[clave]`` intentos seguidos fallan (4 = el primero y los 3 reintentos: no entregado);
  sin entrada, el primer intento se entrega. La clave de un agrupado es
  ``("agrupado", *oportunidades)``.

En cada instante, como el ``tick`` del servicio (design.md §2): primero las decisiones, después
los intentos que tocan y al final la liberación de las acumuladas.

Puro y sin reloj: solo para pruebas.
"""

from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from oip.avisos.ventana import Lugar, Ventana


@dataclass
class Simulacion:
    """Lo que pasó: la ventana final, la cuenta que vio cada decisión y la bitácora."""

    ventana: Ventana
    vistas: dict[Hashable, int] = field(default_factory=dict)
    lugares: dict[Hashable, Lugar] = field(default_factory=dict)
    eventos: list[tuple[datetime, str, Hashable]] = field(default_factory=list)

    def intentos(self, clave: Hashable) -> list[datetime]:
        return [t for t, tipo, c in self.eventos if c == clave and tipo in ("entregado", "fallo")]

    def entregado_en(self, clave: Hashable) -> datetime | None:
        return self.ventana.aviso(clave).entregado_en

    @property
    def agrupados(self) -> list[tuple[datetime, tuple[Hashable, ...]]]:
        return [(a.decidido_en, a.oportunidades) for a in self.ventana.avisos if a.agrupado]

    @property
    def individuales(self) -> list[Hashable]:
        return [a.clave for a in self.ventana.avisos if not a.agrupado]


def simular(
    ventana: Ventana,
    evaluaciones: Iterable[tuple[Hashable, datetime]],
    *,
    fallos: Mapping[Hashable, int] | None = None,
    demora: timedelta = timedelta(minutes=2),
    hasta: datetime | None = None,
) -> Simulacion:
    """Corre el guion hasta que no queda nada (o hasta ``hasta``, inclusive)."""
    fallos = dict(fallos or {})
    pendientes = list(evaluaciones)
    sim = Simulacion(ventana)

    def debido(aviso) -> datetime:
        return aviso.decidido_en if aviso.agrupado else aviso.decidido_en + demora

    def intentar(clave: Hashable, t: datetime) -> None:
        aviso = sim.ventana.aviso(clave)
        if aviso.fallos < fallos.get(clave, 0):
            sim.ventana = sim.ventana.fallo(clave, t)
            sim.eventos.append((t, "fallo", clave))
            if sim.ventana.aviso(clave).no_entregado_en is not None:
                sim.eventos.append((t, "no_entregado", clave))
        else:
            sim.ventana = sim.ventana.entregado(clave, t)
            sim.eventos.append((t, "entregado", clave))

    def siguiente(t: datetime | None) -> datetime | None:
        candidatos = [e for _, e in pendientes]
        candidatos += [debido(a) for a in sim.ventana.avisos if a.primer_intento is None]
        if t is not None:
            evento = sim.ventana.proximo_evento(t)
            if evento is not None:
                candidatos.append(evento)
        futuros = [c for c in candidatos if t is None or c > t]
        return min(futuros) if futuros else None

    t = siguiente(None)
    while t is not None and (hasta is None or t <= hasta):
        # 1. Decisiones de este instante, en el orden de evaluación.
        while pendientes and pendientes[0][1] == t:
            oportunidad, _ = pendientes.pop(0)
            sim.vistas[oportunidad] = sim.ventana.cuenta(t)
            sim.ventana, lugar = sim.ventana.decidir(oportunidad, t)
            sim.lugares[oportunidad] = lugar
            sim.eventos.append((t, lugar.value.lower(), oportunidad))
        # 2. Primeros intentos y reintentos que tocan.
        for aviso in sim.ventana.sin_primer_intento(t):
            if debido(aviso) <= t:
                sim.ventana = sim.ventana.primer_intento(aviso.clave, t)
                intentar(aviso.clave, t)
        for aviso in sim.ventana.vencidos(t):
            intentar(aviso.clave, t)
        # 3. Las acumuladas salen en un agrupado si la cuenta bajó del máximo.
        sim.ventana, agrupado = sim.ventana.liberar_acumulados(t)
        if agrupado is not None:
            sim.eventos.append((t, "agrupado", agrupado.clave))
            sim.ventana = sim.ventana.primer_intento(agrupado.clave, t)
            intentar(agrupado.clave, t)
        t = siguiente(t)
    return sim
