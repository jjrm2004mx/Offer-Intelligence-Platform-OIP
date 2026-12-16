"""Planificador de trabajos y prioridad de la cola (CMP-63; design.md §3 y §4; RN-010 v3).

``planificar`` decide los trabajos **nuevos** a ``ahora``:

- ``DISCOVER``: por comercio y categoría de ``acquisition.discovery``, una vez por día
  calendario de ``general.timezone``.
- ``TRACK``: cada publicación seguida cuyo último dato tiene ``tracking.every_hours`` (24 h) o
  más, nunca con caché vigente. Por comercio se siguen como mucho ``tracking.max_listings``
  publicaciones (300, DEC-349 punto 12): las primeras en el orden del catálogo.
- ``AMAZON``: cada producto con identificación confirmada sin ficha en
  ``acquisition.amazon.every_hours`` (6 h), en el comercio con ``amazon_listing``.
- ``RECHECK`` y ``REQUEST`` no se planifican: los piden las partes C y D.

Nunca se planifica para un comercio inactivo, en pausa o que ya tiene ese mismo trabajo abierto
(``PENDIENTE``, ``TOMADO`` o ``REINTENTO``). En la **fase 1** (DEC-349 punto 2) no se planifica
nada fuera de ``phase1.hours`` ni para un comercio que llegó a ``phase1.daily_cap`` consultas en
el día.

``elegir`` da el siguiente trabajo que se entrega al Worker: prioridad ``REQUEST`` >
``RECHECK`` > ``TRACK`` = ``AMAZON`` > ``DISCOVER`` (RN-010 v3 §4.3.1: el cliente pasa primero,
con los mismos límites), después el más antiguo. Aplica las mismas reglas de comercio activo,
pausa, horario y tope.

Puro: los instantes llegan como parámetros (con zona); sin reloj, sin I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from oip.adquisicion.cache import Proposito, vigente
from oip.adquisicion.pausas import Consulta, Pausa, en_pausa
from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo, a_utc
from oip.configuracion import Adquisicion, Configuracion

__all__ = [
    "PRIORIDAD",
    "Catalogo",
    "ProductoConfirmado",
    "PublicacionSeguida",
    "Trabajo",
    "TrabajoNuevo",
    "consultas_del_dia",
    "dentro_de_horario",
    "elegir",
    "planificar",
    "puede_consultar",
]

#: Prioridad de cada tipo de trabajo: mayor pasa antes (RN-010 v3 §4.3.1).
PRIORIDAD: Mapping[TipoTrabajo, int] = {
    TipoTrabajo.REQUEST: 40,
    TipoTrabajo.RECHECK: 30,
    TipoTrabajo.TRACK: 20,
    TipoTrabajo.AMAZON: 20,
    TipoTrabajo.DISCOVER: 10,
}

_ABIERTOS = frozenset({EstadoTrabajo.PENDIENTE, EstadoTrabajo.TOMADO, EstadoTrabajo.REINTENTO})


@dataclass(frozen=True, slots=True)
class Trabajo:
    """Un trabajo de la cola (``crawl_job``). ``objetivo`` es la URL, la categoría o el
    producto; ``siguiente_intento_en`` es cuándo puede tomarse (``None`` = desde que se creó)."""

    id: str
    comercio: str
    tipo: TipoTrabajo
    objetivo: str
    estado: EstadoTrabajo
    creado_en: datetime
    sucursal: str | None = None
    intentos: int = 0
    siguiente_intento_en: datetime | None = None
    tomado_en: datetime | None = None  # solo TOMADO (T65)
    plazo: datetime | None = None  # solo TOMADO: después, el barrido lo re-encola (T65)

    @property
    def prioridad(self) -> int:
        return PRIORIDAD[self.tipo]


@dataclass(frozen=True, slots=True)
class TrabajoNuevo:
    """Un trabajo que ``planificar`` pide crear."""

    comercio: str
    tipo: TipoTrabajo
    objetivo: str
    sucursal: str | None = None

    @property
    def prioridad(self) -> int:
        return PRIORIDAD[self.tipo]


@dataclass(frozen=True, slots=True)
class PublicacionSeguida:
    """Una publicación que se sigue y el instante de su último dato (``extractedAt``)."""

    comercio: str
    url: str
    ultimo_dato: datetime | None
    sucursal: str | None = None


@dataclass(frozen=True, slots=True)
class ProductoConfirmado:
    """Un producto con identificación confirmada y el instante de su última ficha de Amazon."""

    producto: str
    ultima_ficha: datetime | None


@dataclass(frozen=True, slots=True)
class Catalogo:
    """Lo que se sigue: publicaciones (en orden de seguimiento) y productos confirmados."""

    publicaciones: Sequence[PublicacionSeguida] = field(default_factory=tuple)
    productos: Sequence[ProductoConfirmado] = field(default_factory=tuple)


def _adquisicion(cfg: Configuracion) -> Adquisicion:
    if cfg.acquisition is None:
        raise ValueError("el planificador necesita la sección acquisition (schemaVersion 3)")
    return cfg.acquisition


def _zona(cfg: Configuracion) -> ZoneInfo:
    return ZoneInfo(cfg.general.timezone)


def _dia_local(instante: datetime, cfg: Configuracion) -> date:
    return a_utc(instante, "instante").astimezone(_zona(cfg)).date()


def dentro_de_horario(ahora: datetime, cfg: Configuracion) -> bool:
    """``True`` si a ``ahora`` se puede consultar: en la fase 2, siempre; en la fase 1, dentro
    de ``phase1.hours`` en ``general.timezone`` (inicio incluido, fin excluido)."""
    adquisicion = _adquisicion(cfg)
    if adquisicion.phase != 1:
        return True
    inicio, fin = (time.fromisoformat(h) for h in adquisicion.phase1.hours.split("-"))
    local = a_utc(ahora, "ahora").astimezone(_zona(cfg)).time()
    return inicio <= local < fin


def consultas_del_dia(consultas: Iterable[Consulta], ahora: datetime, cfg: Configuracion) -> int:
    """Cuántas de ``consultas`` (de un comercio) son del día calendario de ``ahora`` en
    ``general.timezone`` y no posteriores a ``ahora``."""
    ahora = a_utc(ahora, "ahora")
    hoy = _dia_local(ahora, cfg)
    return sum(
        1
        for c in consultas
        if a_utc(c.instante, "consulta.instante") <= ahora and _dia_local(c.instante, cfg) == hoy
    )


def puede_consultar(
    comercio: str,
    pausas: Mapping[str, Sequence[Pausa]],
    consultas_hoy: Mapping[str, int],
    ahora: datetime,
    cfg: Configuracion,
) -> bool:
    """``True`` si a ``ahora`` se le pueden dar trabajos a ``comercio``: activo, sin pausa y,
    en la fase 1, dentro del horario y bajo el tope diario."""
    adquisicion = _adquisicion(cfg)
    datos = cfg.retailers.get(comercio)
    if datos is None or not datos.active:
        return False
    if en_pausa(pausas.get(comercio, ()), ahora):
        return False
    if adquisicion.phase == 1:
        if not dentro_de_horario(ahora, cfg):
            return False
        if consultas_hoy.get(comercio, 0) >= adquisicion.phase1.daily_cap:
            return False
    return True


def _toca(ultimo: datetime | None, cada_horas: int, ahora: datetime, cfg: Adquisicion) -> bool:
    if ultimo is None:
        return True
    if vigente(ultimo, Proposito.AUTOMATICA, ahora, cfg):
        return False
    return ahora - a_utc(ultimo, "ultimo") >= timedelta(hours=cada_horas)


def planificar(
    catalogo: Catalogo,
    trabajos: Sequence[Trabajo],
    pausas: Mapping[str, Sequence[Pausa]],
    ahora: datetime,
    cfg: Configuracion,
    *,
    consultas_hoy: Mapping[str, int],
) -> list[TrabajoNuevo]:
    """Los trabajos nuevos a ``ahora``, de mayor a menor prioridad y sin repetidos."""
    adquisicion = _adquisicion(cfg)
    ahora = a_utc(ahora, "ahora")
    abiertos = {
        (t.comercio, t.tipo, t.objetivo, t.sucursal) for t in trabajos if t.estado in _ABIERTOS
    }
    hoy = _dia_local(ahora, cfg)
    descubiertos_hoy = {
        (t.comercio, t.objetivo)
        for t in trabajos
        if t.tipo is TipoTrabajo.DISCOVER and _dia_local(t.creado_en, cfg) == hoy
    }
    nuevos: list[TrabajoNuevo] = []
    vistos: set[tuple[str, TipoTrabajo, str, str | None]] = set()

    def agregar(nuevo: TrabajoNuevo) -> None:
        clave = (nuevo.comercio, nuevo.tipo, nuevo.objetivo, nuevo.sucursal)
        if clave in abiertos or clave in vistos:
            return
        vistos.add(clave)
        nuevos.append(nuevo)

    def disponible(comercio: str) -> bool:
        return puede_consultar(comercio, pausas, consultas_hoy, ahora, cfg)

    for comercio, descubrimiento in adquisicion.discovery.items():
        if not disponible(comercio):
            continue
        for categoria in descubrimiento.categories:
            if (comercio, categoria.value) not in descubiertos_hoy:
                agregar(TrabajoNuevo(comercio, TipoTrabajo.DISCOVER, categoria.value))

    seguidas: dict[str, int] = {}
    for publicacion in catalogo.publicaciones:
        comercio = publicacion.comercio
        datos = cfg.retailers.get(comercio)
        if datos is None or datos.amazon_listing:
            continue
        seguidas[comercio] = seguidas.get(comercio, 0) + 1
        if seguidas[comercio] > adquisicion.tracking.max_listings or not disponible(comercio):
            continue
        if _toca(publicacion.ultimo_dato, adquisicion.tracking.every_hours, ahora, adquisicion):
            agregar(
                TrabajoNuevo(comercio, TipoTrabajo.TRACK, publicacion.url, publicacion.sucursal)
            )

    fichas = [c for c, datos in cfg.retailers.items() if datos.amazon_listing]
    for comercio in fichas:
        if not disponible(comercio):
            continue
        for producto in catalogo.productos:
            if _toca(producto.ultima_ficha, adquisicion.amazon.every_hours, ahora, adquisicion):
                agregar(TrabajoNuevo(comercio, TipoTrabajo.AMAZON, producto.producto))

    nuevos.sort(key=lambda t: -t.prioridad)  # estable: conserva el orden dentro de la prioridad
    return nuevos


def _desde(trabajo: Trabajo) -> datetime:
    return a_utc(trabajo.siguiente_intento_en or trabajo.creado_en, "siguiente_intento_en")


def elegir(
    trabajos: Sequence[Trabajo],
    pausas: Mapping[str, Sequence[Pausa]],
    consultas_hoy: Mapping[str, int],
    ahora: datetime,
    cfg: Configuracion,
    *,
    comercio: str | None = None,
) -> Trabajo | None:
    """El trabajo que se entrega al Worker a ``ahora`` (de ``comercio`` si se da), o ``None``.

    Candidatos: ``PENDIENTE`` o ``REINTENTO`` cuyo ``siguiente_intento_en`` ya llegó, de un
    comercio al que se puede consultar. Orden: prioridad, después el que espera desde antes y
    después el ``id``."""
    ahora = a_utc(ahora, "ahora")
    candidatos = [
        t
        for t in trabajos
        if t.estado in (EstadoTrabajo.PENDIENTE, EstadoTrabajo.REINTENTO)
        and (comercio is None or t.comercio == comercio)
        and _desde(t) <= ahora
        and puede_consultar(t.comercio, pausas, consultas_hoy, ahora, cfg)
    ]
    if not candidatos:
        return None
    return min(candidatos, key=lambda t: (-t.prioridad, _desde(t), t.id))
