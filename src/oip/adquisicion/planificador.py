"""Planificador de trabajos y prioridad de la cola (CMP-63; design.md §3 y §4; RN-010 v3).

``planificar`` decide los trabajos **nuevos** a ``ahora``:

- ``DISCOVER``: por comercio y categoría de ``acquisition.discovery``, una vez por día
  calendario de ``general.timezone``.
- ``TRACK``: cada publicación seguida cuyo último dato tiene ``tracking.every_hours`` (24 h) o
  más, nunca con caché vigente. Por comercio se siguen como mucho ``tracking.max_listings``
  publicaciones (300, DEC-349 punto 12): las primeras en el orden del catálogo.
- ``AMAZON``: cada producto con identificación confirmada sin ficha en
  ``acquisition.amazon.every_hours`` (6 h), en el comercio con ``amazon_listing``. Un producto
  al que ya se le creó un ``AMAZON`` en ese mismo plazo espera: sin coincidencia, o con un dato
  viejo del servicio externo, no hay ficha nueva y sin esto se pediría en cada vuelta (T70).
- ``RECHECK`` y ``REQUEST`` no se planifican: los piden las partes C y D.

**Esquema mixto (DEC-355, design.md §13.5; T77):**

- Un comercio con ``discovery.<c>.source: external`` no tiene ``DISCOVER``: sus páginas llegan
  por ``POST /v1/descubrimientos`` desde la fuente externa. Con ``backup_from_hour`` (DEC-379;
  T94), desde esa hora local tiene uno por cada categoría de la que hoy no llegó ninguna página
  leída por la fuente externa. Antes de esa hora se apartan esas búsquedas, para que los
  ``TRACK`` no se las gasten; al llegar la página, quedan libres.
- Con ``source: serpapi`` (DEC-365; T81) sí lo tiene: uno al día por categoría, en la primera
  tienda de ``store_codes``. Cada uno gasta una búsqueda de ``daily_cap`` y se aparta antes que
  los ``TRACK``; sin cupo, no se crea.
- Un comercio con ``tracking.sources.<c>`` (SerpApi) no se sigue por URL como los demás: sus
  ``TRACK`` salen en este orden, uno por tienda de ``store_codes`` y hasta ``daily_cap`` menos
  ``client_reserve`` (lo apartado para los ``REQUEST``; T76) en el
  día calendario (contando los ya creados hoy): (1) los descubiertos que pasan el filtro
  previo y aún no tienen observación (primero los que más dólares ahorran por pieza; a igual
  ahorro, el mayor porcentaje; DEC-383), (2) las
  publicaciones con oportunidad abierta cuyo último dato tiene ``every_hours`` o más, y (3) las
  demás seguidas, de la de dato más viejo a la más nueva. Cada ``TRACK`` lleva la
  ``category`` de OIP del producto: sin ella no se crea (el Worker no podría armar la
  observación).
- Los comercios comparten la cuenta del servicio externo y el Worker puede quedarse sin
  consultas antes de acabar la cola: los descubiertos de **todos** los comercios salen juntos,
  de mayor a menor ahorro, y el servicio conserva ese orden en la cola (DEC-383).
- Con ``access_mode: api`` el comercio no tiene horario ni tope diario de la fase 1: SerpApi no
  sale de la IP de casa hacia el comercio (RN-010 v4 §4.6). Activo y pausa siguen valiendo.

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

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from oip.adquisicion.cache import Proposito, vigente
from oip.adquisicion.pausas import Consulta, Pausa, en_pausa
from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo, a_utc
from oip.configuracion import Adquisicion, Configuracion, ModoAcceso
from oip.entradas.contrato import gtin_valido
from oip.viajes.costos import zona

__all__ = [
    "PRIORIDAD",
    "Catalogo",
    "DatosFicha",
    "DescubiertoPendiente",
    "ProductoConfirmado",
    "PublicacionSeguida",
    "Trabajo",
    "TrabajoNuevo",
    "consultas_del_dia",
    "costo_externo",
    "dentro_de_horario",
    "dias_de_historial",
    "elegir",
    "planificar",
    "puede_consultar",
    "sin_cupo_externo",
    "via_api",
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
    producto; ``siguiente_intento_en`` es cuándo puede tomarse (``None`` = desde que se creó); en
    uno nuevo, los microsegundos previos a su creación que guardan su lugar en la cola (DEC-383)."""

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
    categoria: str | None = None  # category de OIP del TRACK por SerpApi (T77)
    busqueda: int | None = None  # solo REQUEST: la búsqueda de cliente (TAB-30; T73)
    consulta: str | None = None  # solo REQUEST: el GTIN o el modelo que se busca (T73)
    extra: bool = False  # solo REQUEST: no cuenta en el tope del día, solo en el del mes (DEC-389)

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
    categoria: str | None = None
    #: Solo el ``TRACK`` de un descubierto: su ahorro anunciado, para ordenar entre comercios.
    ahorro: Decimal | None = field(default=None, compare=False)

    @property
    def prioridad(self) -> int:
        return PRIORIDAD[self.tipo]


