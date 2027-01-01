"""Servicio de la búsqueda por artículo (CMP-75; d-busqueda-articulo design.md §1 y §4).

Convierte cada ``client_request`` cargado en una búsqueda que pide sus datos a la parte A, la
cierra y la deja lista para avisar. **No consulta comercios** (DEC-173, DEC-194): solo crea
trabajos ``REQUEST`` para el Worker y lee lo que el Worker entregó por ``oip-ingesta``.

``planear`` es **pura** (sin reloj ni I/O): con la solicitud, el estado de la parte A (pausas,
consultas y trabajos de hoy) y las observaciones recientes, decide el estado de cada comercio de
PAR-02 y qué ``REQUEST`` crear. ``ServicioBusqueda.tick(ahora)``, una vuelta (cada minuto en el
``tick`` de ``oip-ingesta``, **antes** del planificador de A para que el cliente pase primero):

1. **Disparo:** cada ``client_request`` sin búsqueda, cargado con la configuración "4" o
   posterior, crea una búsqueda ``BUSCANDO`` con ``started_at`` = fin de su carga.
2. **Planear** cada búsqueda nueva y guardar su plan con sus ``REQUEST`` en una transacción.
3. **Cerrar:** cuando todos sus trabajos terminaron (``HECHO`` o ``FALLIDO``), arma la lista
   (CMP-74) y pasa a ``LISTA``; si a los ``response_minutes`` (60) sigue sin terminar, arma lo
   que haya y pasa a ``PARCIAL`` (D8 b). Una ``PARCIAL`` se vuelve a armar y pasa a ``LISTA``
   cuando termina lo que faltaba. Los avisos 🔎 y 🛑 los manda ``oip-avisos``.

Reglas de este servicio (precisiones de T73 para G4):

- **Comercios** (design.md §1 punto 2), en este orden: sin adquisición (``active: false``, sin
  ``acquisition``, o una ficha de Amazon: no hay fuente para la búsqueda de cliente hasta T70/T75)
  → "no consultado (sin adquisición)"; en pausa por bloqueo → "no consultado (en pausa)"; sin
  cupo en el tope del día → "no consultado (tope diario)"; si no, se consulta. Fuera del horario
  de la fase 1 no es un estado: los trabajos esperan y la hora sigue contando (D8 b).
- **Tope:** con un servicio externo (``tracking.sources``, SerpApi de Home Depot) el tope es su
  ``daily_cap`` (con ``client_reserve`` apartado para los ``REQUEST``; T76) y lo gastan juntos
  los ``TRACK`` y los ``REQUEST`` de hoy (cada ``REQUEST``,
  una búsqueda por tienda y una más si es un GTIN; T75); si no alcanza para
  todos los modelos de la búsqueda, el comercio sale "tope diario" (no se pide la mitad).
  También sale "tope diario" si hoy el Worker ya dijo que no le quedan: él cuenta además lo que
  no pidió OIP (DEC-369). Sin servicio externo, en la fase 1, el de ``phase1.daily_cap``
  con las consultas de hoy.
- **Consultas extra** (DEC-389): si Jesús las pidió (``Busqueda.extra``), un comercio de un
  servicio externo sin cupo hoy se consulta de todos modos. Sus trabajos van marcados: no cuentan
  en el tope del día y el Worker solo les exige que quepan en el del mes.
- **Caché de 1 h** (``client_search.max_age_minutes``): un modelo no se pide a un comercio si ya
  hay una observación suya de ese comercio con ``extractedAt`` de **menos** de 60 min **en
  línea** y en **cada** tienda elegida (Zonas 1 y 2, hasta 5 por cercanía a la garita). Si
  falta alguna, se pide un ``REQUEST`` (uno por comercio y modelo; ``store_code`` vacío: las
  tiendas salen de la configuración al tomar el trabajo, ``stores`` de CTR-24 v1.1). Con un
  servicio externo, las tiendas son las de su ``store_codes`` (T75).
- **Datos de la lista:** las observaciones de los modelos de la solicitud (por GTIN o modelo
  normalizado) con ``extractedAt`` desde ``started_at − 60 min``, más todo lo que entregaron los
  trabajos de la búsqueda (las candidatas del buscador, aunque solo coincidan por nombre). Si
  ninguna es lo que se escribió, Jesús elige cuál es en el tablero (DEC-366).
- **Estado de un comercio consultado** al armar: con un trabajo abierto, "sin respuesta todavía"
  (solo en una ``PARCIAL``); con todos ``FALLIDO``, "sin resultado (error de consulta)", o "no
  consultado (tope diario)" si el Worker los devolvió porque ya no le quedaban consultas; si no,
  "sin resultado" cuando no dejó opciones.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from oip.adquisicion.pausas import Pausa, en_pausa
from oip.adquisicion.planificador import (
    Trabajo,
    busquedas_externas,
    costo_externo,
    sin_cupo_externo,
    tiendas_externas,
    via_api,
)
from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo, a_utc
from oip.busqueda.modelos import DatoBusqueda, EstadoComercio, Item, item_de
from oip.busqueda.opciones import armar_opciones, coincidencia
from oip.configuracion import Configuracion, ConfiguracionVersionada
from oip.entradas.capturas import SolicitudCliente
from oip.entradas.contrato import Observacion
from oip.evaluacion.contexto import ObservacionRegistrada
from oip.persistencia.busqueda.protocolo import (
    Busqueda,
    OpcionGuardada,
    RepositorioBusqueda,
    SolicitudGuardada,
)
from oip.persistencia.busqueda.tablas import EstadoBusqueda
from oip.persistencia.ensamblador import oferta_completa
from oip.viajes.costos import zona

__all__ = [
    "Plan",
    "ResultadoTickBusqueda",
    "ServicioBusqueda",
    "estado_al_armar",
    "planear",
    "tiendas_de",
    "tiendas_del_pedido",
]

_ABIERTOS = frozenset({EstadoTrabajo.PENDIENTE, EstadoTrabajo.TOMADO, EstadoTrabajo.REINTENTO})


def _busqueda(cfg: Configuracion):  # noqa: ANN202 - BusquedaCliente
    if cfg.client_search is None:
        raise ValueError('la búsqueda por artículo necesita la configuración "4" (client_search)')
    if cfg.acquisition is None:
        raise ValueError("la búsqueda por artículo necesita la sección acquisition")
    return cfg.client_search


def tiendas_de(comercio: str, cfg: Configuracion) -> tuple[str, ...]:
    """Las tiendas de PAR-03 de ``comercio`` en las zonas de ``client_search.zones`` (Zonas 1
    y 2), de la más cercana a la garita a la más lejana (empate: código) y como máximo
    ``max_stores_per_retailer`` (RN-011 v2 §4.6). Sin distancia o sin ``trips``, ninguna."""
    busqueda = _busqueda(cfg)
    if cfg.trips is None:
        return ()
    zonas = set(busqueda.zones)
    candidatas = [
        (s.garita_km, codigo)
        for codigo, s in cfg.stores.items()
        if s.retailer == comercio
        and s.garita_km is not None
        and zona(s.garita_km, cfg.trips) in zonas
    ]
    candidatas.sort()
    return tuple(c for _, c in candidatas[: busqueda.max_stores_per_retailer])


def tiendas_del_pedido(comercio: str, cfg: Configuracion) -> tuple[str, ...]:
    """Las tiendas de un ``REQUEST`` (``stores`` de CTR-24 v1.1): con un servicio externo, las
    suyas (``tiendas_externas``); si no, ``tiendas_de``."""
    return tiendas_externas(comercio, cfg) if via_api(comercio, cfg) else tiendas_de(comercio, cfg)


@dataclass(frozen=True, slots=True)
class Plan:
    """Lo que decide ``planear``: el estado de cada comercio de PAR-02 (``PENDIENTE`` = se
    consulta) y los ``REQUEST`` a crear como ``(comercio, modelo o código)``."""

    comercios: Mapping[str, EstadoComercio]
    pedidos: tuple[tuple[str, Item], ...]
    extras: frozenset[str] = frozenset()  # comercios sin cupo hoy que gastan del mes (DEC-389)


def _fresca(observacion: Observacion, desde: dt.datetime) -> bool:
    return a_utc(observacion.extracted_at, "extractedAt") > desde


def _cubierto(
    comercio: str,
    item: Item,
    tiendas: Sequence[str],
    recientes: Iterable[Observacion],
    desde: dt.datetime,
) -> bool:
    """``True`` si ya hay datos de menos de ``max_age_minutes`` del artículo en el comercio,
    en línea y en cada tienda elegida."""
    vistas: set[str | None] = set()
    for o in recientes:
        if o.retailer_code.strip() != comercio or not _fresca(o, desde):
            continue
        if coincidencia(o, (item,)) == (item,):
            vistas.add(o.store_code)
    return None in vistas and all(t in vistas for t in tiendas)


def planear(
    solicitud: SolicitudCliente,
    pausas: Mapping[str, Sequence[Pausa]],
    consultas_hoy: Mapping[str, int],
    pedidos_hoy: Mapping[str, int],
    recientes: Sequence[Observacion],
    ahora: dt.datetime,
    cfg: Configuracion,
    *,
    agotados: Collection[str] = (),
    extra: bool = False,
) -> Plan:
    """El plan de una búsqueda a ``ahora`` (ver el docstring del módulo). ``consultas_hoy`` son
    las consultas del día por comercio (bitácora de A) y ``pedidos_hoy`` lo que gastan los
    ``TRACK``, ``DISCOVER`` y ``REQUEST`` creados hoy por comercio (el tope de un servicio externo).
    ``recientes``: las observaciones de los artículos de la solicitud, de cualquier antigüedad.
    ``agotados``: los comercios a los que el Worker ya no les puede preguntar hoy (DEC-369).
    ``extra``: los que no tienen cupo hoy se consultan con lo que queda del mes (DEC-389)."""
    busqueda = _busqueda(cfg)
    adquisicion = cfg.acquisition
    if adquisicion is None:  # pragma: no cover - _busqueda ya lo exige
        raise ValueError("la búsqueda por artículo necesita la sección acquisition")
    tope_fase1 = adquisicion.phase1.daily_cap
    ahora = a_utc(ahora, "ahora")
    desde = ahora - dt.timedelta(minutes=busqueda.max_age_minutes)
    items = tuple(item_de(t) for t in solicitud.items)
    externos = adquisicion.tracking.sources or {}
    comercios: dict[str, EstadoComercio] = {}
    pedidos: list[tuple[str, Item]] = []
    extras: set[str] = set()
    for comercio in sorted(cfg.retailers):
        datos = cfg.retailers[comercio]
        if not datos.active or datos.amazon_listing:
            comercios[comercio] = EstadoComercio.SIN_ADQUISICION
            continue
        if en_pausa(pausas.get(comercio, ()), ahora):
            comercios[comercio] = EstadoComercio.EN_PAUSA
            continue
        tiendas = tiendas_del_pedido(comercio, cfg)
        faltan = [i for i in items if not _cubierto(comercio, i, tiendas, recientes, desde)]
        if comercio in externos and via_api(comercio, cfg):
            costo = sum(busquedas_externas(i.texto, tiendas) for i in faltan)
            sin_cupo = pedidos_hoy.get(comercio, 0) + costo > externos[comercio].daily_cap
            sin_cupo = bool(faltan) and (sin_cupo or comercio in agotados)
            if sin_cupo and extra:
                extras.add(comercio)
                sin_cupo = False
        elif adquisicion.phase == 1:
            sin_cupo = bool(faltan) and consultas_hoy.get(comercio, 0) >= tope_fase1
        else:
            sin_cupo = False
        if sin_cupo:
            comercios[comercio] = EstadoComercio.TOPE_DIARIO
            continue
        comercios[comercio] = EstadoComercio.PENDIENTE if faltan else EstadoComercio.CONSULTADO
        pedidos += [(comercio, i) for i in faltan]
    return Plan(comercios=comercios, pedidos=tuple(pedidos), extras=frozenset(extras))


def estado_al_armar(
    plan: Mapping[str, EstadoComercio],
    trabajos: Sequence[Trabajo],
    sin_presupuesto: Collection[str] = (),
) -> dict[str, EstadoComercio]:
    """El estado de cada comercio al armar la lista: los que no se consultaron, igual que en
    el plan; los consultados, según sus trabajos (ver el docstring del módulo).
    ``sin_presupuesto``: los trabajos que el Worker devolvió sin consultar (DEC-369)."""
    salida: dict[str, EstadoComercio] = {}
    for comercio, estado in plan.items():
        if estado not in (EstadoComercio.PENDIENTE, EstadoComercio.CONSULTADO):
            salida[comercio] = estado
            continue
        propios = [t for t in trabajos if t.comercio == comercio]
        if any(t.estado in _ABIERTOS for t in propios):
            salida[comercio] = EstadoComercio.PENDIENTE
        elif propios and all(t.estado is EstadoTrabajo.FALLIDO for t in propios):
            sin_consultar = all(t.id in sin_presupuesto for t in propios)
            salida[comercio] = (
                EstadoComercio.TOPE_DIARIO if sin_consultar else EstadoComercio.ERROR_CONSULTA
            )
        else:
            salida[comercio] = EstadoComercio.CONSULTADO
    return salida


@dataclass(frozen=True, slots=True)
class ResultadoTickBusqueda:
    """Lo que hizo una vuelta."""

    creadas: tuple[int, ...] = ()
    planeadas: tuple[int, ...] = ()
    parciales: tuple[int, ...] = ()
    listas: tuple[int, ...] = ()
    pedidos: int = 0


def _contenido(configuracion: ConfiguracionVersionada | Configuracion) -> Configuracion:
    contenido = (
        configuracion.contenido
        if isinstance(configuracion, ConfiguracionVersionada)
        else configuracion
    )
    if not isinstance(contenido, Configuracion):
        raise TypeError("configuracion: se esperaba una Configuracion")
    _busqueda(contenido)
    return contenido


class ServicioBusqueda:
    """El servicio de búsqueda (CMP-75). ``repositorio`` es el de la parte D; ``adquisicion``,
    el de la parte A (pausas, bitácora, cola y recibos) y ``repositorio_b`` el de la parte B
    (observaciones). Ver el docstring del módulo."""

    def __init__(
        self,
        repositorio: RepositorioBusqueda,
        adquisicion: object,
        repositorio_b: object,
        configuracion: ConfiguracionVersionada | Configuracion,
        *,
        nuevo_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._repo = repositorio
        self._a = adquisicion
        self._b = repositorio_b
        self._cfg = _contenido(configuracion)
        self._nuevo_id = nuevo_id

    def __repr__(self) -> str:
        return "ServicioBusqueda()"

    def usar_configuracion(self, configuracion: ConfiguracionVersionada | Configuracion) -> None:
        """Los valores que valen desde la siguiente vuelta (DEC-361). Si no traen
        ``client_search`` y ``acquisition``, levanta y sigue con los que tenía."""
        self._cfg = _contenido(configuracion)

    # --- Ayudas -------------------------------------------------------------------------

    def _inicio_del_dia(self, ahora: dt.datetime) -> dt.datetime:
        from zoneinfo import ZoneInfo

        zona_local = ZoneInfo(self._cfg.general.timezone)
        local = ahora.astimezone(zona_local)
        return dt.datetime.combine(local.date(), dt.time(), tzinfo=zona_local).astimezone(dt.UTC)

    def _pausas(self) -> dict[str, tuple[Pausa, ...]]:
        por_comercio: dict[str, list[Pausa]] = {}
        for p in self._a.pausas():  # type: ignore[attr-defined]
            por_comercio.setdefault(p.comercio, []).append(p)
        return {c: tuple(ps) for c, ps in por_comercio.items()}

    def _hoy(self, ahora: dt.datetime) -> tuple[dict[str, int], dict[str, int]]:
        inicio = self._inicio_del_dia(ahora)
        consultas = {
            c: len(self._a.consultas(c, inicio, ahora))  # type: ignore[attr-defined]
            for c in self._cfg.retailers
        }
        pedidos: dict[str, int] = {}
        for t in self._a.trabajos_creados_desde(inicio):  # type: ignore[attr-defined]
            if t.extra:  # salen del mes, no del tope del día (DEC-389)
                continue
            costo = costo_externo(t.tipo, t.consulta, t.objetivo, t.comercio, self._cfg)
            pedidos[t.comercio] = pedidos.get(t.comercio, 0) + costo
        return consultas, pedidos

    def _agotados(self, ahora: dt.datetime) -> frozenset[str]:
        """Los comercios a los que el Worker ya no les puede preguntar hoy (DEC-369)."""
        dichos = self._a.sin_presupuesto(self._inicio_del_dia(ahora), ahora)  # type: ignore[attr-defined]
        return sin_cupo_externo({comercio for comercio, _ in dichos}, self._cfg)

    def _de_los_articulos(
        self, solicitud: SolicitudCliente, desde: dt.datetime, ahora: dt.datetime
    ) -> list[ObservacionRegistrada]:
        """Las observaciones (no fichas) de los productos de los artículos de la solicitud con
        ``desde ≤ observed_at ≤ ahora``, de los comercios de PAR-02."""
        productos: set[UUID] = set()
        for texto in solicitud.items:
            productos.update(self._repo.productos_de(item_de(texto)))
        salida: dict[UUID | None, ObservacionRegistrada] = {}
        for producto in sorted(productos, key=str):
            for r in self._b.observaciones_del_producto(  # type: ignore[attr-defined]
                producto, instante=ahora, desde=desde
            ):
                o = r.observacion
                if o.es_ficha_amazon or o.retailer_code.strip() not in self._cfg.retailers:
                    continue
                if r.id not in salida:
                    salida[r.id] = oferta_completa(self._b, r)  # type: ignore[arg-type]
        return list(salida.values())

    def _de_los_trabajos(
        self, trabajos: Sequence[Trabajo]
    ) -> list[tuple[ObservacionRegistrada, str | None]]:
        """Lo que entregaron los trabajos de la búsqueda (sus recibos con carga, TAB-25), cada
        una con el texto que se le pidió al comercio."""
        salida: list[tuple[ObservacionRegistrada, str | None]] = []
        for t in trabajos:
            for recibo in self._a.recibos(t.id):  # type: ignore[attr-defined]
                if recibo.carga is None:
                    continue
                id_ = self._b.observacion_por_clave(recibo.clave_idempotencia)  # type: ignore[attr-defined]
                if id_ is None:
                    continue
                r = self._b.leer_observacion(id_)  # type: ignore[attr-defined]
                if r is not None and not r.observacion.es_ficha_amazon:
                    salida.append((oferta_completa(self._b, r), t.consulta))  # type: ignore[arg-type]
        return salida

    # --- El ciclo -----------------------------------------------------------------------

    def disparar(self, ahora: dt.datetime) -> tuple[int, ...]:
        """Paso 1: una búsqueda por cada solicitud nueva (con ``started_at`` = fin de su carga,
        nunca posterior a ``ahora``)."""
        ahora = a_utc(ahora, "ahora")
        creadas = []
        for s in self._repo.solicitudes_sin_busqueda():
            if s.cargada_en > ahora:
                continue
            numero = self._repo.crear(s, s.cargada_en, solo_si_no_hay=True)
            if numero is not None:
                creadas.append(numero)
        return tuple(creadas)

    def buscar(self, solicitud: UUID, ahora: dt.datetime) -> int | None:
        """``oip solicitud buscar <id>``: otra búsqueda de la misma solicitud, desde ``ahora``
        (D2, "repetir más tarde"; DEC-351 4). ``None`` si la solicitud no existe."""
        ahora = a_utc(ahora, "ahora")
        guardada: SolicitudGuardada | None = self._repo.solicitud(solicitud)
        if guardada is None:
            return None
        return self._repo.crear(guardada, ahora, solo_si_no_hay=False)

    def _planear(self, busqueda: Busqueda, ahora: dt.datetime) -> int | None:
        guardada = self._repo.solicitud(busqueda.solicitud)
        if guardada is None:
            return None
        busq = _busqueda(self._cfg)
        desde = ahora - dt.timedelta(minutes=busq.max_age_minutes)
        leidas = self._de_los_articulos(guardada.solicitud, desde, ahora)
        recientes = [r.observacion for r in leidas]
        consultas, pedidos_hoy = self._hoy(ahora)
        plan = planear(
            guardada.solicitud,
            self._pausas(),
            consultas,
            pedidos_hoy,
            recientes,
            ahora,
            self._cfg,
            agotados=self._agotados(ahora),
            extra=busqueda.extra,
        )
        trabajos = [
            Trabajo(
                id=str(self._nuevo_id()),
                comercio=comercio,
                tipo=TipoTrabajo.REQUEST,
                objetivo=item.texto,
                estado=EstadoTrabajo.PENDIENTE,
                creado_en=ahora,
                busqueda=busqueda.numero,
                consulta=item.texto,
                extra=comercio in plan.extras,
            )
            for comercio, item in plan.pedidos
        ]
        if not self._repo.guardar_plan(busqueda.numero, plan.comercios, trabajos, ahora):
            return None
        return len(trabajos)

    def _armar(self, busqueda: Busqueda, ahora: dt.datetime) -> EstadoBusqueda | None:
        """Paso 3 de una búsqueda planeada: ``LISTA``, ``PARCIAL`` o nada (sigue esperando)."""
        trabajos = self._repo.trabajos(busqueda.numero)
        abiertos = any(t.estado in _ABIERTOS for t in trabajos)
        limite = busqueda.iniciada_en + dt.timedelta(minutes=_busqueda(self._cfg).response_minutes)
        if abiertos and (busqueda.estado is EstadoBusqueda.PARCIAL or ahora < limite):
            return None
        guardada = self._repo.solicitud(busqueda.solicitud)
        if guardada is None:
            return None
        desde = busqueda.iniciada_en - dt.timedelta(minutes=_busqueda(self._cfg).max_age_minutes)
        datos: dict[UUID | None, ObservacionRegistrada] = {}
        articulos = self._de_los_articulos(guardada.solicitud, desde, ahora)
        entregadas = self._de_los_trabajos(trabajos)
        for r in (*articulos, *(r for r, _ in entregadas)):
            datos.setdefault(r.id, r)
        pedidos = {r.id: consulta for r, consulta in entregadas}
        entrada = [
            DatoBusqueda(
                observacion=r.observacion,
                referencia=None if r.id is None else str(r.id),
                producto=None if r.id_producto is None else str(r.id_producto),
                pedido=pedidos.get(r.id),
            )
            for r in sorted(datos.values(), key=lambda r: (r.observacion.extracted_at, str(r.id)))
        ]
        dichos = self._a.sin_presupuesto(busqueda.iniciada_en, ahora)  # type: ignore[attr-defined]
        comercios = estado_al_armar(busqueda.comercios or {}, trabajos, {t for _, t in dichos})
        lista = armar_opciones(guardada.solicitud, entrada, comercios, ahora, self._cfg)
        estado = EstadoBusqueda.PARCIAL if abiertos else EstadoBusqueda.LISTA
        if not self._repo.guardar_lista(busqueda.numero, lista, estado, comercios, ahora):
            return None
        return estado

    def tick(self, ahora: dt.datetime) -> ResultadoTickBusqueda:
        """Una vuelta a ``ahora`` (con zona): disparo, planear y cerrar."""
        ahora = a_utc(ahora, "ahora")
        creadas = self.disparar(ahora)
        planeadas, parciales, listas = [], [], []
        pedidos = 0
        for busqueda in self._repo.abiertas():
            if busqueda.iniciada_en > ahora:
                continue
            if busqueda.comercios is None:
                hechos = self._planear(busqueda, ahora)
                if hechos is None:
                    continue
                planeadas.append(busqueda.numero)
                pedidos += hechos
                busqueda = self._repo.leer(busqueda.numero) or busqueda
            estado = self._armar(busqueda, ahora)
            if estado is EstadoBusqueda.PARCIAL:
                parciales.append(busqueda.numero)
            elif estado is EstadoBusqueda.LISTA:
                listas.append(busqueda.numero)
        return ResultadoTickBusqueda(
            creadas=creadas,
            planeadas=tuple(planeadas),
            parciales=tuple(parciales),
            listas=tuple(listas),
            pedidos=pedidos,
        )

    def estado(self, numero: int) -> tuple[Busqueda, tuple[OpcionGuardada, ...]] | None:
        """``oip solicitud estado <número>``: la búsqueda y sus opciones."""
        busqueda = self._repo.leer(numero)
        if busqueda is None:
            return None
        return busqueda, self._repo.opciones(numero)
