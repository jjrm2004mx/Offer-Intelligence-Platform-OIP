"""Ventana de agrupación y reintentos (CMP-50; S-29, S-32; design.md §7; RNF-2).

``Ventana`` es un valor inmutable: cada operación devuelve una ventana nueva. Guarda los avisos
que **cuentan** en la ventana (inmediatos y agrupados; el resumen y los avisos de tienda no
entran aquí) y las oportunidades acumuladas en espera de lugar.

Un aviso ocupa un lugar a ``t`` (S-29) si:

- se decidió en ``≤ t`` y a ``t`` todavía no se entregó ni quedó no entregado (lugar apartado,
  también durante sus reintentos), o
- se entregó en ``≤ t`` y la entrega está dentro de ``(t − window_minutes, t]`` (cuenta por la
  hora real de entrega; el límite de abajo es exclusivo).

``cuenta(t)`` se calcula con los instantes guardados, así que vale para cualquier ``t``, antes o
después de los envíos. Los reintentos van en ``primer_intento + retry_minutes[i]`` (S-32); si
falla el último, el aviso queda no entregado en ese instante y libera su lugar.

El tamaño de la ventana, su duración y los reintentos salen de ``alerts`` (PAR-15).

Puro: los instantes llegan como parámetros (con zona); sin reloj, sin I/O y sin red.
"""

from collections.abc import Hashable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from oip.configuracion import Configuracion

__all__ = [
    "Acumulada",
    "AvisoEnVentana",
    "Lugar",
    "Ventana",
]


def _exigir_instante(valor: object, nombre: str) -> None:
    if not isinstance(valor, datetime) or valor.tzinfo is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")


class Lugar(StrEnum):
    """Qué pasó al decidir una oportunidad inmediata en la ventana."""

    APARTADO = "APARTADO"  # aviso individual: aparta su lugar desde que se decide
    ACUMULADO = "ACUMULADO"  # ventana llena: espera al siguiente agrupado


@dataclass(frozen=True)
class AvisoEnVentana:
    """Un aviso individual o agrupado de la ventana.

    ``oportunidades`` son las oportunidades que lleva, en orden de decisión (una en el
    individual). ``fallos`` cuenta los intentos fallidos desde el primero.
    """

    clave: Hashable
    oportunidades: tuple[Hashable, ...]
    agrupado: bool
    decidido_en: datetime
    primer_intento: datetime | None = None
    fallos: int = 0
    entregado_en: datetime | None = None
    no_entregado_en: datetime | None = None

    @property
    def terminado(self) -> bool:
        return self.entregado_en is not None or self.no_entregado_en is not None

    def proximo_intento(self, reintentos: tuple[int, ...]) -> datetime | None:
        """El instante del siguiente intento, o ``None`` si no hay intento pendiente.

        Sin primer intento todavía no hay instante (sale en el siguiente envío del servicio).
        """
        if self.terminado or self.primer_intento is None or self.fallos == 0:
            return None
        return self.primer_intento + timedelta(minutes=reintentos[self.fallos - 1])

    def _fin_del_apartado(self) -> datetime | None:
        return self.entregado_en or self.no_entregado_en


@dataclass(frozen=True)
class Acumulada:
    """Una oportunidad que encontró la ventana llena, con el instante en que se decidió."""

    oportunidad: Hashable
    decidida_en: datetime