@dataclass(frozen=True, slots=True)
class PublicacionSeguida:
    """Una publicación que se sigue y el instante de su último dato (``extractedAt``), con la
    ``category`` de OIP de su producto y si tiene una oportunidad abierta (T77)."""

    comercio: str
    url: str
    ultimo_dato: datetime | None
    sucursal: str | None = None
    categoria: str | None = None
    oportunidad_abierta: bool = False


@dataclass(frozen=True, slots=True)
class DescubiertoPendiente:
    """Un producto descubierto (TAB-29) con descuento que aún no tiene observación ni un ``TRACK``
    terminado (T77): su URL canónica, la ``category`` de OIP (``None`` si la página no la dice) y
    el descuento anunciado de la última vez que se vio, en puntos y sin redondear, y en dólares
    por pieza (``ahorro``; DEC-383)."""

    comercio: str
    url: str
    categoria: str | None
    descuento: Decimal
    ahorro: Decimal = Decimal(0)
    precio: Decimal = Decimal(0)  # el actual por pieza, para el rango del comercio (DEC-384)
    visto: datetime | None = None  # la última vez, y su página, para el histórico (DEC-385)
    pagina: str = ""


@dataclass(frozen=True, slots=True)
class ProductoConfirmado:
    """Un producto con identificación confirmada y el instante de su última ficha de Amazon."""

    producto: str
    ultima_ficha: datetime | None


@dataclass(frozen=True, slots=True)
class DatosFicha:
    """Lo que el Worker necesita para encontrar la ficha de Amazon de un producto (CTR-24 v1.2;
    T70): sus códigos de barras, marca, modelo y ``category``, la URL de la ficha ya conocida y
    el instante de su última observación leída por ese servicio externo."""

    producto: str
    gtins: tuple[str, ...] = ()
    marca: str | None = None
    modelo: str | None = None
    categoria: str | None = None
    url: str | None = None
    ultima_externa: datetime | None = None


@dataclass(frozen=True, slots=True)
class Catalogo:
    """Lo que se sigue: publicaciones (en orden de seguimiento) y productos confirmados."""

    publicaciones: Sequence[PublicacionSeguida] = field(default_factory=tuple)
    productos: Sequence[ProductoConfirmado] = field(default_factory=tuple)
    descubiertos: Sequence[DescubiertoPendiente] = field(default_factory=tuple)
    #: ``(comercio, category)`` → la última página leída por la fuente externa (DEC-379).
    paginas_externas: Mapping[tuple[str, str], datetime] = field(default_factory=dict)
    #: ``(comercio, página)`` → desde cuándo se volvió a leer completa (DEC-385).
    vueltas: Mapping[tuple[str, str], datetime] = field(default_factory=dict)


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


def via_api(comercio: str, cfg: Configuracion) -> bool:
    """``True`` si ``comercio`` se lee por un servicio externo (``tracking.sources`` o, la ficha
    de Amazon, ``amazon.source``) con ``access_mode: api``: sus consultas no salen de la IP de
    casa hacia el comercio (DEC-355, DEC-359)."""
    adquisicion = _adquisicion(cfg)
    datos = cfg.retailers.get(comercio)
    if datos is None or datos.access_mode is not ModoAcceso.API:
        return False
    if datos.amazon_listing:
        return adquisicion.amazon.source is not None
    return comercio in (adquisicion.tracking.sources or {})


def dias_de_historial(
    ultima_externa: datetime | None, ahora: datetime, cfg: Configuracion
) -> int | None:
    """Cuántos días de historial se piden con la ficha de un producto (DEC-359; T70): los de
    ``amazon.source.history_days`` si nunca se leyó por ese servicio; si la última lectura es de
    antier o antes, los días que faltan (el Worker estuvo apagado); si no, ``None``."""
    fuente = _adquisicion(cfg).amazon.source
    if fuente is None or fuente.history_days is None:
        return None
    if ultima_externa is None:
        return fuente.history_days
    faltan = (_dia_local(ahora, cfg) - _dia_local(ultima_externa, cfg)).days
    return min(faltan, fuente.history_days) if faltan >= 2 else None


