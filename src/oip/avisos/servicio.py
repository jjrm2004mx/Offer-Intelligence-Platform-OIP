"""Servicio ``oip-avisos`` (CMP-54; design.md §2 y §3; CTR-20, CTR-22).

``Servicio.tick(ahora)`` hace una vuelta del ciclo, en el orden de design.md §2, cada paso en su
propia función:

1. **Viajes** (CMP-45, CMP-47): arma el plan con las oportunidades vigentes de tienda física y
   recoger en tienda y guarda los cambios de recomendación (TAB-15) y los viajes nuevos (TAB-16).
2. **Decisiones** (CMP-49, CMP-50): decide las evaluaciones vigentes sin decisión final, las
   reevaluaciones "ya no recomendada" y las de tienda cuyo viaje pasó a "ir"; un inmediato
   aparta su lugar en la ventana o se acumula.
3. **Envíos** (CMP-51, CMP-52): primer intento de los apartados y reintentos vencidos; también
   los reintentos del resumen y de los avisos de tienda (no cuentan en la ventana).
4. **Acumulados**: si hay lugar, **un** agrupado con todas las acumuladas, enviado en el mismo
   tick.
5. **Resumen**: el de la última hora de ``alerts.digest_times`` (zona PAR-01) que ya pasó, una
   sola vez por ranura, con lo decidido hasta esa hora; si no lleva nada, no se manda.
6. **Tiendas**: levanta, envía o limpia los avisos de precios distintos y levanta o limpia los
   de "sin distancia" (TAB-19; DEC-345 10).
7. **Operativos** (parte A, T65): por cada aviso 🛑 pendiente de TAB-24 (comercio en pausa,
   Worker caído, identidad no autorizada) arma un mensaje ``OPERATIVO`` (TAB-13) con el mismo
   ``id`` que el aviso, lo liga y lo envía; los reintentos van con los del paso 3. Sin
   ``operativos`` (la fuente de TAB-24) el paso no hace nada.
8. **Búsquedas** (parte D, T73): por cada búsqueda de cliente que pasó a ``PARCIAL`` (🛑 sin
   terminar a la hora, una sola vez) o a ``LISTA`` (🔎 con la recomendada) arma un mensaje
   ``OPERATIVO`` (no cuenta en la ventana) con un ``id`` fijo por búsqueda y aviso, lo envía y
   marca TAB-30. Sin ``busquedas`` (la fuente de TAB-30) el paso no hace nada.

Sin reglas propias: cada regla sale de ``oip.viajes``, ``oip.registros`` y ``oip.avisos``; aquí
solo se arman sus entradas y se guarda lo que devuelven. El instante de la vuelta es ``ahora``
(con zona): intentos, entregas y decisiones llevan ese instante (design.md §3). El único que lee
el reloj es ``correr``. La entrega es "al menos una vez": un ``TIEMPO`` después de que Telegram
aceptó el mensaje se reintenta y puede llegar dos veces (T58).

Ningún registro de log lleva datos: ni el token, ni el ``chat_id``, ni el texto del mensaje, ni
el de la excepción (solo su tipo).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from oip.avisos.botones import FirmaBotones
from oip.avisos.decision import (
    AvisoPrevio,
    DecisionAviso,
    OportunidadParaAviso,
    TipoDecision,
    decidir_aviso,
)
from oip.avisos.mensajes import (
    PREFIJO_DESARROLLO,
    AvisoBusquedaLista,
    AvisoOperativo,
    AvisoTienda,
    LineaAgrupado,
    LineaResumen,
    MensajeInmediato,
    RecomendadaBusqueda,
    Resumen,
    SucursalMensaje,
    ViajeMensaje,
    mensaje_agrupado,
    mensaje_busqueda_lista,
    mensaje_busqueda_tarde,
    mensaje_inmediato,
    mensaje_operativo,
    mensaje_resumen,
    mensaje_tienda,
    teclado_tienda,
)
from oip.avisos.telegram import Boton, Botones, Emisor
from oip.avisos.ventana import AvisoEnVentana, Lugar, Ventana
from oip.busqueda.modelos import EstadoComercio
from oip.catalogos import Confianza, EstadoDisponibilidad, ModoCompra, Nivel
from oip.configuracion import Configuracion, ConfiguracionVersionada
from oip.evaluacion.contexto import EvaluacionCanal, RegistroEvaluacion
from oip.lectura.formato import Momento
from oip.persistencia.adquisicion.protocolo import AvisoAdquisicion
from oip.persistencia.avisos.protocolo import (
    Aviso,
    AvisoDeTienda,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    RepositorioAvisos,
    TipoAvisoDeTienda,
    ViajeGuardado,
)
from oip.persistencia.busqueda.protocolo import AvisoBusqueda, TipoAvisoBusqueda
from oip.registros.historial import conteo_precios_distintos, precios_distintos
from oip.viajes.confianza import confianza_del_viaje
from oip.viajes.costos import SucursalViaje, zona
from oip.viajes.reconsulta import ReConsulta, ResultadoReConsulta
from oip.viajes.rutas import Candidata, Recomendacion, Viaje, armar_viajes, llamar

__all__ = [
    "ErrorArranque",
    "ErrorDeVuelta",
    "ResultadoTick",
    "Servicio",
    "exigir_configuracion_de_avisos",
    "id_aviso_busqueda",
    "mensaje_de_prueba",
]

_log = logging.getLogger("oip.avisos")

_CON_VIAJE = frozenset({ModoCompra.TIENDA, ModoCompra.RECOLECCION})
_DESDE_ESPERA = frozenset({TipoDecision.EN_ESPERA, TipoDecision.NO_IR})
_EN_MENSAJE = frozenset({TipoDecision.INMEDIATO, TipoDecision.RESUMEN})
_AL_RESUMEN = frozenset({TipoDecision.RESUMEN, TipoDecision.YA_NO_RECOMENDADO})
_FUERA_DE_VENTANA = (ClaseAviso.RESUMEN, ClaseAviso.TIENDA, ClaseAviso.OPERATIVO)
_ORDEN_NIVEL = {nivel: posicion for posicion, nivel in enumerate(Nivel)}  # 0 = el más alto


class ErrorDeVuelta(Exception):
    """Uno o más pasos de una vuelta fallaron (ya se registraron, sin datos); los demás
    corrieron."""

    def __init__(self, pasos: tuple[str, ...]) -> None:
        super().__init__("fallaron los pasos: " + ", ".join(pasos))
        self.pasos = pasos


class ErrorArranque(Exception):
    """La configuración no deja arrancar ``oip-avisos`` (CTR-16, CTR-20). Su mensaje no lleva
    valores."""


def exigir_configuracion_de_avisos(configuracion: Configuracion) -> None:
    """``ErrorArranque`` si la configuración no es del esquema "2" (sin ``trips``, ``alerts`` o
    ``records``) o si ``alerts.telegram.chat_id`` es 0 (CTR-20: no arranca hasta que Jesús
    cargue el suyo)."""
    if configuracion.trips is None or configuracion.alerts is None or configuracion.records is None:
        raise ErrorArranque(
            "la configuración es del esquema 1: oip-avisos necesita schemaVersion 2 "
            "(trips, alerts y records)"
        )
    if configuracion.alerts.telegram.chat_id == 0:
        raise ErrorArranque(
            "alerts.telegram.chat_id es 0: cargue el chat_id de Telegram en la configuración"
        )


def mensaje_de_prueba() -> str:
    """El texto de ``oip avisos prueba`` (CTR-22): siempre con el prefijo 🧪."""
    return f"{PREFIJO_DESARROLLO}\nMensaje de prueba de OIP: el canal de avisos funciona."


def _exigir_instante(valor: object, nombre: str) -> dt.datetime:
    if not isinstance(valor, dt.datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")
    return valor


@dataclass(frozen=True)
class ResultadoTick:
    """Lo que hizo una vuelta, para la salida de ``oip avisos tick`` (sin datos)."""

    decisiones: int = 0
    envios: int = 0
    entregados: int = 0
    viajes: int = 0


class FuenteAvisosOperativos(Protocol):
    """Lo que ``oip-avisos`` lee y marca de TAB-24 (``RepositorioAdquisicion``, CTR-25)."""

    def avisos(self, *, pendientes: bool = False) -> tuple[AvisoAdquisicion, ...]: ...

    def marcar_aviso(self, id_: UUID, aviso: UUID) -> bool: ...


class FuenteAvisosBusqueda(Protocol):
    """Lo que ``oip-avisos`` lee y marca de TAB-30 (``RepositorioBusqueda``; T73)."""

    def avisos_pendientes(self) -> tuple[AvisoBusqueda, ...]: ...

    def marcar_aviso(self, numero: int, tipo: TipoAvisoBusqueda, ahora: dt.datetime) -> bool: ...


#: Espacio de los ``id`` de los mensajes de una búsqueda: el mismo aviso, el mismo ``id``.
_ESPACIO_BUSQUEDA = UUID("8f2b0c3e-3d1a-5e8b-9c47-0d73a1b2c3d4")


def id_aviso_busqueda(numero: int, tipo: TipoAvisoBusqueda) -> UUID:
    """El ``id`` del mensaje (TAB-13) del aviso ``tipo`` de la búsqueda ``numero``."""
    return uuid5(_ESPACIO_BUSQUEDA, f"busqueda:{int(numero)}:{TipoAvisoBusqueda(tipo).value}")


@dataclass
class _Cuenta:
    decisiones: int = 0
    envios: int = 0
    entregados: int = 0
    viajes: int = 0


def _canal(registro: RegistroEvaluacion) -> EvaluacionCanal | None:
    """El ``evaluation_channel`` del canal elegido."""
    for canal in registro.canales:
        if canal.canal is registro.canal_elegido:
            return canal
    return None


def _resultado(guardada: ReConsultaGuardada | None) -> ResultadoReConsulta | None:
    """Una re-consulta de TAB-18 como la recibe la confianza del viaje (CMP-47)."""
    if guardada is None:
        return None
    if guardada.ok:
        return ResultadoReConsulta(
            ok=True,
            estado=guardada.estado,
            cantidad=guardada.cantidad,
            extraida_en=guardada.consultada_en,
        )
    return ResultadoReConsulta(ok=False, codigo=guardada.codigo_error)


class Servicio:
    """El servicio de avisos (CMP-54). Ver el docstring del módulo.

    ``repositorio_b`` es el repositorio de la parte B (lee evaluaciones por id);
    ``repositorio_avisos``, el de TAB-13 a TAB-19 (CTR-18). ``configuracion`` debe ser del
    esquema "2" (``ErrorArranque`` si no). ``zona`` es la de PAR-01 (``general.timezone``).
    ``url_tablero`` es ``OIP_AVISOS_URL_TABLERO``; ``desarrollo``, ``OIP_AVISOS_MODO=desarrollo``;
    ``desde``, ``OIP_AVISOS_DESDE`` (las evaluaciones anteriores no se avisan). Con ``firma``
    (derivada del token del bot, T63), los avisos inmediatos de tienda física y recoger en
    tienda llevan los botones "Re-consultar tienda" y "Registrar visita" (guía §10.2); sin
    ella, van sin teclado. ``operativos`` es la fuente de los avisos 🛑 de la parte A (TAB-24;
    T65); sin ella, el paso 7 no hace nada."""

    def __init__(
        self,
        repositorio_b: object,
        repositorio_avisos: RepositorioAvisos,
        configuracion: ConfiguracionVersionada | Configuracion,
        emisor: Emisor,
        reconsulta: ReConsulta,
        zona: str | dt.tzinfo,
        *,
        url_tablero: str,
        desarrollo: bool = False,
        desde: dt.datetime | None = None,
        nuevo_id: Callable[[], UUID] = uuid4,
        firma: FirmaBotones | None = None,
        operativos: FuenteAvisosOperativos | None = None,
        busquedas: FuenteAvisosBusqueda | None = None,
    ) -> None:
        self._poner(configuracion)
        if desde is not None:
            _exigir_instante(desde, "desde")
        if not isinstance(desarrollo, bool):
            raise TypeError("desarrollo: se esperaba un bool")
        if firma is not None and not isinstance(firma, FirmaBotones):
            raise TypeError("firma: se esperaba un FirmaBotones")
        self._firma = firma
        self._operativos = operativos
        self._busquedas = busquedas
        self._b = repositorio_b
        self._avisos = repositorio_avisos
        self._emisor = emisor
        self._reconsulta = reconsulta
        self._zona = ZoneInfo(zona) if isinstance(zona, str) else zona
        self._url = url_tablero
        self._desarrollo = desarrollo
        self._desde = desde
        self._nuevo_id = nuevo_id

    def __repr__(self) -> str:
        return "Servicio(oip-avisos)"

    def _poner(self, configuracion: ConfiguracionVersionada | Configuracion) -> Configuracion:
        contenido = (
            configuracion.contenido
            if isinstance(configuracion, ConfiguracionVersionada)
            else configuracion
        )
        if not isinstance(contenido, Configuracion):
            raise TypeError("configuracion: se esperaba una Configuracion")
        exigir_configuracion_de_avisos(contenido)
        sucursales = {
            codigo: SucursalViaje.desde_configuracion(codigo, s)
            for codigo, s in contenido.stores.items()
        }
        vacia = Ventana.desde_configuracion(contenido)
        self._config = contenido
        # Las mismas secciones, sin ``None`` (ya se exigieron arriba).
        self._trips = contenido.trips
        self._alertas = contenido.alerts
        self._records = contenido.records
        self._sucursales: dict[str, SucursalViaje | None] = sucursales
        self._vacia = vacia
        return contenido

    def usar_configuracion(self, configuracion: ConfiguracionVersionada | Configuracion) -> None:
        """Los valores que valen desde la siguiente vuelta (DEC-361). Si no sirven para avisos
        (``exigir_configuracion_de_avisos``), levanta y sigue con los que tenía."""
        contenido = self._poner(configuracion)
        self._zona = ZoneInfo(contenido.general.timezone)

    # --- El ciclo ---------------------------------------------------------------------

    def tick(self, ahora: dt.datetime) -> ResultadoTick:
        """Una vuelta del ciclo a ``ahora`` (con zona): los seis pasos de design.md §2 y el de
        los avisos operativos (T65)."""
        _exigir_instante(ahora, "ahora")
        cuenta = _Cuenta()
        fallidos = []
        pasaron_a_ir: set[UUID] = set()
        pasos: tuple[tuple[str, Callable[[], object]], ...] = (
            ("viajes", lambda: pasaron_a_ir.update(self._viajes(ahora, cuenta))),
            ("decisiones", lambda: self._decisiones(ahora, pasaron_a_ir, cuenta)),
            ("envios", lambda: self._envios(ahora, cuenta)),
            ("acumulados", lambda: self._acumulados(ahora, cuenta)),
            ("resumen", lambda: self._resumen(ahora, cuenta)),
            ("tiendas", lambda: self._tiendas(ahora, cuenta)),
            ("operativos", lambda: self._avisos_operativos(ahora, cuenta)),
            ("busquedas", lambda: self._avisos_busqueda(ahora, cuenta)),
        )
        # Un paso que falla no detiene a los demás (los reintentos y el resumen siguen); se
        # registra sin datos y la vuelta termina con ErrorDeVuelta.
        for nombre, paso in pasos:
            try:
                paso()
            except Exception as error:  # noqa: BLE001
                _log.error("oip-avisos: falló el paso %s (%s)", nombre, type(error).__name__)
                fallidos.append(nombre)
        if fallidos:
            raise ErrorDeVuelta(tuple(fallidos))
        return ResultadoTick(**dataclasses.asdict(cuenta))

    def correr(
        self,
        reloj: Callable[[], dt.datetime],
        pausa: float,
        *,
        dormir: Callable[[float], None] = time.sleep,
        vueltas: int | None = None,
        comprobar: Callable[[], None] | None = None,
        al_dia: Callable[[dt.datetime], object] | None = None,
    ) -> None:
        """Llama a ``tick(reloj())`` cada ``pausa`` segundos (``OIP_AVISOS_PAUSA_S``). Un error
        de un ``tick`` se registra sin datos (solo su tipo) y el ciclo sigue. ``vueltas`` limita
        las vueltas (pruebas); ``None``, sin fin. ``comprobar`` se llama antes de cada vuelta
        (el candado de T61): si levanta, el ciclo se detiene con ese error. ``al_dia`` también,
        con el instante de la vuelta: trae los valores que Jesús haya cambiado en el tablero
        (``ConfiguracionVigente.al_dia``; DEC-361)."""
        hechas = 0
        while vueltas is None or hechas < vueltas:
            if comprobar is not None:
                comprobar()
            try:
                ahora = reloj()
                if al_dia is not None:
                    al_dia(ahora)
                self.tick(ahora)
            except Exception as error:  # noqa: BLE001 - un tick fallido no detiene el servicio
                _log.error("oip-avisos: falló una vuelta (%s)", type(error).__name__)
            hechas += 1
            if vueltas is None or hechas < vueltas:
                dormir(pausa)

    # --- Paso 1: viajes ---------------------------------------------------------------

    def _viajes(self, ahora: dt.datetime, cuenta: _Cuenta) -> set[UUID]:
        """Arma el plan y guarda lo que cambió. Devuelve las evaluaciones que pasaron a ``IR``."""
        anteriores = {e.evaluacion: e for e in self._avisos.estados_de_viaje()}
        registros: dict[UUID, RegistroEvaluacion] = {}
        candidatas: list[Candidata] = []
        confianzas: dict[UUID, tuple[Confianza | None, bool]] = {}
        for r in self._avisos.vigentes_para_avisos(ahora):
            observacion = r.entrada.oferta.observacion
            canal = _canal(r)
            tienda = observacion.store_code
            if (
                observacion.purchase_mode not in _CON_VIAJE
                or tienda is None
                or r.id_publicacion is None
                or canal is None
                or canal.ganancia_total is None
            ):
                continue
            ultima = self._avisos.ultima_reconsulta(r.id_publicacion)
            exitosa = self._avisos.ultima_reconsulta(r.id_publicacion, exitosa=True)
            confianza = confianza_del_viaje(
                observacion,
                _resultado(ultima),
                self._avisos.visitas(tienda, instante=ahora),
                ahora,
                self._config,
                producto=r.id_producto,
                evaluacion=r.id,
                ultima_exitosa=_resultado(exitosa),
            )
            previo = self._espera_de(r, anteriores)
            registros[r.id] = r
            confianzas[r.id] = (confianza.confianza, confianza.no_se_pudo_confirmar)
            candidatas.append(
                Candidata(
                    evaluacion=r.id,
                    publicacion=r.id_publicacion,
                    tienda=tienda,
                    total_profit=canal.ganancia_total,
                    # Sin confianza (la RN no la da) no se arma viaje: como Baja.
                    confianza=confianza.confianza or Confianza.BAJA,
                    is_clearance=bool(observacion.is_clearance),
                    primera_espera=previo.primera_espera_en if previo else None,
                )
            )
        plan = armar_viajes(
            candidatas, self._sucursales, self._trips, self._config.local_sale.transport, ahora
        )
        ids = [self._guardar_viaje(v, anteriores, registros, ahora, cuenta) for v in plan.viajes]
        pasaron: set[UUID] = set()
        for estado in plan.estados:
            c = estado.candidata
            previo = anteriores.get(c.evaluacion)
            espera = self._espera_de(registros[c.evaluacion], anteriores)
            primera = espera.primera_espera_en if espera is not None else None
            if primera is None and estado.recomendacion is Recomendacion.EN_ESPERA:
                primera = ahora
            confianza, sin_confirmar = confianzas[c.evaluacion]
            nuevo = EstadoDeViajeGuardado(
                evaluacion=c.evaluacion,
                tienda=c.tienda,
                recomendacion=estado.recomendacion,
                actualizado_en=ahora,
                motivo=estado.motivo,
                primera_espera_en=primera,
                espera_hasta=estado.espera_hasta,
                viaje=ids[estado.viaje] if estado.viaje is not None else None,
                confianza=confianza,
                sin_confirmar=sin_confirmar,
            )
            if previo is None or dataclasses.replace(previo, actualizado_en=ahora) != nuevo:
                self._avisos.guardar_estado_de_viaje(nuevo)
            if estado.recomendacion is Recomendacion.IR and (
                previo is None or previo.recomendacion is not Recomendacion.IR
            ):
                pasaron.add(c.evaluacion)
        return pasaron

    @staticmethod
    def _espera_de(
        r: RegistroEvaluacion, anteriores: Mapping[UUID, EstadoDeViajeGuardado]
    ) -> EstadoDeViajeGuardado | None:
        """El estado con la primera espera de ``r``. Volver a calcular la misma oferta con otros
        valores no reinicia los días que lleva esperando compañía para el viaje (DEC-362)."""
        estado = anteriores.get(r.id)
        if estado is None and r.entrada.recalculado_en is not None:
            return anteriores.get(r.id_evaluacion_anterior)  # type: ignore[arg-type]
        return estado

    def _guardar_viaje(
        self,
        viaje: Viaje,
        anteriores: Mapping[UUID, EstadoDeViajeGuardado],
        registros: Mapping[UUID, RegistroEvaluacion],
        ahora: dt.datetime,
        cuenta: _Cuenta,
    ) -> UUID:
        """El id del viaje: el guardado si es el mismo (mismas oportunidades y mismos números),
        o uno nuevo (TAB-16 solo inserta)."""
        evaluaciones = frozenset(c.evaluacion for c in viaje.candidatas)
        llama = llamar(viaje.ganancia, viaje.confianza, self._trips)
        numeros = (
            tuple(viaje.tiendas),
            viaje.zona,
            viaje.km,
            viaje.horas,
            viaje.costo,
            viaje.ganancia,
            llama,
        )
        for id_ in {e.viaje for e in anteriores.values() if e.evaluacion in evaluaciones}:
            if id_ is None:
                continue
            miembros = {e.evaluacion for e in anteriores.values() if e.viaje == id_}
            guardado = self._avisos.leer_viaje(id_)
            if guardado is None or miembros != evaluaciones:
                continue
            if (
                tuple(guardado.tiendas),
                guardado.zona,
                guardado.km,
                guardado.horas,
                guardado.costo,
                guardado.ganancia_viaje,
                guardado.llamar,
            ) == numeros:
                return id_
        nuevo = ViajeGuardado(
            id=self._nuevo_id(),
            calculado_en=ahora,
            tiendas=tuple(viaje.tiendas),
            zona=viaje.zona,
            km=viaje.km,
            horas=viaje.horas,
            costo=viaje.costo,
            ganancia_oportunidades=sum((c.total_profit for c in viaje.candidatas), Decimal("0.00")),
            ganancia_viaje=viaje.ganancia,
            llamar=llama,
            id_version_configuracion=max(
                registros[c.evaluacion].id_version_configuracion or 0 for c in viaje.candidatas
            ),
        )
        self._avisos.guardar_viaje(nuevo)
        cuenta.viajes += 1
        return nuevo.id

    # --- Paso 2: decisiones -----------------------------------------------------------

    def _por_decidir(
        self, ahora: dt.datetime, pasaron_a_ir: set[UUID]
    ) -> tuple[list[RegistroEvaluacion], dict[UUID, DecisionGuardada | None]]:
        registros: dict[UUID, RegistroEvaluacion] = {}
        for r in (
            *self._avisos.vigentes_para_avisos(ahora),
            *self._avisos.vigentes_ya_no_recomendadas(ahora),
        ):
            registros.setdefault(r.id, r)
        elegidos: list[RegistroEvaluacion] = []
        previas: dict[UUID, DecisionGuardada | None] = {}
        for r in registros.values():
            if self._desde is not None and r.evaluado_en < self._desde:
                continue
            previa = self._avisos.decision(r.id)
            reabrir = (
                r.id in pasaron_a_ir and previa is not None and previa.decision in _DESDE_ESPERA
            )
            if previa is None or not previa.decision.es_final or reabrir:
                elegidos.append(r)
                previas[r.id] = previa
        elegidos.sort(key=lambda r: (r.evaluado_en, r.id))
        return elegidos, previas

    def _decisiones(self, ahora: dt.datetime, pasaron_a_ir: set[UUID], cuenta: _Cuenta) -> None:
        elegidos, previas = self._por_decidir(ahora, pasaron_a_ir)
        estados = {e.evaluacion: e for e in self._avisos.estados_de_viaje()}
        registros = {r.id: r for r in elegidos}
        oportunidades: dict[UUID, OportunidadParaAviso] = {}
        for r in elegidos:
            o = self._oportunidad(r, estados, ahora)
            if o is not None:
                oportunidades[r.id] = o
        hechas: set[UUID] = set()
        for r in elegidos:
            if r.id in hechas or r.id not in oportunidades:
                continue
            o = oportunidades[r.id]
            misma_clave = [
                otra
                for id_, otra in oportunidades.items()
                if id_ not in hechas and id_ != r.id and otra.clave == o.clave
            ]
            try:
                decision = decidir_aviso(
                    o, self._previo(o, ahora), self._config, ahora=ahora, misma_clave=misma_clave
                )
                hechas.update(decision.evaluaciones)  # type: ignore[arg-type]
                self._guardar_decision(decision, previas, registros, estados, ahora, cuenta)
            except Exception as error:  # noqa: BLE001 - una evaluación rara no detiene a las demás
                hechas.add(r.id)
                _log.error(
                    "oip-avisos: no se pudo decidir una evaluación (%s)", type(error).__name__
                )

    def _oportunidad(
        self,
        r: RegistroEvaluacion,
        estados: Mapping[UUID, EstadoDeViajeGuardado],
        ahora: dt.datetime,
    ) -> OportunidadParaAviso | None:
        observacion = r.entrada.oferta.observacion
        precio = observacion.price.current
        if r.id_producto is None or precio is None:
            return None
        estado = estados.get(r.id)
        viaje: Recomendacion | None = None
        if observacion.purchase_mode in _CON_VIAJE:
            # Sin estado de viaje (sin tienda o sin ganancia en el canal elegido) no se viaja.
            viaje = estado.recomendacion if estado is not None else Recomendacion.NO_IR
        sucursal = self._sucursales.get(observacion.store_code or "")
        return OportunidadParaAviso(
            evaluacion=r.id,
            producto=r.id_producto,
            cadena=self._cadena(observacion.retailer_code),
            resultado=r.resultado,
            alert_level=r.nivel_aviso,
            purchase_mode=observacion.purchase_mode,
            disponibilidad=observacion.availability.state,
            precio=precio,
            chosen_channel=r.canal_elegido,
            canales=tuple((c.canal, c.nivel) for c in r.canales),
            no_longer_recommended=r.ya_no_recomendado,
            anterior_con_aviso_entregado=self._anterior_entregado(r, ahora),
            viaje=viaje,
            tienda=observacion.store_code,
            garita_km=sucursal.garita_km if sucursal is not None else None,
            confianza=estado.confianza if estado is not None else None,
            nivel_avisado=self._nivel_avisado(r),
        )

    def _anteriores(self, r: RegistroEvaluacion) -> Iterator[DecisionGuardada]:
        """La decisión de la evaluación anterior a ``r`` y, si esa solo fue la misma oferta vuelta
        a calcular con otros valores (DEC-362), la de la que recalculó, hasta la original."""
        while r.id_evaluacion_anterior is not None:
            decision = self._avisos.decision(r.id_evaluacion_anterior)
            if decision is not None:
                yield decision
            anterior = self._b.leer_evaluacion(r.id_evaluacion_anterior)  # type: ignore[attr-defined]
            if (
                not isinstance(anterior, RegistroEvaluacion)
                or anterior.entrada.recalculado_en is None
            ):
                return
            r = anterior

    def _nivel_avisado(self, r: RegistroEvaluacion) -> Nivel | None:
        """El mejor nivel con que ya se avisó la oferta que ``r`` volvió a calcular; ``None`` si
        ``r`` es de una lectura nueva o si nadie avisó (DEC-362)."""
        if r.entrada.recalculado_en is None:
            return None
        niveles = [d.nivel for d in self._anteriores(r) if d.nivel and self._ya_avisada(d)]
        return min(niveles, key=_ORDEN_NIVEL.__getitem__, default=None)

    def _ya_avisada(self, d: DecisionGuardada) -> bool:
        """El aviso de ``d`` ya salió, está por salir o no hacía falta. Lo que espera al resumen
        todavía no: el resumen solo lleva las evaluaciones vigentes."""
        if d.decision is TipoDecision.REPETIDO:
            return True
        if d.decision not in _EN_MENSAJE:
            return False
        if d.aviso is None:
            return d.acumulada
        aviso = self._avisos.leer_aviso(d.aviso)
        return aviso is not None and aviso.no_entregado_en is None

    def _cadena(self, comercio: str) -> str:
        """La cadena del comercio (PAR-02), la mitad de la clave del aviso (DEC-345 17)."""
        datos = self._config.retailers.get(comercio)
        return datos.chain if datos is not None else comercio

    def _anterior_entregado(self, r: RegistroEvaluacion, ahora: dt.datetime) -> bool:
        """La evaluación anterior de una reevaluación "ya no recomendada" tuvo un aviso
        entregado (fila 1 de design.md §6; DEC-345 18)."""
        if not r.ya_no_recomendado:
            return False
        for anterior in self._anteriores(r):
            if anterior.aviso is None or anterior.decision not in _EN_MENSAJE:
                continue
            aviso = self._avisos.leer_aviso(anterior.aviso)
            if aviso is not None and aviso.entregado_en is not None:
                return aviso.entregado_en <= ahora
        return False

    def _previo(self, o: OportunidadParaAviso, ahora: dt.datetime) -> AvisoPrevio | None:
        """El último aviso entregado de la clave: su entrega, el mejor nivel y el menor precio
        de las oportunidades que llevó (regla de no repetir, C5)."""
        ultimo = self._avisos.ultimo_entregado(o.producto, o.cadena, instante=ahora)  # type: ignore[arg-type]
        if ultimo is None:
            return None
        aviso, decisiones = ultimo
        con_nivel = [d for d in decisiones if d.decision in _EN_MENSAJE and d.nivel is not None]
        if not con_nivel or aviso.entregado_en is None:
            return None
        nivel = min((d.nivel for d in con_nivel), key=_ORDEN_NIVEL.__getitem__)  # type: ignore[arg-type]
        return AvisoPrevio(aviso.entregado_en, nivel, min(d.precio for d in con_nivel))  # type: ignore[arg-type]

    def _guardar_decision(
        self,
        decision: DecisionAviso,
        previas: Mapping[UUID, DecisionGuardada | None],
        registros: Mapping[UUID, RegistroEvaluacion],
        estados: Mapping[UUID, EstadoDeViajeGuardado],
        ahora: dt.datetime,
        cuenta: _Cuenta,
    ) -> None:
        tipo = decision.tipo
        guardadas = []
        for o in decision.oportunidades:
            previa = previas.get(o.evaluacion)  # type: ignore[call-overload]
            if previa is not None and previa.decision is tipo and not tipo.es_final:
                continue  # sigue igual: conserva el instante en que se decidió
            guardadas.append(
                DecisionGuardada(
                    evaluacion=o.evaluacion,  # type: ignore[arg-type]
                    producto=o.producto,  # type: ignore[arg-type]
                    cadena=o.cadena,
                    decidida_en=ahora,
                    decision=tipo,
                    nivel=o.alert_level,
                    precio=o.precio,
                )
            )
        if not guardadas:
            return
        cuenta.decisiones += len(guardadas)
        if tipo is not TipoDecision.INMEDIATO:
            for d in guardadas:
                self._avisos.guardar_decision(d)
            return
        id_ = self._nuevo_id()
        _, lugar = self._avisos.ventana(ahora, self._config).decidir(id_, ahora)
        if lugar is Lugar.ACUMULADO:
            for d in guardadas:
                self._avisos.guardar_decision(dataclasses.replace(d, acumulada=True))
            return
        cuerpo = self._cuerpo_inmediato(decision, registros, estados, ahora)
        self._avisos.guardar_aviso(
            Aviso(id_, ClaseAviso.INMEDIATO, ahora, cuerpo=cuerpo),
            [dataclasses.replace(d, aviso=id_) for d in guardadas],
        )

    def _momento(self, r: RegistroEvaluacion, ahora: dt.datetime) -> Momento:
        """El dato de disponibilidad más nuevo: la oferta o la última re-consulta exitosa."""
        instante = r.entrada.oferta.observacion.extracted_at
        if r.id_publicacion is not None:
            exitosa = self._avisos.ultima_reconsulta(r.id_publicacion, exitosa=True)
            if exitosa is not None and exitosa.consultada_en > instante:
                instante = exitosa.consultada_en
        return Momento.desde(instante, self._zona, ahora)

    def _cuerpo_inmediato(
        self,
        decision: DecisionAviso,
        registros: Mapping[UUID, RegistroEvaluacion],
        estados: Mapping[UUID, EstadoDeViajeGuardado],
        ahora: dt.datetime,
    ) -> str:
        primera = registros[decision.oportunidades[0].evaluacion]  # type: ignore[index]
        observacion = primera.entrada.oferta.observacion
        con_ganancia = [c for c in primera.canales if c.ganancia_total is not None]
        mejor = max(con_ganancia, key=lambda c: c.ganancia_total)  # type: ignore[arg-type,return-value]
        sucursales: tuple[SucursalMensaje, ...] = ()
        viaje: ViajeMensaje | None = None
        if observacion.purchase_mode in _CON_VIAJE:
            lineas = []
            for o in decision.oportunidades:
                if o.tienda is None:
                    continue
                sucursal = self._sucursales.get(o.tienda)
                lineas.append(
                    SucursalMensaje(
                        cadena=observacion.retailer_code,
                        nombre=o.tienda,
                        zona=zona(sucursal.garita_km, self._trips) if sucursal else None,
                        confianza=o.confianza,
                        dato=self._momento(registros[o.evaluacion], ahora),  # type: ignore[index]
                    )
                )
            sucursales = tuple(lineas)
            estado = estados.get(primera.id)
            guardado = (
                self._avisos.leer_viaje(estado.viaje)
                if estado is not None and estado.viaje is not None
                else None
            )
            if guardado is not None:
                viaje = ViajeMensaje(
                    Recomendacion.IR,
                    guardado.ganancia_viaje,
                    guardado.costo,
                    llamar=guardado.llamar,
                    no_confirmado=estado.sin_confirmar,  # type: ignore[union-attr]
                )
        modelo = MensajeInmediato(
            evaluacion=primera.id,
            nivel=primera.nivel_aviso,  # type: ignore[arg-type]
            canal=primera.canal_elegido,  # type: ignore[arg-type]
            cadena=observacion.retailer_code,
            marca=observacion.brand,
            modelo=observacion.model,
            mejor_ganancia=(mejor.canal, mejor.ganancia_total),  # type: ignore[arg-type]
            mejor_nivel=primera.canal_aviso or primera.canal_elegido,  # type: ignore[arg-type]
            sucursales=sucursales,
            viaje=viaje,
        )
        return mensaje_inmediato(modelo, url_tablero=self._url, desarrollo=self._desarrollo)

    # --- Paso 3: envíos ---------------------------------------------------------------

    def _enviar(
        self, aviso: Aviso, ventana: Ventana, ahora: dt.datetime, cuenta: _Cuenta
    ) -> Ventana:
        """Un intento del aviso a ``ahora``: envía su cuerpo, actualiza la ventana (primer
        intento, entrega o falla, S-32) y guarda el intento con el aviso al día (una
        transacción)."""
        estado = ventana.aviso(aviso.id)
        if estado.primer_intento is None:
            ventana = ventana.primer_intento(aviso.id, ahora)
        envio = self._emisor.enviar(aviso.cuerpo or "", self._botones(aviso))
        if envio.entregado:
            ventana = ventana.entregado(aviso.id, ahora)
        else:
            ventana = ventana.fallo(aviso.id, ahora)
        despues = ventana.aviso(aviso.id)
        al_dia = dataclasses.replace(
            aviso,
            intentos=aviso.intentos + 1,
            primer_intento=despues.primer_intento,
            proximo_intento=despues.proximo_intento(ventana.reintentos),
            entregado_en=despues.entregado_en,
            no_entregado_en=despues.no_entregado_en,
        )
        codigo = None if envio.entregado else str(envio.codigo_error)
        self._avisos.guardar_intento(Intento(aviso.id, ahora, envio.entregado, codigo), al_dia)
        cuenta.envios += 1
        cuenta.entregados += int(envio.entregado)
        return ventana

    def _botones(self, aviso: Aviso) -> Botones | None:
        """El teclado del aviso inmediato de tienda física o recoger en tienda (T63): una fila
        por sucursal, en el orden del aviso (cercanía a la garita, sin distancia al final y
        luego el código). Se arma al enviar, con las evaluaciones que lleva el aviso, así un
        reintento lleva el mismo teclado. Sin ``firma`` o en otro aviso, ``None``."""
        if self._firma is None or aviso.clase is not ClaseAviso.INMEDIATO:
            return None
        sucursales: list[tuple[str, UUID]] = []
        for d in self._avisos.decisiones_del_aviso(aviso.id):
            r = self._b.leer_evaluacion(d.evaluacion)  # type: ignore[attr-defined]
            if not isinstance(r, RegistroEvaluacion):
                continue
            observacion = r.entrada.oferta.observacion
            if observacion.purchase_mode in _CON_VIAJE and observacion.store_code:
                sucursales.append((observacion.store_code, r.id))
        sucursales.sort(key=self._orden_sucursal)
        filas = teclado_tienda(sucursales, self._firma)
        if not filas:
            return None
        return tuple(tuple(Boton(texto, dato) for texto, dato in fila) for fila in filas)

    def _orden_sucursal(self, sucursal: tuple[str, UUID]) -> tuple[bool, Decimal, str]:
        datos = self._sucursales.get(sucursal[0])
        km = datos.garita_km if datos is not None else None
        return (km is None, km if km is not None else Decimal(0), sucursal[0])

    def _envios(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        ventana = self._avisos.ventana(ahora, self._config)
        for estado in (*ventana.sin_primer_intento(ahora), *ventana.vencidos(ahora)):
            aviso = self._avisos.leer_aviso(estado.clave)  # type: ignore[arg-type]
            if aviso is not None:
                ventana = self._enviar(aviso, ventana, ahora, cuenta)
        for aviso in self._avisos.avisos_pendientes(instante=ahora, clases=_FUERA_DE_VENTANA):
            self._enviar_fuera_de_ventana(aviso, ahora, cuenta, solo_si_toca=True)

    def _enviar_fuera_de_ventana(
        self, aviso: Aviso, ahora: dt.datetime, cuenta: _Cuenta, *, solo_si_toca: bool
    ) -> None:
        """El resumen y los avisos de tienda no cuentan en la ventana, pero se reintentan igual
        (S-32): una ventana propia de un solo aviso da el instante del siguiente intento."""
        fallos = sum(1 for i in self._avisos.intentos(aviso.id) if not i.ok)
        estado = AvisoEnVentana(
            clave=aviso.id,
            oportunidades=(),
            agrupado=False,
            decidido_en=aviso.decidido_en,
            primer_intento=aviso.primer_intento,
            fallos=fallos,
        )
        ventana = dataclasses.replace(self._vacia, avisos=(estado,))
        if solo_si_toca and estado.primer_intento is not None:
            siguiente = estado.proximo_intento(ventana.reintentos)
            if siguiente is None or siguiente > ahora:
                return
        self._enviar(aviso, ventana, ahora, cuenta)

    # --- Paso 4: acumulados -----------------------------------------------------------

    def _acumulados(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        id_ = self._nuevo_id()
        ventana, agrupado = self._avisos.ventana(ahora, self._config).liberar_acumulados(
            ahora, clave=id_
        )
        if agrupado is None:
            return
        estados = {e.evaluacion: e for e in self._avisos.estados_de_viaje()}
        lineas = []
        decisiones = []
        for evaluacion in agrupado.oportunidades:
            decision = self._avisos.decision(evaluacion)  # type: ignore[arg-type]
            r = self._b.leer_evaluacion(evaluacion)  # type: ignore[attr-defined]
            if decision is None or not isinstance(r, RegistroEvaluacion):
                continue
            decisiones.append(dataclasses.replace(decision, aviso=id_))
            lineas.append(self._linea_agrupado(r, decision, estados))
        cuerpo = mensaje_agrupado(lineas, url_tablero=self._url, desarrollo=self._desarrollo)
        aviso = Aviso(id_, ClaseAviso.AGRUPADO, ahora, cuerpo=cuerpo)
        self._avisos.guardar_aviso(aviso, decisiones)
        self._enviar(aviso, ventana, ahora, cuenta)

    def _linea_agrupado(
        self,
        r: RegistroEvaluacion,
        decision: DecisionGuardada,
        estados: Mapping[UUID, EstadoDeViajeGuardado],
    ) -> LineaAgrupado:
        """La ganancia del viaje en tienda; la del canal elegido en envío (CMP-51)."""
        observacion = r.entrada.oferta.observacion
        canal = _canal(r)
        ganancia = canal.ganancia_total if canal is not None else None
        estado = estados.get(r.id)
        if observacion.purchase_mode in _CON_VIAJE and estado is not None and estado.viaje:
            guardado = self._avisos.leer_viaje(estado.viaje)
            if guardado is not None:
                ganancia = guardado.ganancia_viaje
        return LineaAgrupado(
            nivel=decision.nivel or r.nivel_aviso,  # type: ignore[arg-type]
            cadena=observacion.retailer_code,
            marca=observacion.brand,
            modelo=observacion.model,
            ganancia=ganancia if ganancia is not None else Decimal("0.00"),
        )

    # --- Paso 5: resumen --------------------------------------------------------------

    def _ranura(self, ahora: dt.datetime) -> dt.datetime | None:
        """La hora de ``alerts.digest_times`` más reciente que ya pasó a ``ahora`` (en la zona
        de PAR-01, hoy o ayer), en UTC."""
        local = ahora.astimezone(self._zona)
        pasadas = []
        for dia in (local.date(), local.date() - dt.timedelta(days=1)):
            for texto in self._alertas.digest_times:
                horas, minutos = (int(p) for p in texto.split(":"))
                ranura = dt.datetime.combine(dia, dt.time(horas, minutos), tzinfo=self._zona)
                if ranura <= ahora:
                    pasadas.append(ranura)
        return max(pasadas).astimezone(dt.UTC) if pasadas else None

    def _resumen(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        ranura = self._ranura(ahora)
        if ranura is None or (self._desde is not None and ranura < self._desde):
            return
        if self._avisos.resumen_enviado(ranura):
            return
        recomendables = []
        ya_no = []
        decisiones = []
        registros: dict[UUID, RegistroEvaluacion] = {}
        for r in (
            *self._avisos.vigentes_para_avisos(ahora),
            *self._avisos.vigentes_ya_no_recomendadas(ahora),
        ):
            registros.setdefault(r.id, r)
        for r in sorted(registros.values(), key=lambda r: (r.evaluado_en, r.id)):
            decision = self._avisos.decision(r.id)
            if (
                decision is None
                or decision.aviso is not None
                or decision.decision not in _AL_RESUMEN
                or decision.decidida_en > ranura  # va en el siguiente resumen
            ):
                continue
            observacion = r.entrada.oferta.observacion
            cadena = observacion.retailer_code
            if decision.decision is TipoDecision.YA_NO_RECOMENDADO:
                ya_no.append((cadena, observacion.brand, observacion.model))
            else:
                canal = _canal(r)
                if canal is None:
                    continue
                margen = (
                    canal.margen_ajustado
                    if canal.margen_ajustado is not None
                    else canal.margen_neto
                )
                margen_pct = (
                    canal.margen_ajustado_pct
                    if canal.margen_ajustado_pct is not None
                    else canal.margen_neto_pct
                )
                recomendables.append(
                    LineaResumen(
                        cadena=cadena,
                        marca=observacion.brand,
                        modelo=observacion.model,
                        margen=margen or Decimal("0.00"),
                        margen_pct=margen_pct or Decimal(0),
                        rendimiento_mensual=canal.rendimiento_mensual_pct or Decimal(0),
                        en_linea=observacion.purchase_mode is ModoCompra.ENVIO,
                    )
                )
            decisiones.append(decision)
        sin_distancia = tuple(
            sorted(
                {
                    n.tienda
                    for n in self._avisos.avisos_de_tienda(abiertos=True)
                    if n.tipo is TipoAvisoDeTienda.SIN_DISTANCIA and n.levantado_en <= ranura
                }
            )
        )
        if not (recomendables or ya_no or sin_distancia):
            return  # un resumen vacío no se manda (decisión de Jesús en G4, 2026-12-15)
        modelo = Resumen(
            hora=ranura.astimezone(self._zona).time().replace(tzinfo=None),
            recomendables=tuple(recomendables),
            ya_no_recomendadas=tuple(ya_no),
            sin_distancia=sin_distancia,
        )
        id_ = self._nuevo_id()
        cuerpo = mensaje_resumen(modelo, url_tablero=self._url, desarrollo=self._desarrollo)
        aviso = Aviso(id_, ClaseAviso.RESUMEN, ahora, cuerpo=cuerpo, ranura_resumen=ranura)
        self._avisos.guardar_aviso(aviso, [dataclasses.replace(d, aviso=id_) for d in decisiones])
        self._enviar_fuera_de_ventana(aviso, ahora, cuenta, solo_si_toca=False)

    # --- Paso 6: tiendas --------------------------------------------------------------

    def _tiendas(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        abiertos = {(n.tienda, n.tipo): n for n in self._avisos.avisos_de_tienda(abiertos=True)}
        sin_distancia: set[str] = set()
        tiendas = set(self._config.stores) | {t for t, _ in abiertos}
        for r in self._avisos.vigentes_para_avisos(ahora):
            observacion = r.entrada.oferta.observacion
            tienda = observacion.store_code
            if tienda is None:
                continue
            tiendas.add(tienda)
            if observacion.purchase_mode in _CON_VIAJE and self._sucursales.get(tienda) is None:
                sin_distancia.add(tienda)
        for tienda in sorted(tiendas):
            self._precios_distintos(tienda, abiertos, ahora, cuenta)
        for tienda in sorted(sin_distancia):
            if (tienda, TipoAvisoDeTienda.SIN_DISTANCIA) not in abiertos:
                self._avisos.guardar_aviso_de_tienda(
                    AvisoDeTienda(tienda, TipoAvisoDeTienda.SIN_DISTANCIA, ahora)
                )
        for (tienda, tipo), abierto in abiertos.items():
            if tipo is TipoAvisoDeTienda.SIN_DISTANCIA and self._sucursales.get(tienda) is not None:
                self._avisos.guardar_aviso_de_tienda(
                    dataclasses.replace(abierto, limpiado_en=ahora)
                )

    def _precios_distintos(
        self,
        tienda: str,
        abiertos: Mapping[tuple[str, TipoAvisoDeTienda], AvisoDeTienda],
        ahora: dt.datetime,
        cuenta: _Cuenta,
    ) -> None:
        """C14 (a): se envía una vez cuando aparece y se limpia cuando deja de cumplirse
        (DEC-345 10)."""
        visitas = self._avisos.visitas(tienda, instante=ahora)
        abierto = abiertos.get((tienda, TipoAvisoDeTienda.PRECIOS_DISTINTOS))
        if precios_distintos(visitas, self._records, tienda):
            if abierto is not None:
                return
            distintas, ultimas = conteo_precios_distintos(visitas, self._records, tienda)
            id_ = self._nuevo_id()
            cuerpo = mensaje_tienda(
                AvisoTienda(tienda, distintas, ultimas), desarrollo=self._desarrollo
            )
            aviso = Aviso(id_, ClaseAviso.TIENDA, ahora, cuerpo=cuerpo)
            self._avisos.guardar_aviso(
                aviso,
                aviso_de_tienda=AvisoDeTienda(
                    tienda, TipoAvisoDeTienda.PRECIOS_DISTINTOS, ahora, aviso=id_
                ),
            )
            self._enviar_fuera_de_ventana(aviso, ahora, cuenta, solo_si_toca=False)
        elif abierto is not None:
            self._avisos.guardar_aviso_de_tienda(dataclasses.replace(abierto, limpiado_en=ahora))

    # --- Paso 7: avisos operativos 🛑 (parte A, T65) ----------------------------------------

    def _avisos_operativos(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        """Cada aviso pendiente de TAB-24 levantado hasta ``ahora`` se vuelve un mensaje
        ``OPERATIVO`` con su mismo ``id``: si una vuelta se cae entre guardar el mensaje y
        marcar el aviso, la siguiente encuentra el mensaje y solo lo marca (no lo duplica)."""
        if self._operativos is None:
            return
        for pendiente in self._operativos.avisos(pendientes=True):
            if pendiente.levantado_en > ahora:
                continue
            if self._avisos.leer_aviso(pendiente.id) is not None:
                self._operativos.marcar_aviso(pendiente.id, pendiente.id)
                continue
            cuerpo = mensaje_operativo(
                self._texto_operativo(pendiente), url_tablero=self._url, desarrollo=self._desarrollo
            )
            aviso = Aviso(pendiente.id, ClaseAviso.OPERATIVO, ahora, cuerpo=cuerpo)
            self._avisos.guardar_aviso(aviso)
            self._operativos.marcar_aviso(pendiente.id, pendiente.id)
            self._enviar_fuera_de_ventana(aviso, ahora, cuenta, solo_si_toca=False)

    def _texto_operativo(self, aviso: AvisoAdquisicion) -> AvisoOperativo:
        hasta = None
        if aviso.hasta is not None:
            hasta = Momento.desde(aviso.hasta, self._zona, aviso.hasta).texto
        acquisition = self._config.acquisition
        return AvisoOperativo(
            clase=aviso.clase.value,
            comercio=aviso.comercio,
            bloqueadas=aviso.bloqueadas,
            total=aviso.total,
            hasta=hasta,
            silencio_min=None if acquisition is None else acquisition.worker_silence_minutes,
            motivo=aviso.motivo,
        )

    # --- Paso 8: búsquedas 🔎 y 🛑 (parte D, T73) -------------------------------------------

    def _avisos_busqueda(self, ahora: dt.datetime, cuenta: _Cuenta) -> None:
        """Cada aviso de búsqueda pendiente se vuelve un mensaje ``OPERATIVO`` con un ``id``
        fijo: si una vuelta se cae entre guardar el mensaje y marcar TAB-30, la siguiente lo
        encuentra y solo marca (no lo duplica)."""
        if self._busquedas is None:
            return
        for pendiente in self._busquedas.avisos_pendientes():
            busqueda = pendiente.busqueda
            if busqueda.terminada_en is not None and busqueda.terminada_en > ahora:
                continue
            id_ = id_aviso_busqueda(busqueda.numero, pendiente.tipo)
            if self._avisos.leer_aviso(id_) is not None:
                self._busquedas.marcar_aviso(busqueda.numero, pendiente.tipo, ahora)
                continue
            cuerpo = self._cuerpo_busqueda(pendiente)
            aviso = Aviso(id_, ClaseAviso.OPERATIVO, ahora, cuerpo=cuerpo)
            self._avisos.guardar_aviso(aviso)
            self._busquedas.marcar_aviso(busqueda.numero, pendiente.tipo, ahora)
            self._enviar_fuera_de_ventana(aviso, ahora, cuenta, solo_si_toca=False)

    def _cuerpo_busqueda(self, pendiente: AvisoBusqueda) -> str:
        busqueda = pendiente.busqueda
        if pendiente.tipo is TipoAvisoBusqueda.TARDE:
            faltan = [
                c
                for c, e in sorted((busqueda.comercios or {}).items())
                if e is EstadoComercio.PENDIENTE
            ]
            return mensaje_busqueda_tarde(
                busqueda.numero, faltan, url_tablero=self._url, desarrollo=self._desarrollo
            )
        o = pendiente.recomendada
        recomendada = None
        if o is not None:
            recomendada = RecomendadaBusqueda(
                cadena=o.cadena,
                sucursal=o.sucursal,
                total=o.total,
                disponibilidad=EstadoDisponibilidad(o.disponibilidad),
                ahorro=o.ahorro,
                viaje=o.viaje,
                entrega=o.entrega,
            )
        sin_opciones = None if busqueda.resultado is None else busqueda.resultado.texto
        modelo = AvisoBusquedaLista(busqueda.numero, busqueda.items, recomendada, sin_opciones)
        return mensaje_busqueda_lista(modelo, url_tablero=self._url, desarrollo=self._desarrollo)

    # --- Re-consulta antes de salir (CTR-22) --------------------------------------------

    def reconsultar(self, tienda: str, ahora: dt.datetime) -> tuple[ReConsultaGuardada, ...]:
        """``oip viaje reconsultar --tienda``: re-consulta cada publicación vigente de esa tienda
        con viaje ``IR`` y guarda el resultado (TAB-18; C8). El siguiente ``tick`` recalcula la
        confianza y marca "no se pudo confirmar" si falló."""
        _exigir_instante(ahora, "ahora")
        vigentes = {r.id: r for r in self._avisos.vigentes_para_avisos(ahora)}
        guardadas = []
        for estado in self._avisos.estados_de_viaje():
            r = vigentes.get(estado.evaluacion)
            if (
                estado.tienda != tienda
                or estado.recomendacion is not Recomendacion.IR
                or r is None
                or r.id_publicacion is None
            ):
                continue
            resultado = self._reconsulta.consultar(tienda, r.id_publicacion)
            guardada = ReConsultaGuardada(
                id=self._nuevo_id(),
                tienda=tienda,
                publicacion=r.id_publicacion,
                consultada_en=ahora,
                ok=resultado.ok,
                estado=resultado.estado if resultado.ok else None,
                cantidad=resultado.cantidad if resultado.ok else None,
                codigo_error=None if resultado.ok else resultado.codigo,
            )
            self._avisos.guardar_reconsulta(guardada)
            guardadas.append(guardada)
        return tuple(guardadas)