@dataclass(frozen=True)
class Ventana:
    """La máquina de estados de S-29 y S-32. Ver el docstring del módulo."""

    max_por_ventana: int
    minutos_ventana: int
    reintentos: tuple[int, ...]
    avisos: tuple[AvisoEnVentana, ...] = ()
    acumuladas: tuple[Acumulada, ...] = ()

    def __post_init__(self) -> None:
        for nombre in ("max_por_ventana", "minutos_ventana"):
            valor = getattr(self, nombre)
            if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
                raise ValueError(f"{nombre} debe ser un entero ≥ 1")
        if not self.reintentos or any(
            isinstance(m, bool) or not isinstance(m, int) or m < 1 for m in self.reintentos
        ):
            raise ValueError("reintentos debe traer minutos enteros > 0")
        if any(b <= a for a, b in zip(self.reintentos, self.reintentos[1:], strict=False)):
            raise ValueError("reintentos debe ser creciente")

    @property
    def _duracion(self) -> timedelta:
        return timedelta(minutes=self.minutos_ventana)

    @classmethod
    def desde_configuracion(cls, configuracion: Configuracion) -> "Ventana":
        """Ventana vacía con ``alerts.grouping`` y ``alerts.retry_minutes`` (PAR-15)."""
        alertas = configuracion.alerts
        if alertas is None:
            raise ValueError("la ventana de avisos necesita la sección alerts (schemaVersion 2)")
        return cls(
            max_por_ventana=alertas.grouping.max_per_window,
            minutos_ventana=alertas.grouping.window_minutes,
            reintentos=tuple(alertas.retry_minutes),
        )

    # --- Cuenta -----------------------------------------------------------------------------

    def ocupa(self, aviso: AvisoEnVentana, t: datetime) -> bool:
        """``True`` si ``aviso`` ocupa un lugar a ``t`` (S-29). Ver el docstring del módulo."""
        fin = aviso._fin_del_apartado()
        if aviso.decidido_en <= t and (fin is None or fin > t):
            return True
        entregado = aviso.entregado_en
        return entregado is not None and entregado <= t and entregado > t - self._duracion

    def cuenta(self, t: datetime) -> int:
        """Número de avisos que ocupan un lugar a ``t``."""
        _exigir_instante(t, "t")
        return sum(1 for aviso in self.avisos if self.ocupa(aviso, t))

    def proximo_evento(self, t: datetime) -> datetime | None:
        """El menor instante ``> t`` en que cambia la cuenta o vence un reintento.

        Considera las entregas que salen de la ventana (``entregado_en + window_minutes``) y los
        reintentos pendientes. ``None`` si no hay ninguno.
        """
        _exigir_instante(t, "t")
        candidatos = []
        for aviso in self.avisos:
            if aviso.entregado_en is not None:
                candidatos.append(aviso.entregado_en + self._duracion)
            siguiente = aviso.proximo_intento(self.reintentos)
            if siguiente is not None:
                candidatos.append(siguiente)
        futuros = [c for c in candidatos if c > t]
        return min(futuros) if futuros else None

    # --- Consultas --------------------------------------------------------------------------

    def aviso(self, clave: Hashable) -> AvisoEnVentana:
        for aviso in self.avisos:
            if aviso.clave == clave:
                return aviso
        raise KeyError(clave)

    def sin_primer_intento(self, t: datetime) -> tuple[AvisoEnVentana, ...]:
        """Avisos apartados a ``t`` que todavía no tienen primer intento, en orden de decisión."""
        _exigir_instante(t, "t")
        return tuple(
            a
            for a in self.avisos
            if a.primer_intento is None and not a.terminado and a.decidido_en <= t
        )

    def vencidos(self, t: datetime) -> tuple[AvisoEnVentana, ...]:
        """Avisos con un reintento vencido a ``t`` (``proximo_intento ≤ t``), del más viejo al
        más nuevo."""
        _exigir_instante(t, "t")
        pendientes = []
        for aviso in self.avisos:
            siguiente = aviso.proximo_intento(self.reintentos)
            if siguiente is not None and siguiente <= t:
                pendientes.append((siguiente, aviso))
        return tuple(a for _, a in sorted(pendientes, key=lambda par: par[0]))

    @property
    def no_entregadas(self) -> tuple[Hashable, ...]:
        """Las oportunidades de los avisos no entregados (tablero, "aviso no entregado")."""
        return tuple(
            o for a in self.avisos if a.no_entregado_en is not None for o in a.oportunidades
        )

    # --- Operaciones ------------------------------------------------------------------------

    def _exigir_orden(self, t: datetime) -> None:
        """Las decisiones se toman de una en una, en orden de tiempo (S-29)."""
        ultimas = [a.decidido_en for a in self.avisos] + [x.decidida_en for x in self.acumuladas]
        if ultimas and t < max(ultimas):
            raise ValueError("las decisiones de la ventana van en orden de tiempo")

    def _claves(self) -> set[Hashable]:
        claves = {a.clave for a in self.avisos}
        claves.update(o for a in self.avisos for o in a.oportunidades)
        claves.update(x.oportunidad for x in self.acumuladas)
        return claves

    def decidir(self, oportunidad: Hashable, t: datetime) -> tuple["Ventana", Lugar]:
        """Decide una oportunidad inmediata a ``t``: aparta un lugar si ``cuenta(t)`` es menor
        que ``max_per_window``; si no, la acumula."""
        _exigir_instante(t, "t")
        self._exigir_orden(t)
        if oportunidad in self._claves():
            raise ValueError(f"la oportunidad {oportunidad!r} ya está en la ventana")
        if self.cuenta(t) < self.max_por_ventana:
            aviso = AvisoEnVentana(oportunidad, (oportunidad,), agrupado=False, decidido_en=t)
            return replace(self, avisos=(*self.avisos, aviso)), Lugar.APARTADO
        acumulada = Acumulada(oportunidad, t)
        return replace(self, acumuladas=(*self.acumuladas, acumulada)), Lugar.ACUMULADO

    def liberar_acumulados(
        self, t: datetime, clave: Hashable | None = None
    ) -> tuple["Ventana", AvisoEnVentana | None]:
        """Si hay acumuladas y ``cuenta(t) < max_per_window``, arma **un** agrupado con todas
        (en orden de decisión) que aparta su lugar en ``t``. ``clave`` identifica el agrupado;
        sin ella es ``("agrupado", *oportunidades)``. Sin acumuladas o sin lugar: ``None``."""
        _exigir_instante(t, "t")
        if not self.acumuladas or self.cuenta(t) >= self.max_por_ventana:
            return self, None
        self._exigir_orden(t)
        oportunidades = tuple(x.oportunidad for x in self.acumuladas)
        clave = ("agrupado", *oportunidades) if clave is None else clave
        if clave in self._claves():
            raise ValueError(f"la clave {clave!r} ya está en la ventana")
        agrupado = AvisoEnVentana(clave, oportunidades, agrupado=True, decidido_en=t)
        return replace(self, avisos=(*self.avisos, agrupado), acumuladas=()), agrupado

    def _cambiar(self, clave: Hashable, **cambios: object) -> "Ventana":
        avisos = tuple(replace(a, **cambios) if a.clave == clave else a for a in self.avisos)
        return replace(self, avisos=avisos)

    def _pendiente(self, clave: Hashable, t: datetime) -> AvisoEnVentana:
        _exigir_instante(t, "t")
        aviso = self.aviso(clave)
        if aviso.terminado:
            raise ValueError(f"el aviso {clave!r} ya terminó")
        return aviso

    def primer_intento(self, clave: Hashable, t: datetime) -> "Ventana":
        """Registra el primer intento de envío del aviso a ``t``."""
        aviso = self._pendiente(clave, t)
        if aviso.primer_intento is not None:
            raise ValueError(f"el aviso {clave!r} ya tiene primer intento")
        if t < aviso.decidido_en:
            raise ValueError("el primer intento no puede ser antes de la decisión")
        return self._cambiar(clave, primer_intento=t)

    def _exigir_intento_debido(self, aviso: AvisoEnVentana, t: datetime) -> None:
        if aviso.primer_intento is None:
            raise ValueError(f"el aviso {aviso.clave!r} no tiene primer intento")
        debido = aviso.proximo_intento(self.reintentos) or aviso.primer_intento
        if t < debido:
            raise ValueError(f"el intento del aviso {aviso.clave!r} todavía no toca")

    def entregado(self, clave: Hashable, t: datetime) -> "Ventana":
        """El intento de ``t`` entregó el aviso: desde ``t`` cuenta por la entrega real."""
        aviso = self._pendiente(clave, t)
        self._exigir_intento_debido(aviso, t)
        return self._cambiar(clave, entregado_en=t)

    def fallo(self, clave: Hashable, t: datetime) -> "Ventana":
        """El intento de ``t`` falló. Si era el último reintento, el aviso queda no entregado en
        ``t`` y libera su lugar (S-32); si no, el siguiente va en
        ``primer_intento + retry_minutes[i]``."""
        aviso = self._pendiente(clave, t)
        self._exigir_intento_debido(aviso, t)
        fallos = aviso.fallos + 1
        if fallos > len(self.reintentos):
            return self._cambiar(clave, fallos=fallos, no_entregado_en=t)
        return self._cambiar(clave, fallos=fallos)