def tiendas_externas(comercio: str, cfg: Configuracion) -> tuple[str, ...]:
    """Las tiendas de un ``REQUEST`` que resuelve un servicio externo (T75): las
    ``store_codes`` de ``tracking.sources``, hasta ``client_search.max_stores_per_retailer``,
    sin las que PAR-03 pone fuera de ``client_search.zones`` (RN-011 v2 §4.6). Cada tienda
    cuesta una búsqueda, por eso no son todas las de PAR-03."""
    busqueda = cfg.client_search
    externo = (_adquisicion(cfg).tracking.sources or {}).get(comercio)
    if busqueda is None or externo is None or not via_api(comercio, cfg):
        return ()

    def fuera(codigo: str) -> bool:
        datos = cfg.stores.get(codigo)
        return (
            datos is not None
            and datos.garita_km is not None
            and cfg.trips is not None
            and zona(datos.garita_km, cfg.trips) not in busqueda.zones
        )

    codigos = externo.store_codes
    return tuple(c for c in codigos if not fuera(c))[: busqueda.max_stores_per_retailer]


def busquedas_externas(consulta: str, tiendas: Sequence[str]) -> int:
    """Cuántas búsquedas del servicio externo gasta un ``REQUEST`` en el Worker (T75; CTR-24
    v1.1): una por tienda (una sin tiendas) y otra si ``consulta`` es un GTIN, porque el
    buscador no trae el UPC y hay que pedir la ficha."""
    return max(1, len(tiendas)) + (1 if gtin_valido(consulta) else 0)


def costo_externo(
    tipo: TipoTrabajo, consulta: str | None, objetivo: str, comercio: str, cfg: Configuracion
) -> int:
    """Cuántas búsquedas de ``daily_cap`` gasta un trabajo de un comercio que se lee por un
    servicio externo. Un ``RECHECK`` va por encima del tope (design.md §13.5)."""
    if tipo is TipoTrabajo.REQUEST:
        return busquedas_externas(consulta or objetivo, tiendas_externas(comercio, cfg))
    return 1 if tipo in (TipoTrabajo.TRACK, TipoTrabajo.DISCOVER) else 0


def sin_cupo_externo(agotados: Collection[str], cfg: Configuracion) -> frozenset[str]:
    """Los comercios que hoy ya no se pueden consultar si el Worker se quedó sin consultas al
    pedir las de ``agotados``: todos los que usan el mismo servicio externo, porque comparten la
    cuenta (DEC-365, DEC-369)."""
    externos = _adquisicion(cfg).tracking.sources or {}
    servicios = {externos[c].via for c in agotados if c in externos}
    return frozenset(c for c, externo in externos.items() if externo.via in servicios)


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
    if adquisicion.phase == 1 and not via_api(comercio, cfg):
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


def _candidatos_externos(
    comercio: str,
    tiendas: Sequence[str],
    descubiertos: Iterable[DescubiertoPendiente],
    publicaciones: Sequence[PublicacionSeguida],
    pedidos_hoy: set[str],
    ahora: datetime,
    adquisicion: Adquisicion,
) -> list[TrabajoNuevo]:
    """Los ``TRACK`` de un comercio seguido por un servicio externo, en el orden de
    design.md §13.5 y sin tope (lo aplica ``planificar``). Un descubierto sin ``category`` lleva
    ``discovery.<c>.default_category`` (DEC-382); sin ella no hay ``TRACK``."""
    candidatos: list[TrabajoNuevo] = []
    propio = adquisicion.discovery.get(comercio)
    omision = None if propio is None else propio.default_category
    propios = sorted(
        (d for d in descubiertos if d.comercio == comercio and d.url not in pedidos_hoy),
        key=lambda d: (-d.ahorro, -d.descuento, d.url),
    )
    for d in propios:
        categoria = d.categoria or (None if omision is None else omision.value)
        if categoria is not None:
            candidatos += [
                TrabajoNuevo(comercio, TipoTrabajo.TRACK, d.url, t, categoria, d.ahorro)
                for t in tiendas
            ]
    tocan = [
        p
        for p in publicaciones
        if p.categoria is not None
        and p.sucursal in tiendas
        and _toca(p.ultimo_dato, adquisicion.tracking.every_hours, ahora, adquisicion)
    ]
    abiertas = [p for p in tocan if p.oportunidad_abierta]
    demas = sorted(
        (p for p in tocan if not p.oportunidad_abierta),
        key=lambda p: (p.ultimo_dato is not None, p.ultimo_dato or ahora),
    )
    candidatos += [
        TrabajoNuevo(comercio, TipoTrabajo.TRACK, p.url, p.sucursal, p.categoria)
        for p in (*abiertas, *demas)
    ]
    return candidatos


