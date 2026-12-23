"""Interfaz de los cambios de configuración hechos en el tablero (CMP-93; CTR-36).

``RepositorioCambios`` lee las versiones de TAB-01 con su cambio de TAB-32, guarda una versión
nueva **solo si** la activa sigue siendo la que se estaba viendo y lleva el avance de volver a
calcular las ofertas (DEC-362). Dos implementaciones con la misma batería de contrato:
``RepositorioCambiosMemoria`` y ``RepositorioCambiosPostgres``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, runtime_checkable
from uuid import UUID

from oip.catalogos import Nivel, Resultado
from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.configurable.tablas import MAX_NOTA, TipoCambio
from oip.persistencia.repositorios import ErrorRepositorio, VersionConfiguracion

__all__ = [
    "ORIGEN_TABLERO",
    "Avance",
    "BaseCambiada",
    "Cambio",
    "CambioNuevo",
    "NoSePuedeGuardar",
    "OfertaVigente",
    "RepositorioCambios",
    "VersionGuardada",
    "nombre_de_version",
]

#: ``config_version.source_file`` de una versión guardada desde el tablero.
ORIGEN_TABLERO = "tablero"


class BaseCambiada(ErrorRepositorio):
    """La versión activa ya no es la que se estaba viendo: alguien guardó antes."""

    def __init__(self) -> None:
        super().__init__("la configuración activa cambió mientras se editaba")


class NoSePuedeGuardar(ErrorRepositorio):
    """Falta la conexión con permiso de escribir (rol ``oip_config``)."""

    def __init__(self) -> None:
        super().__init__("el tablero no tiene permiso de guardar la configuración")


def nombre_de_version(dia: dt.date, base: int) -> str:
    """``version`` de un cambio del tablero: el día y el número que sigue a la versión que se
    estaba viendo. Es único porque cada versión solo puede tener una siguiente."""
    return f"{dia.isoformat()}.T{base + 1}"


@dataclass(frozen=True, slots=True)
class CambioNuevo:
    """Lo que acompaña a una versión nueva. ``base`` es la versión que se estaba viendo;
    ``restaurada``, la versión a la que se vuelve (solo en un regreso); ``recalcula``, si los
    valores que cambiaron mueven la evaluación de las ofertas."""

    base: int
    autor: str
    nota: str | None = None
    restaurada: int | None = None
    recalcula: bool = True

    def __post_init__(self) -> None:
        if not self.autor.strip():
            raise ValueError("autor: obligatorio")
        if self.nota is not None and not 1 <= len(self.nota.strip()) <= MAX_NOTA:
            raise ValueError(f"nota: de 1 a {MAX_NOTA} letras; sin nota, None")

    @property
    def tipo(self) -> TipoCambio:
        return TipoCambio.CAMBIO if self.restaurada is None else TipoCambio.REGRESO


@dataclass(frozen=True, slots=True)
class Avance:
    """Cuántas ofertas van de las que se vuelven a calcular, y cuántas cambiaron de nivel o de
    resultado."""

    total: int
    hechas: int
    cambiaron: int
    terminado_en: dt.datetime | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.cambiaron <= self.hechas <= self.total:
            raise ValueError("avance: 0 ≤ cambiaron ≤ hechas ≤ total")
        if self.terminado_en is not None and self.hechas != self.total:
            raise ValueError("avance: termina cuando están todas")


@dataclass(frozen=True, slots=True)
class Cambio:
    """Una fila de TAB-32. ``avance`` es ``None`` mientras ``oip-ingesta`` no empieza."""

    version: int
    base: int
    tipo: TipoCambio
    restaurada: int | None
    autor: str
    nota: str | None
    guardado_en: dt.datetime
    recalcula: bool
    avance: Avance | None = None

    @property
    def recalculando(self) -> bool:
        return self.recalcula and (self.avance is None or self.avance.terminado_en is None)


@dataclass(frozen=True, slots=True)
class VersionGuardada:
    """Una versión de TAB-01 sin su contenido y, si se hizo en el tablero, su cambio."""

    id: int
    version: str
    sha256: str
    archivo: str
    cargada_en: dt.datetime
    cambio: Cambio | None


@dataclass(frozen=True, slots=True)
class OfertaVigente:
    """La evaluación vigente de una publicación, como se ve en el tablero. ``ganancia`` es la
    ganancia total de su canal elegido, la que suma la pantalla Inicio."""

    id: UUID
    producto: str
    resultado: Resultado
    nivel: Nivel | None
    ganancia: Decimal | None = None


@runtime_checkable
class RepositorioCambios(Protocol):
    @property
    def puede_guardar(self) -> bool:
        """Falso si solo hay conexión de lectura."""
        ...

    def activa(self, instante: dt.datetime) -> VersionConfiguracion | None:
        """La versión activa a ``instante`` (la misma regla de TAB-01)."""
        ...

    def version(self, id_: int) -> VersionConfiguracion | None: ...

    def historial(self, instante: dt.datetime, maximo: int) -> tuple[VersionGuardada, ...]:
        """Las versiones a ``instante``, de la más nueva a la más vieja."""
        ...

    def cambio(self, id_: int) -> Cambio | None:
        """El cambio de una versión; ``None`` si vino de un archivo."""
        ...

    def guardar(
        self, configuracion: ConfiguracionVersionada, cambio: CambioNuevo, ahora: dt.datetime
    ) -> VersionConfiguracion:
        """Guarda la versión y su cambio en una transacción. Levanta ``BaseCambiada`` si la activa
        ya no es ``cambio.base`` y ``NoSePuedeGuardar`` sin permiso de escribir. La versión nueva
        queda activa: su ``loaded_at`` es ``ahora`` o, si hiciera falta, justo después de la
        anterior."""
        ...

    def anotar_avance(self, id_: int, avance: Avance) -> None:
        """Guarda el avance de volver a calcular las ofertas (lo hace ``oip-ingesta``)."""
        ...

    def ofertas(self, instante: dt.datetime) -> tuple[OfertaVigente, ...]:
        """Las vigentes a ``instante``: primero las que tienen nivel, después las que esperan
        revisión y al final las descartadas; en cada grupo, de la más nueva a la más vieja."""
        ...

    def contextos(self, ids: Iterable[UUID]) -> Mapping[UUID, ContextoEvaluacion]:
        """Los datos con que se evaluó cada una (``input_snapshot``, CTR-06). Una que no se puede
        leer no viene: no detiene a las demás (DEC-363)."""
        ...
