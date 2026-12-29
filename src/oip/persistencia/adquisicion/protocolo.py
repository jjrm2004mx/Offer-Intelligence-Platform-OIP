"""Interfaz ``RepositorioAdquisicion`` (CTR-25; CMP-64; design.md §7 y §9) y sus tipos.

Lo que el servicio del planificador (CMP-66), ``oip-ingesta`` (CMP-65, T66) y ``oip-avisos``
(los avisos 🛑) pueden pedir a la base: la cola de trabajos (TAB-21), la bitácora (TAB-22), las
pausas (TAB-23), los avisos de adquisición (TAB-24), los recibos del Worker (TAB-25), el latido
(TAB-26), el catálogo de descubiertos (TAB-28 páginas y TAB-29 productos; DEC-355, T77) y una
lectura de la parte B (lo que se sigue, para planificar). La implementan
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
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from oip.adquisicion.equipo import ReporteWorker
    from oip.adquisicion.pausas import Consulta, Pausa
    from oip.adquisicion.planificador import (
        Catalogo,
        DatosFicha,
        DescubiertoPendiente,
        Trabajo,
    )
    from oip.adquisicion.reintentos import SiguienteIntento
    from oip.adquisicion.tipos import Resultado
    from oip.configuracion import ModoAcceso

__all__ = [
    "AvisoAdquisicion",
    "ClaseAvisoAdquisicion",
    "ConsultaRegistrada",
    "Latido",
    "PaginaDescubierta",
    "ProductoDescubierto",
    "Recibo",
    "RepositorioAdquisicion",
]


class ClaseAvisoAdquisicion(StrEnum):
    """``acquisition_notice.kind`` (TAB-24): qué problema operativo se avisa con 🛑."""

    PAUSA = "PAUSA"  # un comercio quedó en pausa por bloqueo (A2, A3)
    WORKER_CAIDO = "WORKER_CAIDO"  # sin latido con trabajos esperando (A6 c)
    IDENTIDAD = "IDENTIDAD"  # latido con una fase o un equipo no autorizados (A6 b)
    #: la fuente externa de descubrimiento mandó un ALTO (DEC-355; T77): lleva el comercio y
    #: el motivo; no abre pausa del comercio.
    DESCUBRIMIENTO_ALTO = "DESCUBRIMIENTO_ALTO"


@dataclass(frozen=True, slots=True)
class ConsultaRegistrada:
    """Una consulta del Worker para la bitácora (TAB-22): sin HTML, cookies ni IP. Sin
    ``trabajo`` solo el ``ALTO`` de la fuente externa de descubrimiento (``modo_acceso`` =
    ``navegador``, T77)."""

    id: UUID
    trabajo: str | None
    comercio: str
    instante: dt.datetime
    resultado: Resultado
    fase: int
    duracion_ms: int | None = None
    modo_acceso: ModoAcceso | str | None = None  # "navegador": solo el ALTO sin trabajo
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
    motivo: str | None = None  # solo DESCUBRIMIENTO_ALTO: el motivo de CTR-35 §3 (T77)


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


@dataclass(frozen=True, slots=True)
class PaginaDescubierta:
    """Una página de ofertas recibida por ``POST /v1/descubrimientos`` (TAB-28; CTR-35). Guarda
    también lo que se respondió (``aceptados``, ``nuevos``, ``a_track``, ``rechazados``) para
    responder lo mismo a una repetición. Sin HTML, cookies ni IP."""

    id: UUID
    clave_idempotencia: str
    comercio: str
    fuente: str
    categoria: str
    categoria_oip: str | None
    url: str
    nao: int
    tienda: str
    visto_en: dt.datetime
    estado: str
    motivo: str | None
    recibida_en: dt.datetime
    aceptados: int
    nuevos: int
    a_track: int
    rechazados: tuple[tuple[str, str], ...] = ()  # (itemId, motivo)


@dataclass(frozen=True, slots=True)
class ProductoDescubierto:
    """Un producto visto en una página (una fila de TAB-29 por comercio, ``item_id`` y tienda).
    ``pasa_filtro`` es el filtro previo (A7) con lo que se vio esta vez."""

    comercio: str
    item_id: str
    tienda: str
    url: str
    modelo: str | None
    nombre: str
    precio_anterior: Decimal | None
    precio_actual: Decimal
    categoria: str
    categoria_oip: str | None
    visto_en: dt.datetime
    pasa_filtro: bool
    pagina: UUID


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

    def sin_presupuesto(self, desde: dt.datetime, hasta: dt.datetime) -> frozenset[tuple[str, str]]:
        """``(comercio, trabajo)`` de lo que el Worker entregó con ``desde ≤ instante ≤ hasta``
        sin consultar porque ya no le quedaban consultas del servicio externo (DEC-369)."""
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

    def guardar_reporte(self, reporte: ReporteWorker) -> None:
        """Reemplaza lo último que dijo la PC (TAB-36; DEC-378)."""
        ...

    def guardar_recibo(self, recibo: Recibo) -> None:
        """Inserta un recibo; repetir trabajo y clave es ``ErrorDeIntegridad``."""
        ...

    def recibos(self, trabajo: str) -> tuple[Recibo, ...]: ...

    # --- Descubiertos (TAB-28, TAB-29; DEC-355, T77) -------------------------------------

    def guardar_descubrimiento(
        self,
        pagina: PaginaDescubierta,
        productos: Sequence[ProductoDescubierto],
        *,
        consulta: ConsultaRegistrada | None = None,
        aviso: AvisoAdquisicion | None = None,
    ) -> bool:
        """En una transacción: la página, cada producto (nuevo, o el ya visto con una vez más,
        su primera y última vez y, si esta vista es la más reciente, sus precios, nombre,
        categoría y filtro) y, con un ``ALTO``, su fila de bitácora y su aviso. ``False`` sin
        escribir nada si ya había una página con la misma ``clave_idempotencia``."""
        ...

    def pagina_descubierta(self, clave: str) -> PaginaDescubierta | None:
        """La página guardada con esa ``clave_idempotencia``."""
        ...

    def descubiertos_ya_vistos(self, comercio: str, tienda: str, items: Iterable[str]) -> int:
        """Cuántos de ``items`` ya tienen fila en TAB-29 para ``comercio`` y ``tienda``."""
        ...

    def categorias_descubiertas(
        self, comercio: str, tienda: str, items: Iterable[str]
    ) -> dict[str, str]:
        """La ``category`` de OIP que ya tiene cada uno de ``items`` en TAB-29 (T94); los que no
        están o no la tienen, fuera."""
        ...

    def descubiertos_pendientes(self) -> tuple[DescubiertoPendiente, ...]:
        """Los productos de TAB-29 con descuento anunciado la última vez que se vieron, con o sin
        ``categoria_oip`` (DEC-382), sin publicación enlazada y sin un ``TRACK`` ``HECHO`` de su URL
        (por comercio y URL; una URL por comercio aunque se viera en varias tiendas)."""
        ...

    def enlazar_descubiertos(self, comercio: str) -> int:
        """Liga cada producto de TAB-29 de ``comercio`` sin publicación con la de la parte B de
        su misma URL canónica y tienda (TAB-04); devuelve cuántos ligó."""
        ...

    # --- Parte B ------------------------------------------------------------------------

    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        """Lo que se sigue a ``ahora`` (CMP-63): cada publicación de la parte B (por primera
        vez vista y ``id``) con el instante de su último precio, la ``category`` de su
        producto y si tiene una oportunidad abierta a ``ahora`` (T77), y cada producto con una
        observación ``confirmed`` (por ``id``) con el de su última ficha de Amazon, y por comercio
        y ``category`` la última página ``OK`` que leyó la fuente externa (TAB-28; T94). Nada
        posterior a ``ahora``."""
        ...

    def datos_ficha(self, producto: UUID, comercio: str, metodo: str) -> DatosFicha | None:
        """Lo que se manda al Worker para leer la ficha de ``producto`` en ``comercio`` (T70):
        sus GTIN, marca, modelo y ``category`` (sin ella, la de su última observación), la URL
        de su publicación en ``comercio`` con la observación más reciente y el instante de su
        última observación en ``comercio`` cuyo ``extraction_method`` empieza con ``metodo``.
        ``None`` si el producto no existe."""
        ...