def planificar(
    catalogo: Catalogo,
    trabajos: Sequence[Trabajo],
    pausas: Mapping[str, Sequence[Pausa]],
    ahora: datetime,
    cfg: Configuracion,
    *,
    consultas_hoy: Mapping[str, int],
) -> list[TrabajoNuevo]:
    """Los trabajos nuevos a ``ahora``, de mayor a menor prioridad y sin repetidos.
    ``trabajos`` son los abiertos y los creados desde el inicio del día o en el plazo de la
    ficha de Amazon (``amazon.every_hours``), lo que sea antes."""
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
        # Los de ``serpapi`` gastan ``daily_cap``: salen abajo, junto con sus TRACK.
        if descubrimiento.source is not None or not disponible(comercio):
            continue
        for categoria in descubrimiento.categories:
            if (comercio, categoria.value) not in descubiertos_hoy:
                agregar(TrabajoNuevo(comercio, TipoTrabajo.DISCOVER, categoria.value))

    externos = adquisicion.tracking.sources or {}
    seguidas: dict[str, int] = {}
    por_externo: dict[str, list[PublicacionSeguida]] = {c: [] for c in externos}
    for publicacion in catalogo.publicaciones:
        comercio = publicacion.comercio
        datos = cfg.retailers.get(comercio)
        if datos is None or datos.amazon_listing:
            continue
        seguidas[comercio] = seguidas.get(comercio, 0) + 1
        if seguidas[comercio] > adquisicion.tracking.max_listings or not disponible(comercio):
            continue
        if comercio in externos:
            por_externo[comercio].append(publicacion)
            continue
        if _toca(publicacion.ultimo_dato, adquisicion.tracking.every_hours, ahora, adquisicion):
            agregar(
                TrabajoNuevo(comercio, TipoTrabajo.TRACK, publicacion.url, publicacion.sucursal)
            )

    for comercio, externo in externos.items():
        if not disponible(comercio):
            continue
        creados_hoy = [
            t for t in trabajos if t.comercio == comercio and _dia_local(t.creado_en, cfg) == hoy
        ]
        # El tope del servicio externo es uno para el seguimiento y las búsquedas de cliente
        # (parte D, T73): los REQUEST de hoy también lo gastan, con las búsquedas de cada uno.
        gastado = {TipoTrabajo.REQUEST: 0}
        for t in creados_hoy:
            if t.extra:  # las extra salen del mes, no del tope del día (DEC-389)
                continue
            costo = costo_externo(t.tipo, t.consulta, t.objetivo, comercio, cfg)
            gastado[t.tipo] = gastado.get(t.tipo, 0) + costo
        pedidos_cliente = gastado.pop(TipoTrabajo.REQUEST)
        # ``client_reserve`` (T76) es solo de los REQUEST: lo que ya gastaron sale primero de ahí.
        reservado = max(pedidos_cliente, externo.client_reserve or 0)
        cupo = externo.daily_cap - sum(gastado.values()) - reservado
        propio = adquisicion.discovery.get(comercio)
        if propio is not None and (
            propio.source == "serpapi" or propio.backup_from_hour is not None
        ):
            for categoria in propio.categories:
                if cupo <= 0 or (comercio, categoria.value) in descubiertos_hoy:
                    continue
                if propio.backup_from_hour is not None:
                    leida = catalogo.paginas_externas.get((comercio, categoria.value))
                    if leida is not None and _dia_local(leida, cfg) == hoy:
                        continue
                    if ahora.astimezone(_zona(cfg)).hour < propio.backup_from_hour:
                        cupo -= 1  # apartada para el respaldo
                        continue
                agregar(
                    TrabajoNuevo(
                        comercio, TipoTrabajo.DISCOVER, categoria.value, externo.store_codes[0]
                    )
                )
                cupo -= 1
        for candidato in _candidatos_externos(
            comercio,
            externo.store_codes,
            catalogo.descubiertos,
            por_externo[comercio],
            {t.objetivo for t in creados_hoy if t.tipo is TipoTrabajo.TRACK},
            ahora,
            adquisicion,
        ):
            if cupo <= 0:
                break
            antes = len(nuevos)
            agregar(candidato)
            cupo -= len(nuevos) - antes

    fichas = [c for c, datos in cfg.retailers.items() if datos.amazon_listing]
    plazo_ficha = timedelta(hours=adquisicion.amazon.every_hours)
    pedidas = {
        (t.comercio, t.objetivo)
        for t in trabajos
        if t.tipo is TipoTrabajo.AMAZON and ahora - a_utc(t.creado_en, "creado_en") < plazo_ficha
    }
    for comercio in fichas:
        if not disponible(comercio):
            continue
        for producto in catalogo.productos:
            if (comercio, producto.producto) in pedidas:
                continue
            if _toca(producto.ultima_ficha, adquisicion.amazon.every_hours, ahora, adquisicion):
                agregar(TrabajoNuevo(comercio, TipoTrabajo.AMAZON, producto.producto))

    # Estable: conserva el orden dentro de la prioridad, salvo los descubiertos, que van primero
    # y de mayor a menor ahorro entre todos los comercios (DEC-383).
    nuevos.sort(key=lambda t: (-t.prioridad, t.ahorro is None, -(t.ahorro or Decimal(0))))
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
