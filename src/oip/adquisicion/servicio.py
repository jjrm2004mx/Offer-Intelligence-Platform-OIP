"""Servicio del planificador de la parte A (CMP-66; design.md §3; CTR-25, CTR-27).

``ServicioAdquisicion`` arma las entradas de las reglas puras de ``oip.adquisicion`` con lo que
hay en la base (``RepositorioAdquisicion``) y guarda lo que devuelven. **Sin reglas propias**
más allá de cuándo se avisa y de qué URL se acepta. El instante siempre llega como parámetro
(con zona): el servicio no lee el reloj.

``tick(ahora)``, una vuelta (cada minuto en ``oip-ingesta``, o a mano con ``oip adquisicion
tick``):

1. **Barrer:** re-encola los ``TOMADO`` cuyo plazo pasó (el Worker no entregó a tiempo).
2. **Pausas:** revisa la tasa de bloqueo de cada comercio (CMP-60); una pausa nueva se guarda
   con su aviso 🛑 (TAB-24) en una transacción.
3. **Planificar** (CMP-63): crea los trabajos nuevos. Las publicaciones cuya URL no es ``https``
   de un dominio del comercio (``retailers.<c>.domains``) no se siguen: el Core nunca le pide al
   Worker una URL ajena al comercio.
4. **Worker caído** (A6 c): si hay un trabajo que se podría entregar ya y no hay latido aceptado
   en ``worker_silence_minutes``, deja **un** aviso ``WORKER_CAIDO``; no se repite mientras no
   vuelva un latido aceptado. Nunca hay consultas de respaldo: el Core no consulta comercios.

Lo usa también ``oip-ingesta`` (T66): ``tomar``, ``registrar_resultado`` y ``latido``.

Reglas de este servicio (precisiones de T65 para G4):

- El **plazo** de un trabajo tomado es ``worker_silence_minutes`` desde la toma (el mismo
  silencio que marca al Worker como caído); vencido, el barrido lo re-encola sin sumar intento.
- La tasa de bloqueo se mide solo con las consultas **posteriores a la última reanudación**: si
  no, la misma hora que causó una pausa volvería a pausar el comercio al autorizarlo.
- ``tomar`` no entrega nada si el último latido aceptado no está dentro de
  ``worker_silence_minutes`` o si hay un latido rechazado más reciente (fail-closed, A6 b).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from oip.adquisicion.filtro import cumple_filtro_previo
from oip.adquisicion.pausas import Pausa, autorizar, en_pausa, revisar_bloqueo
from oip.adquisicion.planificador import (
    Catalogo,
    Trabajo,
    elegir,
    planificar,
    puede_consultar,
)
from oip.adquisicion.reintentos import siguiente_intento
from oip.adquisicion.tipos import EstadoTrabajo, Resultado, a_utc, hubo_consulta
from oip.configuracion import Adquisicion, Configuracion, ConfiguracionVersionada, ModoAcceso
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    RepositorioAdquisicion,
)
from oip.persistencia.historico import dias_de_vigencia, paso_a_historico

__all__ = [
    "EstadoAdquisicion",
    "EstadoComercio",
    "ResultadoTickAdquisicion",
    "ServicioAdquisicion",
    "url_del_comercio",
]


def url_del_comercio(url: str, dominios: Sequence[str]) -> bool:
    """``True`` si ``url`` es ``https`` (sin usuario ni puerto) de uno de ``dominios`` o de un
    subdominio suyo (``www.example.org`` es de ``example.org``; ``example.org.mx`` y
    ``evilexample.org`` no)."""
    try:
        partes = urlsplit(url)
        puerto = partes.port
    except ValueError:
        return False
    host = (partes.hostname or "").rstrip(".").lower()
    if partes.scheme != "https" or not host or partes.username is not None or puerto is not None:
        return False
    return any(host == d.lower() or host.endswith("." + d.lower()) for d in dominios)


@dataclass(frozen=True, slots=True)
class ResultadoTickAdquisicion:
    """Lo que hizo una vuelta."""

    barridos: int
    pausados: tuple[str, ...]
    creados: int
    worker_caido: bool


@dataclass(frozen=True, slots=True)
class EstadoComercio:
    """``oip adquisicion estado`` de un comercio."""

    comercio: str
    activo: bool
    en_pausa: bool
    pausa_hasta: dt.datetime | None  # ``None`` con pausa = hasta autorizar
    consultas_hoy: int
    abiertos: int


@dataclass(frozen=True, slots=True)
class EstadoAdquisicion:
    """``oip adquisicion estado``."""

    fase: int
    comercios: tuple[EstadoComercio, ...]
    ultimo_latido: dt.datetime | None
    avisos_pendientes: int


def _contenido(configuracion: ConfiguracionVersionada | Configuracion) -> Configuracion:
    contenido = (
        configuracion.contenido
        if isinstance(configuracion, ConfiguracionVersionada)
        else configuracion
    )
    if not isinstance(contenido, Configuracion):
        raise TypeError("configuracion: se esperaba una Configuracion")
    if contenido.acquisition is None:
        raise ValueError("la parte A necesita la sección acquisition (schemaVersion 3)")
    return contenido


class ServicioAdquisicion:
    """El servicio del planificador (CMP-66). Ver el docstring del módulo."""

    def __init__(
        self,
        repositorio: RepositorioAdquisicion,
        configuracion: ConfiguracionVersionada | Configuracion,
        *,
        nuevo_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._repo = repositorio
        self._cfg = _contenido(configuracion)
        self._nuevo_id = nuevo_id

    def __repr__(self) -> str:
        return "ServicioAdquisicion()"

    def usar_configuracion(self, configuracion: ConfiguracionVersionada | Configuracion) -> None:
        """Los valores que valen desde la siguiente vuelta o petición (DEC-361). Si no traen
        ``acquisition``, levanta y sigue con los que tenía."""
        self._cfg = _contenido(configuracion)

    # --- Ayudas -------------------------------------------------------------------------

    @property
    def _acq(self) -> Adquisicion:
        return self._cfg.acquisition  # type: ignore[return-value]  # la exige _contenido

    @property
    def _zona(self) -> ZoneInfo:
        return ZoneInfo(self._cfg.general.timezone)

    def _silencio(self) -> dt.timedelta:
        return dt.timedelta(minutes=self._acq.worker_silence_minutes)

    def _inicio_del_dia(self, ahora: dt.datetime) -> dt.datetime:
        local = ahora.astimezone(self._zona)
        return dt.datetime.combine(local.date(), dt.time(), tzinfo=self._zona).astimezone(dt.UTC)

    def _pausas(self) -> dict[str, tuple[Pausa, ...]]:
        por_comercio: dict[str, list[Pausa]] = {}
        for p in self._repo.pausas():
            por_comercio.setdefault(p.comercio, []).append(p)
        return {c: tuple(ps) for c, ps in por_comercio.items()}

    def _consultas_hoy(self, ahora: dt.datetime) -> dict[str, int]:
        inicio = self._inicio_del_dia(ahora)
        return {c: len(self._repo.consultas(c, inicio, ahora)) for c in self._cfg.retailers}

    def _ventana(
        self, pausas: Mapping[str, Sequence[Pausa]], comercio: str, ahora: dt.datetime
    ) -> dt.datetime:
        desde = ahora - dt.timedelta(minutes=self._acq.block.window_minutes)
        for p in pausas.get(comercio, ()):
            reanudacion = p.reanudacion()
            if reanudacion is not None and reanudacion <= ahora:
                desde = max(desde, a_utc(reanudacion, "reanudacion"))
        return desde

    def _revisar_pausa(
        self, comercio: str, pausas: Mapping[str, Sequence[Pausa]], ahora: dt.datetime
    ) -> bool:
        """Revisa la tasa de ``comercio`` y guarda la pausa nueva con su aviso 🛑."""
        previas = tuple(pausas.get(comercio, ()))
        consultas = self._repo.consultas(comercio, self._ventana(pausas, comercio, ahora), ahora)
        decision = revisar_bloqueo(consultas, previas, ahora, self._acq.phase, self._acq)
        if not decision.pausar:
            return False
        pausa = decision.pausa(comercio, ahora)
        aviso = AvisoAdquisicion(
            id=self._nuevo_id(),
            clase=ClaseAvisoAdquisicion.PAUSA,
            levantado_en=ahora,
            comercio=comercio,
            escalon=pausa.escalon,
            hasta=pausa.hasta,
            bloqueadas=pausa.bloqueadas,
            total=pausa.total,
        )
        self._repo.guardar_pausa(pausa, aviso)
        return True

    def _avisar_una_vez(self, clase: ClaseAvisoAdquisicion, ahora: dt.datetime) -> bool:
        """Un aviso de ``clase`` a ``ahora`` si no hay otro desde el último latido aceptado."""
        ultimo = self._repo.ultimo_latido(aceptado=True)
        for previo in self._repo.avisos(clase=clase):
            if ultimo is None or previo.levantado_en >= ultimo.visto_en:
                return False
        self._repo.avisar(AvisoAdquisicion(self._nuevo_id(), clase, ahora))
        return True

    def _worker_vivo(self, ahora: dt.datetime) -> bool:
        ultimo = self._repo.ultimo_latido(aceptado=True)
        return ultimo is not None and ahora - ultimo.visto_en < self._silencio()

    def _catalogo(self, ahora: dt.datetime) -> Catalogo:
        catalogo = self._repo.catalogo(ahora)
        aceptadas = tuple(
            p
            for p in catalogo.publicaciones
            if p.comercio in self._cfg.retailers
            and url_del_comercio(p.url, self._cfg.retailers[p.comercio].domains)
        )
        descubiertos = tuple(
            d
            for d in catalogo.descubiertos
            if d.comercio in self._cfg.retailers
            and url_del_comercio(d.url, self._cfg.retailers[d.comercio].domains)
            # Con el mínimo de ahora, no el de cuando se vio (DEC-382).
            and cumple_filtro_previo(self._cfg, d.comercio, d.descuento, d.precio)
            # Lo que ya no aparece no gasta consultas (DEC-385).
            and (
                d.visto is None
                or not paso_a_historico(
                    (d.comercio, d.pagina),
                    d.visto,
                    catalogo.vueltas,
                    ahora,
                    dias_de_vigencia(self._cfg),
                    self._zona,
                )
            )
        )
        return Catalogo(
            publicaciones=aceptadas,
            productos=catalogo.productos,
            descubiertos=descubiertos,
            paginas_externas=catalogo.paginas_externas,
        )

    # --- El ciclo -----------------------------------------------------------------------

    def tick(self, ahora: dt.datetime) -> ResultadoTickAdquisicion:
        """Una vuelta a ``ahora`` (con zona): barrer, pausas, planificar y Worker caído."""
        ahora = a_utc(ahora, "ahora")
        barridos = self._repo.barrer(ahora)

        pausas = self._pausas()
        pausados = tuple(
            c for c in sorted(self._cfg.retailers) if self._revisar_pausa(c, pausas, ahora)
        )
        if pausados:
            pausas = self._pausas()

        consultas_hoy = self._consultas_hoy(ahora)
        # Los de hoy (topes y descubrimiento) y los del plazo de la ficha de Amazon (T70).
        desde = min(
            self._inicio_del_dia(ahora), ahora - dt.timedelta(hours=self._acq.amazon.every_hours)
        )
        existentes = {
            t.id: t
            for t in (
                *self._repo.trabajos_abiertos(),
                *self._repo.trabajos_creados_desde(desde),
            )
        }
        nuevos = planificar(
            self._catalogo(ahora),
            tuple(existentes.values()),
            pausas,
            ahora,
            self._cfg,
            consultas_hoy=consultas_hoy,
        )
        # Todos nacen en el mismo instante y el empate lo decidiría el ``id`` (al azar): el turno,
        # con un microsegundo entre uno y otro, conserva el orden de ``planificar`` (DEC-383).
        self._repo.crear_trabajos(
            Trabajo(
                id=str(self._nuevo_id()),
                comercio=n.comercio,
                tipo=n.tipo,
                objetivo=n.objetivo,
                estado=EstadoTrabajo.PENDIENTE,
                creado_en=ahora,
                sucursal=n.sucursal,
                siguiente_intento_en=ahora - dt.timedelta(microseconds=len(nuevos) - lugar),
                categoria=n.categoria,
            )
            for lugar, n in enumerate(nuevos)
        )

        caido = False
        if not self._worker_vivo(ahora):
            esperando = elegir(
                self._repo.trabajos_abiertos(), pausas, consultas_hoy, ahora, self._cfg
            )
            if esperando is not None:
                caido = True
                self._avisar_una_vez(ClaseAvisoAdquisicion.WORKER_CAIDO, ahora)
        return ResultadoTickAdquisicion(barridos, pausados, len(nuevos), caido)

    # --- Lo que pide oip-ingesta (T66) --------------------------------------------------

    def latido(self, fase: int, equipo: str, ahora: dt.datetime) -> bool:
        """Registra un latido del Worker; ``True`` si la fase y el equipo (fase 1) o la
        dirección (fase 2) son los autorizados. Si no, avisa ``IDENTIDAD`` (una vez desde el
        último latido aceptado) y devuelve ``False``: el Worker no recibe trabajos (A6 b)."""
        ahora = a_utc(ahora, "ahora")
        if isinstance(fase, bool) or not isinstance(fase, int) or fase not in (1, 2):
            raise ValueError("fase debe ser 1 o 2")
        autorizado = self._acq.authorized_host
        equipo_ok = (
            isinstance(equipo, str)
            and autorizado is not None
            and equipo.strip().casefold() == autorizado.casefold()
        )
        aceptado = fase == self._acq.phase and equipo_ok
        self._repo.latido(Latido(aceptado, fase, ahora))
        if not aceptado:
            self._avisar_una_vez(ClaseAvisoAdquisicion.IDENTIDAD, ahora)
        return aceptado

    def tomar(self, ahora: dt.datetime, *, comercio: str | None = None) -> Trabajo | None:
        """El siguiente trabajo para el Worker, ya ``TOMADO``; ``None`` si no hay o si el Worker
        no tiene un latido aceptado vigente."""
        ahora = a_utc(ahora, "ahora")
        if not self._worker_vivo(ahora):
            return None
        rechazado = self._repo.ultimo_latido(aceptado=False)
        aceptado = self._repo.ultimo_latido(aceptado=True)
        if (
            rechazado is not None
            and aceptado is not None
            and rechazado.visto_en > aceptado.visto_en
        ):
            return None
        pausas = self._pausas()
        consultas_hoy = self._consultas_hoy(ahora)
        permitidos = [
            c
            for c in self._cfg.retailers
            if (comercio is None or c == comercio)
            and puede_consultar(c, pausas, consultas_hoy, ahora, self._cfg)
        ]
        return self._repo.tomar(permitidos, ahora, ahora + self._silencio())

    def registrar_resultado(
        self,
        trabajo: str,
        resultado: Resultado,
        ahora: dt.datetime,
        *,
        duracion_ms: int | None = None,
        modo_acceso: ModoAcceso | None = None,
        codigo_error: str | None = None,
    ) -> bool:
        """El resultado de una consulta: bitácora, siguiente estado del trabajo (CMP-61) y
        revisión de la pausa (CMP-60). ``False`` si el trabajo no existe o ya estaba cerrado
        (un resultado repetido no se cuenta dos veces). Un ``codigo_error`` sin consulta
        (``tipos.CODIGOS_SIN_CONSULTA``) deja el trabajo ``FALLIDO`` sin reintento y queda en
        la bitácora sin contar en la tasa ni en el tope diario (T66)."""
        ahora = a_utc(ahora, "ahora")
        actual = self._repo.leer_trabajo(trabajo)
        if actual is None or actual.estado not in (
            EstadoTrabajo.PENDIENTE,
            EstadoTrabajo.TOMADO,
            EstadoTrabajo.REINTENTO,
        ):
            return False
        resultado = Resultado(resultado)
        siguiente = siguiente_intento(
            actual.intentos + 1,
            resultado,
            ahora,
            self._acq,
            hubo_consulta=hubo_consulta(codigo_error),
        )
        consulta = ConsultaRegistrada(
            id=self._nuevo_id(),
            trabajo=actual.id,
            comercio=actual.comercio,
            instante=ahora,
            resultado=resultado,
            fase=self._acq.phase,
            duracion_ms=duracion_ms,
            modo_acceso=modo_acceso,
            codigo_error=codigo_error,
        )
        if not self._repo.cerrar(actual.intentos, consulta, siguiente):
            return False
        self._revisar_pausa(actual.comercio, self._pausas(), ahora)
        return True

    # --- CLI ----------------------------------------------------------------------------

    def autorizar(self, comercio: str, quien: str, ahora: dt.datetime) -> Pausa | None:
        """``oip adquisicion autorizar <comercio>``: autoriza la pausa vigente (registra quién y
        cuándo) y el comercio se reanuda; ``None`` si no estaba en pausa."""
        ahora = a_utc(ahora, "ahora")
        for pausa in self._repo.pausas(comercio):
            if pausa.vigente(ahora):
                autorizada = autorizar(pausa, ahora, quien)
                self._repo.guardar_pausa(autorizada)
                return autorizada
        return None

    def estado(self, ahora: dt.datetime) -> EstadoAdquisicion:
        """``oip adquisicion estado`` a ``ahora``."""
        ahora = a_utc(ahora, "ahora")
        pausas = self._pausas()
        consultas_hoy = self._consultas_hoy(ahora)
        abiertos: dict[str, int] = {}
        for t in self._repo.trabajos_abiertos():
            abiertos[t.comercio] = abiertos.get(t.comercio, 0) + 1
        comercios = []
        for c in sorted(self._cfg.retailers):
            vigentes = [p for p in pausas.get(c, ()) if p.vigente(ahora)]
            comercios.append(
                EstadoComercio(
                    comercio=c,
                    activo=bool(self._cfg.retailers[c].active),
                    en_pausa=en_pausa(vigentes, ahora),
                    pausa_hasta=vigentes[-1].hasta if vigentes else None,
                    consultas_hoy=consultas_hoy.get(c, 0),
                    abiertos=abiertos.get(c, 0),
                )
            )
        ultimo = self._repo.ultimo_latido(aceptado=True)
        return EstadoAdquisicion(
            fase=self._acq.phase,
            comercios=tuple(comercios),
            ultimo_latido=None if ultimo is None else ultimo.visto_en,
            avisos_pendientes=len(self._repo.avisos(pendientes=True)),
        )
