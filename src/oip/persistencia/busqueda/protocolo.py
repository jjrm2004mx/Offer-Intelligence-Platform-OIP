"""Interfaz ``RepositorioBusqueda`` (CTR-30; CMP-77; d-busqueda-articulo design.md §5 y §8).

Lo que el servicio de búsqueda (CMP-75, en el ``tick`` de ``oip-ingesta``), ``oip-avisos``
(🔎 y 🛑) y el CLI (``oip solicitud``) pueden pedir a la base: las solicitudes de cliente de la
parte B que aún no tienen búsqueda, las búsquedas (TAB-30), sus trabajos ``REQUEST`` de la cola
de A (TAB-21 con ``search_id``) y sus opciones (TAB-31). La implementan
``RepositorioBusquedaMemoria`` y ``RepositorioBusquedaPostgres`` con el mismo comportamiento:
la batería de ``tests/test_t73_repositorio.py`` corre sobre las dos.

Reglas (las mismas de los repositorios de A, B y C):

- Cada método que escribe es **una** transacción y las transiciones son **condicionales**
  (DEC-176): ``guardar_plan`` solo planea una búsqueda sin plan; ``guardar_lista`` no cambia una
  búsqueda ``LISTA``; ``marcar_aviso`` solo marca lo que nadie marcó.
- El instante lo pasa quien llama: el repositorio no lee el reloj.
- El repositorio **no decide**: qué comercios se consultan, la caché de 1 h, el cierre a la hora
  y la lista los decide ``oip.busqueda``.
- El alias del cliente **no sale** del repositorio: ``SolicitudGuardada.solicitud`` lo trae
  oculto (``ALIAS_OCULTO``) y en PostgreSQL ``oip_ingesta`` ni siquiera puede leerlo (MIG-0011
  le da ``SELECT`` en ``client_request`` sin esa columna).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

from oip.busqueda.modelos import EstadoComercio, Item, Resultado
from oip.entradas.capturas import Modalidad, SolicitudCliente
from oip.persistencia.busqueda.tablas import EstadoBusqueda, GrupoGuardado

if TYPE_CHECKING:
    from oip.adquisicion.planificador import Trabajo
    from oip.busqueda.modelos import ListaDeOpciones

__all__ = [
    "ALIAS_OCULTO",
    "AvisoBusqueda",
    "Busqueda",
    "OpcionGuardada",
    "RepositorioBusqueda",
    "SolicitudGuardada",
    "TipoAvisoBusqueda",
]

#: El alias con que el repositorio entrega una solicitud: el servicio no lo necesita.
ALIAS_OCULTO = "(oculto)"


class TipoAvisoBusqueda(StrEnum):
    """Qué aviso de una búsqueda falta mandar (guía §10.1; design.md §7)."""

    LISTA = "LISTA"  # 🔎 Búsqueda N lista
    TARDE = "TARDE"  # 🛑 Búsqueda N sin terminar a la hora


@dataclass(frozen=True, slots=True)
class SolicitudGuardada:
    """Un ``client_request`` (TAB-09) con su carga: ``cargada_en`` es el fin de la carga y
    ``id_configuracion`` la versión con que se cargó (TAB-02)."""

    id: UUID
    solicitud: SolicitudCliente
    cargada_en: dt.datetime
    id_configuracion: int
    extra: bool = False  # solo al pedirla en el tablero (DEC-389)


@dataclass(frozen=True, slots=True)
class Busqueda:
    """Una fila de TAB-30. ``comercios`` es ``None`` mientras no se planea; después, el estado
    de cada comercio de PAR-02 (``PENDIENTE`` = se le pidió y aún no termina)."""

    numero: int
    solicitud: UUID
    id_configuracion: int
    items: tuple[str, ...]
    estado: EstadoBusqueda
    iniciada_en: dt.datetime
    planeada_en: dt.datetime | None = None
    terminada_en: dt.datetime | None = None
    avisada_tarde_en: dt.datetime | None = None
    avisada_lista_en: dt.datetime | None = None
    resultado: Resultado | None = None
    comercios: Mapping[str, EstadoComercio] | None = None
    modalidad_sugerida: Modalidad | None = None
    tasa_impuesto_pct: Decimal | None = None
    extra: bool = False  # puede usar consultas extra del mes (DEC-389)


@dataclass(frozen=True, slots=True)
class OpcionGuardada:
    """Una fila de TAB-31. En las dos filas de un par (``PAR``), ``total``, ``impuesto``,
    ``ahorro`` y ``ahorro_pct`` son los **del par**; ``piezas``, precio y envío, los de su
    parte. ``ahorro`` y los costos aparte van en la recomendada."""

    posicion: int
    grupo: GrupoGuardado
    recomendada: bool
    item: str | None
    observaciones: tuple[UUID, ...]
    comercio: str
    cadena: str
    sucursal: str | None
    vendedor: str
    estado: str
    modo_compra: str
    precio: Decimal
    envio: Decimal
    piezas: int
    disponibles: int | None
    total: Decimal
    impuesto: Decimal
    disponibilidad: str
    confianza: str | None
    calidad: str | None
    consultada_en: dt.datetime
    url: str
    motivo: str | None = None
    marcas: tuple[str, ...] = ()
    ahorro: Decimal | None = None
    ahorro_pct: Decimal | None = None
    viaje: Decimal | None = None
    entrega: Decimal | None = None


@dataclass(frozen=True, slots=True)
class AvisoBusqueda:
    """Un aviso que falta mandar: la búsqueda y, para el 🔎, su recomendada (si hay)."""

    tipo: TipoAvisoBusqueda
    busqueda: Busqueda
    recomendada: OpcionGuardada | None


@runtime_checkable
class RepositorioBusqueda(Protocol):
    """CTR-30. Ver el docstring del módulo."""

    # --- Solicitudes (TAB-09 de la parte B) ---------------------------------------------

    def solicitudes_sin_busqueda(self) -> tuple[SolicitudGuardada, ...]:
        """Los ``client_request`` sin ninguna búsqueda cuya carga ya terminó con una versión de
        configuración del esquema "4" o posterior (las de "1" a "3" nunca se buscan: la parte D
        empieza con "4"), por fin de la carga e ``id``."""
        ...

    def solicitud(self, id_: UUID) -> SolicitudGuardada | None: ...

    def productos_de(self, item: Item) -> tuple[UUID, ...]:
        """Los productos de TAB-03 que son ese artículo: el del GTIN-14 o los de ese modelo
        normalizado (``normalizar_modelo``), por ``id``."""
        ...

    # --- Búsquedas (TAB-30) -------------------------------------------------------------

    def crear(
        self, solicitud: SolicitudGuardada, iniciada_en: dt.datetime, *, solo_si_no_hay: bool
    ) -> int | None:
        """Una búsqueda ``BUSCANDO`` de la solicitud y su número. Con ``solo_si_no_hay`` (el
        disparo al cargar), ``None`` sin escribir si la solicitud ya tiene una."""
        ...

    def leer(self, numero: int) -> Busqueda | None: ...

    def abiertas(self) -> tuple[Busqueda, ...]:
        """Las ``BUSCANDO`` y ``PARCIAL``, por número."""
        ...

    def listar(self, *, estado: EstadoBusqueda | None = None) -> tuple[Busqueda, ...]:
        """Todas (o las de ``estado``), por número."""
        ...

    def guardar_plan(
        self,
        numero: int,
        comercios: Mapping[str, EstadoComercio],
        trabajos: Sequence[Trabajo],
        ahora: dt.datetime,
    ) -> bool:
        """En una transacción: el estado de cada comercio y los ``REQUEST`` de la búsqueda
        (TAB-21 con ``search_id``). ``False`` sin escribir si ya estaba planeada."""
        ...

    def trabajos(self, numero: int) -> tuple[Trabajo, ...]:
        """Los trabajos de la búsqueda, por ``id``."""
        ...

    def guardar_lista(
        self,
        numero: int,
        lista: ListaDeOpciones,
        estado: EstadoBusqueda,
        comercios: Mapping[str, EstadoComercio],
        ahora: dt.datetime,
    ) -> bool:
        """En una transacción: reemplaza las opciones (TAB-31), el resultado, el estado de los
        comercios y pasa a ``estado`` (``PARCIAL`` o ``LISTA``) con ``finished_at = ahora``.
        ``False`` sin escribir si la búsqueda no existe o ya está ``LISTA``."""
        ...

    def opciones(self, numero: int) -> tuple[OpcionGuardada, ...]:
        """Las opciones de la búsqueda, por posición."""
        ...

    # --- Avisos ------------------------------------------------------------------------

    def avisos_pendientes(self) -> tuple[AvisoBusqueda, ...]:
        """Lo que falta avisar, por número: el 🛑 de una ``PARCIAL`` sin ``late_notified_at``
        y el 🔎 de una ``LISTA`` sin ``ready_notified_at`` (con su recomendada)."""
        ...

    def marcar_aviso(self, numero: int, tipo: TipoAvisoBusqueda, ahora: dt.datetime) -> bool:
        """Marca el aviso como mandado, solo si nadie lo marcó antes (y, el 🛑, solo si la
        búsqueda sigue ``PARCIAL``)."""
        ...
