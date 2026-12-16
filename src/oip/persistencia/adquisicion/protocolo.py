"""Interfaz ``RepositorioAdquisicion`` (CTR-25; CMP-64; design.md §7 y §9) y sus tipos.

Lo que el servicio del planificador (CMP-66), ``oip-ingesta`` (CMP-65, T66) y ``oip-avisos``
(los avisos 🛑) pueden pedir a la base: la cola de trabajos (TAB-21), la bitácora (TAB-22), las
pausas (TAB-23), los avisos de adquisición (TAB-24), los recibos del Worker (TAB-25), el latido
(TAB-26) y una lectura de la parte B (lo que se sigue, para planificar). La implementan
``RepositorioAdquisicionMemoria`` y ``RepositorioAdquisicionPostgres`` con el mismo
comportamiento: la batería de ``tests/test_t65_repositorio.py`` corre sobre las dos.

Reglas comunes (las mismas de los repositorios de B y C):

- **Transacciones:** cada método que escribe es **una** transacción: o queda todo o nada.
- **Transiciones condicionales** (DEC-176): ``tomar`` y ``cerrar`` solo cambian un trabajo que
  sigue en el estado (y con los intentos) que leyeron; dos tomas simultáneas nunca toman el
  mismo trabajo y un resultado repetido no lo cierra dos veces.
- **A un instante:** el instante lo pasa siempre quien llama: el repositorio no lee el reloj.
- **Errores:** una clave o restricción violada levanta ``ErrorDeIntegridad`` con el nombre de
  la restricción (el mismo en memoria y en PostgreSQL); un valor que no cabe en su columna,
  ``TypeError`` o ``ValueError`` antes de escribir. Ningún mensaje lleva la URL, la contraseña,
  el SQL ni los valores (RNF-8).
- El repositorio **no decide**: no aplica RN-010 (pausas, reintentos, caché, prioridad entre
  comercios); eso lo hacen ``oip.adquisicion`` y el servicio. Solo ordena la cola como
  ``planificador.elegir`` (prioridad, después el que espera desde antes, después el ``id``).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from oip.adquisicion.pausas import Consulta, Pausa
    from oip.adquisicion.planificador import Catalogo, Trabajo
    from oip.adquisicion.reintentos import SiguienteIntento
    from oip.adquisicion.tipos import Resultado
    from oip.configuracion import ModoAcceso

__all__ = [
    "AvisoAdquisicion",
    "ClaseAvisoAdquisicion",
    "ConsultaRegistrada",
    "Latido",
    "Recibo",
    "RepositorioAdquisicion",
]


class ClaseAvisoAdquisicion(StrEnum):
    """``acquisition_notice.kind`` (TAB-24): qué problema operativo se avisa con 🛑."""

    PAUSA = "PAUSA"  # un comercio quedó en pausa por bloqueo (A2, A3)
    WORKER_CAIDO = "WORKER_CAIDO"  # sin latido con trabajos esperando (A6 c)
    IDENTIDAD = "IDENTIDAD"  # latido con una fase o un equipo no autorizados (A6 b)


@dataclass(frozen=True, slots=True)
class ConsultaRegistrada:
    """Una consulta del Worker para la bitácora (TAB-22): sin HTML, cookies ni IP."""

    id: UUID
    trabajo: str
    comercio: str
    instante: dt.datetime
    resultado: Resultado
    fase: int
    duracion_ms: int | None = None
    modo_acceso: ModoAcceso | None = None
    codigo_error: str | None = None


@dataclass(frozen=True, slots=True)
class AvisoAdquisicion:
    """Un aviso 🛑 (TAB-24). Con ``PAUSA`` lleva el comercio, el escalón, hasta cuándo
    (``None`` = hasta autorizar) y la tasa que lo causó. ``aviso`` es el mensaje de TAB-13 que
    lo llevó (``None`` mientras ``oip-avisos`` no lo toma)."""

    id: UUID
    clase: ClaseAvisoAdquisicion
    levantado_en: dt.datetime
    comercio: str | None = None
    escalon: int | None = None
    hasta: dt.datetime | None = None
    bloqueadas: int | None = None
    total: int | None = None
    aviso: UUID | None = None


@dataclass(frozen=True, slots=True)
class Latido:
    """El último latido aceptado o el último rechazado (TAB-26): sin el equipo ni la IP."""

    aceptado: bool
    fase: int
    visto_en: dt.datetime


@dataclass(frozen=True, slots=True)
class Recibo:
    """Lo que el Core hizo con una observación de un resultado (TAB-25; DEC-349 10): la
    carga que la recibió o el origen del rechazo."""

    trabajo: str
    clave_idempotencia: str
    recibido_en: dt.datetime
    carga: UUID | None = None
    motivo_rechazo: str | None = None


@runtime_checkable
class RepositorioAdquisicion(Protocol):
    """CTR-25. Ver el docstring del módulo."""

    # --- Cola (TAB-21) ------------------------------------------------------------------

    def crear_trabajos(self, trabajos: Iterable[Trabajo]) -> None:
        """Inserta los trabajos (``PENDIENTE``, sin intentos); repetir un ``id`` es
        ``ErrorDeIntegridad``."""
        ...

    def leer_trabajo(self, id_: str) -> Trabajo | None: ...

    def trabajos_abiertos(self) -> tuple[Trabajo, ...]:
        """``PENDIENTE``, ``TOMADO`` y ``REINTENTO``, por ``id``."""
        ...

    def trabajos_creados_desde(self, instante: dt.datetime) -> tuple[Trabajo, ...]:
        """Los creados en ``instante`` o después (en cualquier estado), por ``id``."""
        ...

    def tomar(
        self, comercios: Collection[str], ahora: dt.datetime, plazo: dt.datetime
    ) -> Trabajo | None:
        """Pasa a ``TOMADO`` (con ``plazo``) el siguiente trabajo ``PENDIENTE`` o ``REINTENTO``
        de ``comercios`` cuyo turno ya llegó, en el orden de ``planificador.elegir``, y lo
        devuelve; ``None`` si no hay. Dos tomas simultáneas nunca devuelven el mismo."""
        ...

    def cerrar(
        self, intentos_previos: int, consulta: ConsultaRegistrada, siguiente: SiguienteIntento
    ) -> bool:
        """Registra ``consulta`` en la bitácora y deja su trabajo en ``siguiente`` con un
        intento más, en una transacción, solo si el trabajo sigue abierto con
        ``intentos_previos`` intentos. Si no (ya cerrado u otro resultado llegó antes), no
        escribe nada y devuelve ``False``."""
        ...

    def barrer(self, ahora: dt.datetime) -> int:
        """Re-encola (``PENDIENTE``, sin toma) los ``TOMADO`` cuyo plazo ya pasó a ``ahora``;
        devuelve cuántos."""
        ...

    # --- Bitácora (TAB-22) --------------------------------------------------------------

    def consultas(
        self, comercio: str, desde: dt.datetime, hasta: dt.datetime
    ) -> tuple[Consulta, ...]:
        """Las consultas de ``comercio`` con ``desde ≤ instante ≤ hasta``, por instante. No
        incluye las de un ``codigo_error`` sin consulta (``tipos.CODIGOS_SIN_CONSULTA``, T66):
        el Worker no llegó a consultar, así que no cuentan en la tasa ni en el tope diario."""
        ...

    # --- Pausas (TAB-23) y avisos (TAB-24) ----------------------------------------------

    def pausas(self, comercio: str | None = None) -> tuple[Pausa, ...]:
        """Las pausas de ``comercio`` (todas si ``None``), por comercio e inicio."""
        ...

    def guardar_pausa(self, pausa: Pausa, aviso: AvisoAdquisicion | None = None) -> None:
        """Inserta o reemplaza la pausa (clave: comercio e inicio) y, si se da, inserta su
        aviso, en una transacción."""
        ...

    def avisar(self, aviso: AvisoAdquisicion) -> None:
        """Inserta un aviso; repetir su ``id`` es ``ErrorDeIntegridad``."""
        ...

    def avisos(
        self, *, clase: ClaseAvisoAdquisicion | None = None, pendientes: bool = False
    ) -> tuple[AvisoAdquisicion, ...]:
        """Los avisos (de ``clase``; solo los que nadie tomó si ``pendientes``), por instante e
        ``id``."""
        ...

    def marcar_aviso(self, id_: UUID, aviso: UUID) -> bool:
        """Liga el aviso con el mensaje de TAB-13 que lo lleva, solo si nadie lo tomó antes."""
        ...

    # --- Latido (TAB-26) y recibos (TAB-25) ---------------------------------------------

    def latido(self, latido: Latido) -> None:
        """Guarda el latido como el último aceptado o el último rechazado."""
        ...

    def ultimo_latido(self, *, aceptado: bool) -> Latido | None: ...

    def guardar_recibo(self, recibo: Recibo) -> None:
        """Inserta un recibo; repetir trabajo y clave es ``ErrorDeIntegridad``."""
        ...

    def recibos(self, trabajo: str) -> tuple[Recibo, ...]: ...

    # --- Parte B ------------------------------------------------------------------------

    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        """Lo que se sigue a ``ahora`` (CMP-63): cada publicación de la parte B (por primera
        vez vista y ``id``) con el instante de su último precio, y cada producto con una
        observación ``confirmed`` (por ``id``) con el de su última ficha de Amazon. Nada
        posterior a ``ahora``."""
        ...
