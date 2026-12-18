"""Ensamblador: servicio de evaluación de la parte B (CMP-21; design.md §2, §3, §5, CTR-06).

Une el repositorio (CMP-20) con el motor puro (CMP-17):

- **Contexto "a un instante"** (design.md §3 y §5): ``armar_contexto`` lee del repositorio lo
  que se sabía al ``instante`` y nada posterior: las observaciones del producto con
  ``observed_at ≤ instante`` en la ventana del contexto (los días del precio habitual más
  el límite del episodio, PAR-08: 60 + 30 = 90 días; DEC-264), las fichas de Amazon de la
  ventana del mínimo de Amazon (PAR-08, 60 días), y las capturas (comparables, estimados,
  MSRP y demanda local) con ``captured_at ≤ instante`` (DEC-271). Las ventanas salen de la
  configuración de la evaluación, no del código.
- **Oferta completa** (DEC-290): la oferta leída del repositorio trae solo lo que guardan sus
  columnas (TAB-05 a TAB-07, sin ``brand``, ``model`` ni ``gtin``); ``armar_contexto`` los
  completa desde su producto (TAB-03 y sus identificadores), así que la primera evaluación
  de una carga, las pendientes de DEC-284 y, por su ``input_snapshot``, la reevaluación
  aplican las listas de PAR-05 por marca o producto. ``content`` sigue sin columna.
- **Evaluar y guardar:** ``evaluar_observacion`` arma el contexto, llama a
  ``motor.evaluar`` y guarda el registro (TAB-10 y TAB-11) con su ``config_version_id``, las
  versiones de las RN (PAR-01) y su ``input_snapshot`` (CTR-06), en una transacción.
- **Después de una carga:** ``evaluar_carga`` evalúa, en el orden del archivo, cada
  observación nueva de un origen de compra; una ficha de Amazon no se evalúa como oferta
  (DEC-203).
- **Reevaluación** (REQ §3.2.5; CMP-18, T22): ``reevaluar_carga`` corre después de
  ``evaluar_carga``. Primero evalúa las observaciones de un origen de compra guardadas **sin
  evaluación** (DEC-284: las que dejó una carga cuya evaluación falló a la mitad; volver a
  cargar el archivo no las evalúa porque son duplicados). Después, por cada una de esas
  pendientes (DEC-291) y por cada observación nueva de la carga (también la ficha de Amazon),
  en el orden del archivo,
  ``reevaluar_por_observacion`` reevalúa las oportunidades abiertas del producto cuyas
  referencias de precio cambió: la oferta sale exacta del ``input_snapshot`` de la
  evaluación anterior (DEC-265) y todo lo demás del repositorio al ``instante`` (design.md
  §10 punto 5 y Pendiente 6).
- **Registro que no cabe** (DEC-317; amplía DEC-304): si un valor del registro de una
  evaluación o de sus canales (TAB-10 y TAB-11; por ejemplo ``evaluation_channel.net_margin``)
  no cabe en su columna, el repositorio levanta ``ValorNoCabe`` **antes** de escribir, así
  que no queda nada a medias. Con ``al_no_caber`` (quien carga, CMP-08):

  - ``evaluar_carga`` decide **antes de guardar** qué ofertas de la carga no caben
    (``comprobar_evaluacion``) y avisa con su id; quien carga rechaza su renglón y deja la
    observación marcada (DEC-326), así que ya no entra en el contexto de las demás. Si hubo
    un rechazo, vuelve a evaluar las que quedan, hasta una vuelta sin rechazos, y guarda
    esa vuelta en el orden del archivo. Así ninguna evaluación guardada usa una observación
    rechazada, ni de un renglón anterior ni de uno posterior.
  - ``reevaluar_carga`` avisa también por una pendiente de DEC-284 que no cabe (sigue
    pendiente: no es un renglón de este archivo).
  - Una **reevaluación** que no cabe no se guarda y la oportunidad se queda como estaba; no
    se avisa ni se rechaza el renglón que la disparó (DEC-327: un renglón se rechaza solo si
    su propia evaluación no cabe).

  Sin ``al_no_caber``, el error sigue subiendo, como antes.
- **Recalcular** (RNF-3, CTR-06): ``recalcular`` deserializa el ``input_snapshot`` de una
  evaluación guardada, vuelve a evaluar y compara con el registro guardado. Un registro
  ``RECHAZADA_VALIDACION`` no tiene ``input_snapshot`` y no se recalcula (DEC-250).

No decide reglas de negocio, no lee el reloj (el ``instante`` lo pasa quien llama) y no usa
la red. Ningún mensaje lleva contenido de un renglón ni el alias de un cliente (DEC-181).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable, Iterator, Sequence
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from oip.catalogos import Canal, TipoRegistro
from oip.evaluacion import motor, reevaluacion
from oip.evaluacion._canonico import a_json
from oip.evaluacion._tipos import campos_dataclass
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionRegistrada,
    RegistroEvaluacion,
)
from oip.persistencia.repositorios import (
    Repositorio,
    ValorNoCabe,
    VersionConfiguracion,
    comprobar_evaluacion,
)
from oip.registros.ventas import dias_de_venta

__all__ = [
    "Diferencia",
    "ErrorEnsamblador",
    "EvaluacionNoEncontrada",
    "EvaluacionNoRecalculable",
    "ResultadoRecalculo",
    "armar_contexto",
    "dias_del_contexto",
    "evaluar_carga",
    "evaluar_observacion",
    "oferta_completa",
    "recalcular",
    "reevaluar_carga",
    "reevaluar_por_observacion",
]


class ErrorEnsamblador(Exception):
    """Error del servicio de evaluación. El mensaje lleva solo identificadores."""


class EvaluacionNoEncontrada(ErrorEnsamblador, LookupError):
    """No hay una evaluación guardada con ese id, o una observación guardada con ese id."""


class EvaluacionNoRecalculable(ErrorEnsamblador):
    """La evaluación no se recalcula: un ``RECHAZADA_VALIDACION`` no guarda
    ``input_snapshot`` (DEC-250)."""


@dataclasses.dataclass(frozen=True, slots=True)
class Diferencia:
    """Un campo del registro (nombre de TAB-10, o ``canales[<canal>].<campo>`` de TAB-11)
    cuyo valor guardado no es igual al recalculado; los valores, en el JSON canónico de
    CTR-06."""

    campo: str
    guardado: str
    recalculado: str


@dataclasses.dataclass(frozen=True, slots=True)
class ResultadoRecalculo:
    """Resultado de ``recalcular``: ``coincide`` si el registro recalculado es igual al
    guardado (RNF-3); si no, ``diferencias`` dice en qué campos, en orden de campo."""

    id_evaluacion: UUID
    coincide: bool
    diferencias: tuple[Diferencia, ...] = ()

    def a_json(self) -> dict[str, object]:
        """``{"evaluationId", "matches", "differences": [{"field", "stored",
        "recalculated"}]}``, listo para ``json.dumps``."""
        return {
            "evaluationId": str(self.id_evaluacion),
            "matches": self.coincide,
            "differences": [
                {"field": d.campo, "stored": d.guardado, "recalculated": d.recalculado}
                for d in self.diferencias
            ],
        }


# --- Contexto "a un instante" ---------------------------------------------------------------


def _exigir_instante(instante: object) -> dt.datetime:
    if not isinstance(instante, dt.datetime) or instante.utcoffset() is None:
        raise TypeError("instante: se esperaba una fecha y hora con desfase")
    return instante


def _exigir_version(version: object) -> VersionConfiguracion:
    if not isinstance(version, VersionConfiguracion):
        raise TypeError("version: se esperaba la VersionConfiguracion guardada")
    return version


def dias_del_contexto(version: VersionConfiguracion) -> int:
    """Días de historial del contexto (design.md §3; DEC-264): la ventana del precio
    habitual más el límite del episodio (PAR-08, ``usual_window_days`` +
    ``clearance_episode_max_days``; 60 + 30 = 90 en la configuración base)."""
    parametros = _exigir_version(version).configuracion.contenido.price_reference
    return parametros.usual_window_days + parametros.clearance_episode_max_days


def _desde(instante: dt.datetime, version: VersionConfiguracion) -> dt.datetime:
    """Inicio (00:00 en la zona de PAR-01) del primer día del contexto: el día evaluado
    menos ``dias_del_contexto`` días. Así entra el día completo más antiguo que puede pedir
    el precio habitual del primer día de un episodio (design.md §10.2)."""
    zona = ZoneInfo(version.configuracion.contenido.general.timezone)
    try:
        dia = instante.astimezone(zona).date() - dt.timedelta(days=dias_del_contexto(version))
        return dt.datetime.combine(dia, dt.time(0), tzinfo=zona).astimezone(dt.UTC)
    except OverflowError:
        return dt.datetime.min.replace(tzinfo=dt.UTC)


def armar_contexto(
    repositorio: Repositorio,
    id_observacion: UUID,
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_evaluacion: UUID,
    id_carga: UUID | None = None,
) -> ContextoEvaluacion:
    """El ``ContextoEvaluacion`` de la observación guardada ``id_observacion`` (la oferta) al
    ``instante``, con la configuración ``version`` (design.md §3 y §5). Nada posterior al
    ``instante`` entra. Levanta ``EvaluacionNoEncontrada`` si la observación no existe y
    ``TypeError`` si el ``instante`` no lleva desfase.

    - ``oferta``: la observación guardada con ``brand``, ``model`` y ``gtin`` de su producto
      (``_oferta_completa``, DEC-290).
    - ``historial``: las observaciones del producto que no son fichas de Amazon, sin la
      oferta, con ``observed_at`` entre el inicio del primer día del contexto
      (``dias_del_contexto``) y el ``instante``.
    - ``fichas_amazon``: las fichas de Amazon del producto en la **misma** ventana. Cubre los
      60 días del mínimo de Amazon (PAR-08) y no deja fuera el botón de compra de los días
      que el precio habitual cuenta (design.md §10.1; lectura de T21).
    - Capturas con ``captured_at ≤ instante`` (DEC-271): comparables, estimados y MSRP del
      producto, y la demanda local de todas las categorías. Cuál vale (la más reciente por
      ``date``, el estado, la zona) lo decide el motor.
    """
    _exigir_instante(instante)
    _exigir_version(version)
    oferta = repositorio.leer_observacion(id_observacion)
    if oferta is None or oferta.id_producto is None:
        raise EvaluacionNoEncontrada(f"observación {id_observacion}: no está guardada")
    oferta = _oferta_completa(repositorio, oferta)
    return _contexto_de_la_oferta(
        repositorio, oferta, instante, version, id_evaluacion=id_evaluacion, id_carga=id_carga
    )


def _oferta_completa(
    repositorio: Repositorio, oferta: ObservacionRegistrada
) -> ObservacionRegistrada:
    """La oferta leída de las columnas con ``brand``, ``model`` y ``gtin`` de su producto
    (DEC-290): la marca y el modelo, de TAB-03 (no de la publicación); el GTIN, de su
    identificador ``gtin`` (GTIN-14, design.md §10 punto 7). Un producto sin marca, modelo o
    GTIN deja ese campo ausente (``None``; vacío = ausente). Si el producto tiene más de un
    GTIN, ``gtin`` es el menor, para que la oferta no dependa del orden de lectura (RNF-3), y
    ``gtins_producto`` lleva todos, en orden y sin repetidos, para que las listas de PAR-05
    por producto se comparen contra cualquiera de ellos (DEC-297). ``content`` sigue sin
    columna (ausente)."""
    id_producto = oferta.id_producto
    if id_producto is None:
        raise ValueError("oferta: una oferta guardada lleva su producto")
    producto = repositorio.leer_producto(id_producto)
    if producto is None:
        raise EvaluacionNoEncontrada(f"producto {id_producto}: no está guardado")
    identificadores = repositorio.identificadores_del_producto(id_producto)
    gtins = tuple(sorted({i.valor for i in identificadores if i.clase == "gtin"}))
    observacion = oferta.observacion.model_copy(
        update={
            "brand": producto.marca,
            "model": producto.modelo,
            "gtin": gtins[0] if gtins else None,
        }
    )
    return dataclasses.replace(oferta, observacion=observacion, gtins_producto=gtins)


def oferta_completa(
    repositorio: Repositorio, observacion: ObservacionRegistrada
) -> ObservacionRegistrada:
    """La observación guardada con ``brand``, ``model`` y ``gtin`` de su producto (DEC-290),
    como ``_oferta_completa``. La usa la búsqueda por artículo (T73) para comparar por GTIN o
    modelo lo leído de la base. Una observación sin producto vuelve igual."""
    if observacion.id_producto is None:
        return observacion
    return _oferta_completa(repositorio, observacion)


def _contexto_de_la_oferta(
    repositorio: Repositorio,
    oferta: ObservacionRegistrada,
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_evaluacion: UUID,
    id_carga: UUID | None,
) -> ContextoEvaluacion:
    """``armar_contexto`` con la oferta ya leída: la de la base o, en una reevaluación, la del
    ``input_snapshot`` de la evaluación anterior (DEC-265). El historial y las fichas son los
    del repositorio al ``instante``, sin la oferta."""
    id_producto = oferta.id_producto
    if oferta.id is None or id_producto is None:
        raise ValueError("oferta: una oferta guardada lleva su id y su producto")
    guardadas = repositorio.observaciones_del_producto(
        id_producto, instante=instante, desde=_desde(instante, version)
    )
    historial: list[ObservacionRegistrada] = []
    fichas: list[ObservacionRegistrada] = []
    for registrada in guardadas:
        if registrada.id == oferta.id:
            continue
        (fichas if registrada.observacion.es_ficha_amazon else historial).append(registrada)

    def capturas(tipo: TipoRegistro, *, del_producto: bool = True) -> tuple[Any, ...]:
        guardadas_ = repositorio.capturas(
            tipo, instante=instante, id_producto=id_producto if del_producto else None
        )
        return tuple(g.captura for g in guardadas_)

    vendido, dias_locales = _resultados_reales(repositorio, oferta, instante, version)

    return ContextoEvaluacion(
        id_evaluacion=id_evaluacion,
        instante=instante,
        configuracion=version.configuracion,
        id_version_configuracion=version.id,
        oferta=oferta,
        historial=tuple(historial),
        fichas_amazon=tuple(fichas),
        comparables=capturas(TipoRegistro.LOCAL_COMPARABLE),
        estimados=capturas(TipoRegistro.LOCAL_ESTIMATE),
        msrp=capturas(TipoRegistro.MSRP),
        demanda_local=capturas(TipoRegistro.LOCAL_DEMAND, del_producto=False),
        id_carga=id_carga,
        producto_vendido=vendido,
        dias_ventas_locales=dias_locales,
    )


def _resultados_reales(
    repositorio: Repositorio,
    oferta: ObservacionRegistrada,
    instante: dt.datetime,
    version: VersionConfiguracion,
) -> tuple[bool, tuple[int, ...]]:
    """Resultados reales (``opportunity_outcome``, T52) con ``captured_at ≤ instante`` y
    ``sold_on`` ≤ el día local del ``instante`` (zona de PAR-01): si el producto ya se vendió
    (por cualquier canal) y los días de venta de las ventas locales de su categoría, en
    orden. Sin resultados reales: ``(False, ())``."""
    zona = ZoneInfo(version.configuracion.contenido.general.timezone)
    hoy = instante.astimezone(zona).date()
    categoria = oferta.observacion.category
    vendido = False
    ventas: list[tuple[dt.date, UUID, int]] = []
    for guardada in repositorio.capturas(TipoRegistro.ACTUAL_RESULT, instante=instante):
        resultado = guardada.captura
        if resultado.sold_on > hoy:
            continue
        evaluacion = repositorio.leer_evaluacion(resultado.evaluation_id)
        if not isinstance(evaluacion, RegistroEvaluacion) or evaluacion.id_producto is None:
            continue
        if evaluacion.id_producto == oferta.id_producto:
            vendido = True
        if resultado.channel is not Canal.LOCAL:
            continue
        if evaluacion.entrada.oferta.observacion.category is categoria:
            ventas.append((resultado.sold_on, guardada.id, dias_de_venta(resultado)))
    # Orden de sold_on y después id (design.md §11): la tupla queda en el input_snapshot.
    return vendido, tuple(d for _, _, d in sorted(ventas, key=lambda v: (v[0], v[1])))


# --- Evaluar y guardar ----------------------------------------------------------------------

#: Tablas del registro de una evaluación (TAB-10 y TAB-11): un valor que no cabe en una de
#: ellas es un rechazo controlado de su renglón (DEC-317).
_TABLAS_DEL_REGISTRO = frozenset({"evaluation", "evaluation_channel"})


def _guardar(
    repositorio: Repositorio,
    registro: RegistroEvaluacion,
    origen: UUID,
    al_no_caber: Callable[[UUID], None] | None,
) -> bool:
    """Guarda el registro (una transacción). Si no cabe en TAB-10 o TAB-11 (DEC-317) y hay
    ``al_no_caber``, no guarda nada, lo llama con ``origen`` y devuelve ``False``; si no,
    el error sigue subiendo."""
    try:
        repositorio.guardar_evaluacion(registro)
    except ValorNoCabe as error:
        if al_no_caber is None or error.tabla not in _TABLAS_DEL_REGISTRO:
            raise
        al_no_caber(origen)
        return False
    return True


def _no_cabe(registro: RegistroEvaluacion) -> bool:
    """``True`` si un valor del registro no cabe en TAB-10 o TAB-11 (DEC-317), sin escribir
    nada. Otro error sigue subiendo."""
    try:
        comprobar_evaluacion(registro)
    except ValorNoCabe as error:
        if error.tabla not in _TABLAS_DEL_REGISTRO:
            raise
        return True
    return False


def _registro_de(
    repositorio: Repositorio,
    id_observacion: UUID,
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_carga: UUID | None,
    nuevo_id: Callable[[], UUID],
) -> RegistroEvaluacion:
    """El registro del motor para la observación guardada, sin guardarlo."""
    contexto = armar_contexto(
        repositorio,
        id_observacion,
        instante,
        version,
        id_evaluacion=nuevo_id(),
        id_carga=id_carga,
    )
    return motor.evaluar(contexto)


def evaluar_observacion(
    repositorio: Repositorio,
    id_observacion: UUID,
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_carga: UUID | None = None,
    nuevo_id: Callable[[], UUID] = uuid4,
) -> RegistroEvaluacion:
    """Evalúa la observación guardada ``id_observacion`` al ``instante`` y guarda su registro
    (TAB-10 y TAB-11) en una transacción; devuelve el registro guardado. ``nuevo_id`` da el
    id de la evaluación."""
    registro = _registro_de(
        repositorio, id_observacion, instante, version, id_carga=id_carga, nuevo_id=nuevo_id
    )
    repositorio.guardar_evaluacion(registro)
    return registro


def evaluar_carga(
    repositorio: Repositorio,
    ids_observaciones: Sequence[UUID],
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_carga: UUID | None = None,
    nuevo_id: Callable[[], UUID] = uuid4,
    al_no_caber: Callable[[UUID], None] | None = None,
) -> tuple[RegistroEvaluacion, ...]:
    """Evalúa, en el orden dado (el del archivo), cada observación nueva de una carga que
    sea de un origen de compra, y guarda cada registro. Una ficha de Amazon no se evalúa
    como oferta (DEC-203). Devuelve los registros guardados, en el mismo orden. Sin
    ``al_no_caber``, cada registro se guarda en cuanto se evalúa y un error sigue subiendo.

    Con ``al_no_caber`` (DEC-317, DEC-326), los registros se guardan cuando ya se sabe qué
    ofertas de la carga no caben: se evalúan todas, en orden; de una que no cabe se avisa
    una vez con su id (quien carga rechaza su renglón y la deja marcada, así que sale del
    contexto de las demás) y no se guarda. Como quitarla puede cambiar el registro de otra
    oferta ya evaluada, si hubo un rechazo se vuelven a evaluar las que quedan, hasta una
    vuelta sin rechazos; se guardan los registros de esa vuelta. Así ninguna evaluación
    guardada usa una observación rechazada, aunque su renglón vaya antes en el archivo. Sin
    rechazos, el motor corre una vez por oferta, como sin ``al_no_caber``. Si una evaluación
    falla a la mitad (DEC-284), antes de que suba el error se guardan los registros de esa
    vuelta ya evaluados después del último rechazo, y las demás ofertas quedan sin
    evaluación."""
    _exigir_instante(instante)
    _exigir_version(version)
    if al_no_caber is None:
        registros: list[RegistroEvaluacion] = []
        for id_observacion in _ofertas(repositorio, ids_observaciones):
            registro = _registro_de(
                repositorio, id_observacion, instante, version, id_carga=id_carga, nuevo_id=nuevo_id
            )
            repositorio.guardar_evaluacion(registro)
            registros.append(registro)
        return tuple(registros)
    no_caben: set[UUID] = set()
    while True:
        vuelta: list[RegistroEvaluacion] = []
        hubo_rechazo = False
        try:
            for id_observacion in _ofertas(repositorio, ids_observaciones):
                if id_observacion in no_caben:
                    continue
                registro = _registro_de(
                    repositorio,
                    id_observacion,
                    instante,
                    version,
                    id_carga=id_carga,
                    nuevo_id=nuevo_id,
                )
                if _no_cabe(registro):
                    al_no_caber(id_observacion)
                    no_caben.add(id_observacion)
                    hubo_rechazo = True
                    vuelta.clear()  # pudieron usar la observación ya rechazada (DEC-326)
                    continue
                vuelta.append(registro)
        except Exception:
            # DEC-284: lo evaluado hasta la falla se guarda, como sin al_no_caber.
            for registro in vuelta:
                repositorio.guardar_evaluacion(registro)
            raise
        if not hubo_rechazo:
            for registro in vuelta:
                repositorio.guardar_evaluacion(registro)
            return tuple(vuelta)


def _ofertas(repositorio: Repositorio, ids_observaciones: Sequence[UUID]) -> Iterator[UUID]:
    """Las observaciones de ``ids_observaciones`` que son de un origen de compra, en orden;
    una ficha de Amazon no se evalúa como oferta (DEC-203: solo dispara reevaluaciones).
    Levanta ``EvaluacionNoEncontrada`` al llegar a una que no está guardada."""
    for id_observacion in ids_observaciones:
        registrada = repositorio.leer_observacion(id_observacion)
        if registrada is None:
            raise EvaluacionNoEncontrada(f"observación {id_observacion}: no está guardada")
        if not registrada.observacion.es_ficha_amazon:
            yield id_observacion


# --- Reevaluación (REQ §3.2.5; CMP-18) -----------------------------------------------------


def reevaluar_por_observacion(
    repositorio: Repositorio,
    id_observacion: UUID,
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_carga: UUID | None = None,
    nuevo_id: Callable[[], UUID] = uuid4,
    omitir_si_no_cabe: bool = False,
) -> tuple[RegistroEvaluacion, ...]:
    """Reevalúa las oportunidades abiertas del producto de la observación guardada
    ``id_observacion`` (también una ficha de Amazon) cuyas referencias de precio cambió, al
    ``instante`` y con la configuración ``version`` (REQ §3.2.5; design.md §10 punto 5).

    Por cada oportunidad abierta (TAB-12 al ``instante``) de otra publicación del producto
    que no usó ya la observación (``reevaluacion.oportunidades_a_reevaluar``), en orden de
    publicación: arma el contexto de ahora con la oferta exacta del ``input_snapshot`` de la
    evaluación anterior (DEC-265) y, si alguna referencia cambió con y sin la observación,
    guarda la reevaluación (evaluación anterior, referencias cambiadas y
    ``no_longer_recommended``). ``nuevo_id`` solo se llama para una reevaluación que se
    guarda. Devuelve las reevaluaciones guardadas. Con ``omitir_si_no_cabe``, una
    reevaluación que no cabe en la base (DEC-317) no se guarda: esa oportunidad se queda como
    estaba y se sigue con las demás, sin aviso; la observación que la disparó no se rechaza
    (DEC-327). Sin él, el error sigue subiendo."""
    _exigir_instante(instante)
    _exigir_version(version)
    if type(omitir_si_no_cabe) is not bool:
        raise TypeError("omitir_si_no_cabe: se esperaba un bool")
    nueva = repositorio.leer_observacion(id_observacion)
    if nueva is None or nueva.id_producto is None:
        raise EvaluacionNoEncontrada(f"observación {id_observacion}: no está guardada")
    abiertas = repositorio.oportunidades_abiertas(instante=instante, id_producto=nueva.id_producto)
    registros: list[RegistroEvaluacion] = []
    for anterior in reevaluacion.oportunidades_a_reevaluar(abiertas, nueva):
        contexto = _contexto_de_la_oferta(
            repositorio,
            anterior.entrada.oferta,
            instante,
            version,
            # Provisional: solo sirve para comparar referencias; la reevaluación lleva uno nuevo.
            id_evaluacion=anterior.id,
            id_carga=id_carga,
        )
        cambiadas = reevaluacion.referencias_cambiadas(contexto, id_observacion)
        if not cambiadas:
            continue
        contexto = dataclasses.replace(contexto, id_evaluacion=nuevo_id())
        registro = reevaluacion.reevaluar(anterior, contexto, cambiadas)
        try:
            repositorio.guardar_evaluacion(registro)
        except ValorNoCabe as error:
            if not omitir_si_no_cabe or error.tabla not in _TABLAS_DEL_REGISTRO:
                raise
            continue  # DEC-327: la oportunidad se queda como estaba.
        registros.append(registro)
    return tuple(registros)


def reevaluar_carga(
    repositorio: Repositorio,
    ids_observaciones: Sequence[UUID],
    instante: dt.datetime,
    version: VersionConfiguracion,
    *,
    id_carga: UUID | None = None,
    nuevo_id: Callable[[], UUID] = uuid4,
    al_no_caber: Callable[[UUID], None] | None = None,
) -> tuple[RegistroEvaluacion, ...]:
    """La reevaluación después de una carga (design.md §2; REQ §3.2.5), al ``instante``:

    1. **DEC-284:** evalúa, en orden de ``observed_at`` e id, cada observación de un origen de
       compra guardada hasta el ``instante`` que no tiene ninguna evaluación
       (``observaciones_sin_evaluacion``). Una observación ya evaluada no se vuelve a evaluar
       por esta vía.
    2. Por cada pendiente del paso 1, en el mismo orden, y después por cada observación de
       ``ids_observaciones`` (las nuevas de la carga, también las fichas de Amazon), en el
       orden dado, ``reevaluar_por_observacion``: una pendiente que cambia una referencia
       dispara la reevaluación como cualquier observación nueva (DEC-291; REQ §3.1 punto 10).

    Devuelve los registros guardados, en ese orden. Una evaluación que falla detiene la
    reevaluación (DEC-284 no aísla cada evaluación), salvo un registro que no cabe en la base
    con ``al_no_caber`` (DEC-317): una pendiente que no cabe no se guarda, se avisa con su id
    y se sigue; sigue sin evaluación (la intenta la carga siguiente; limitación del Inc. 1,
    design.md) y no dispara reevaluaciones en el paso 2. Una reevaluación del paso 2 que no
    cabe no se guarda ni se avisa: la oportunidad se queda como estaba (DEC-327). Una
    observación rechazada al evaluar no es pendiente (DEC-326: el repositorio no la
    devuelve)."""
    _exigir_instante(instante)
    _exigir_version(version)
    registros: list[RegistroEvaluacion] = []
    pendientes: list[UUID] = []
    for pendiente in repositorio.observaciones_sin_evaluacion(instante=instante):
        if pendiente.id is None or pendiente.observacion.es_ficha_amazon:
            continue  # DEC-203: una ficha de Amazon no se evalúa como oferta.
        registro = _registro_de(
            repositorio, pendiente.id, instante, version, id_carga=id_carga, nuevo_id=nuevo_id
        )
        if not _guardar(repositorio, registro, pendiente.id, al_no_caber):
            continue  # DEC-317: sigue pendiente.
        registros.append(registro)
        pendientes.append(pendiente.id)
    for id_observacion in (*pendientes, *ids_observaciones):
        registros.extend(
            reevaluar_por_observacion(
                repositorio,
                id_observacion,
                instante,
                version,
                id_carga=id_carga,
                nuevo_id=nuevo_id,
                omitir_si_no_cabe=al_no_caber is not None,
            )
        )
    return tuple(registros)


# --- Recalcular (RNF-3) ---------------------------------------------------------------------


def recalcular(repositorio: Repositorio, id_evaluacion: UUID) -> ResultadoRecalculo:
    """Recalcula la evaluación guardada ``id_evaluacion`` desde su ``input_snapshot`` (que
    trae el contenido completo de la versión de configuración que cita, ``config_version_id``)
    y la compara con el registro guardado (RNF-3, CTR-06). En una reevaluación,
    ``no_longer_recommended`` se recalcula contra la evaluación anterior guardada (CMP-18;
    T22). No escribe nada. Levanta
    ``EvaluacionNoEncontrada`` si no existe y ``EvaluacionNoRecalculable`` si es un
    ``RECHAZADA_VALIDACION`` (DEC-250).

    La comparación es por valor (``Decimal("99.45")`` es igual a ``Decimal("99.4500")``, que
    es como vuelve de una columna ``numeric(14,4)``); las diferencias se muestran en el JSON
    canónico de cada campo.
    """
    if not isinstance(id_evaluacion, UUID):
        raise TypeError("id_evaluacion: se esperaba un UUID")
    guardado = repositorio.leer_evaluacion(id_evaluacion)
    if guardado is None:
        raise EvaluacionNoEncontrada(f"evaluación {id_evaluacion}: no está guardada")
    if not isinstance(guardado, RegistroEvaluacion):
        raise EvaluacionNoRecalculable(
            f"evaluación {id_evaluacion}: RECHAZADA_VALIDACION no se recalcula (DEC-250)"
        )
    recalculado = motor.evaluar(guardado.entrada)
    if guardado.id_evaluacion_anterior is not None:
        # "Ya no recomendado" no sale del motor: compara con la evaluación anterior (CMP-18).
        anterior = repositorio.leer_evaluacion(guardado.id_evaluacion_anterior)
        if isinstance(anterior, RegistroEvaluacion):
            recalculado = dataclasses.replace(
                recalculado,
                ya_no_recomendado=reevaluacion.ya_no_recomendado(anterior, recalculado),
            )
    diferencias = tuple(_diferencias(guardado, recalculado))
    return ResultadoRecalculo(id_evaluacion, not diferencias, diferencias)


#: Campo de ``RegistroEvaluacion`` → columna de TAB-10 (contexto.py, design.md §4).
_COLUMNAS_TAB10: dict[str, str] = {
    "id": "id",
    "evaluado_en": "evaluated_at",
    "id_observacion_oferta": "offer_observation_id",
    "id_publicacion": "listing_id",
    "id_producto": "product_id",
    "id_version_configuracion": "config_version_id",
    "versiones_rn": "rn_versions",
    "resultado": "result",
    "motivo_principal": "main_reason",
    "motivos": "reasons",
    "motivo_rechazo": "rejection_reason",
    "marcas": "marks",
    "calidad_precio": "price_quality",
    "confianza": "confidence",
    "identificacion": "identification",
    "referencias": "references",
    "descuento_anunciado": "advertised_discount",
    "descuento_real": "real_discount",
    "costo_compra": "purchase_cost",
    "canal_elegido": "chosen_channel",
    "nivel_aviso": "alert_level",
    "canal_aviso": "alert_channel",
    "observaciones_usadas": "observations_used",
    "entrada": "input_snapshot",
    "id_evaluacion_anterior": "previous_evaluation_id",
    "referencias_cambiadas": "changed_references",
    "ya_no_recomendado": "no_longer_recommended",
    "id_carga": "load_run_id",
}

#: Campo de ``EvaluacionCanal`` → columna de TAB-11.
_COLUMNAS_TAB11: dict[str, str] = {
    "canal": "channel",
    "estado": "state",
    "causas_cerrado": "closed_causes",
    "causas_por_revisar": "review_causes",
    "precio_venta": "sale_price",
    "costo_venta": "selling_cost",
    "margen_neto": "net_margin",
    "margen_neto_pct": "net_margin_pct",
    "costo_devoluciones": "returns_cost",
    "castigo": "drop_penalty",
    "margen_ajustado": "adjusted_margin",
    "margen_ajustado_pct": "adjusted_margin_pct",
    "unidades": "units",
    "dias_para_recuperar": "days_to_recover",
    "rendimiento_mensual_pct": "monthly_yield_pct",
    "nivel": "level",
    "nivel_calculado": "calculated_level",
    "ganancia_total": "total_profit",
    "marcas": "marks",
}


def _texto(valor: Any, tipo: Any) -> str:
    return a_json(valor, tipo)


def _diferencias(guardado: RegistroEvaluacion, recalculado: RegistroEvaluacion) -> list[Diferencia]:
    salida: list[Diferencia] = []
    for nombre, tipo in campos_dataclass(RegistroEvaluacion):
        antes, ahora = getattr(guardado, nombre), getattr(recalculado, nombre)
        if nombre == "canales":
            salida.extend(_diferencias_canales(antes, ahora))
        elif antes != ahora:
            columna = _COLUMNAS_TAB10[nombre]
            salida.append(Diferencia(columna, _texto(antes, tipo), _texto(ahora, tipo)))
    return salida


def _diferencias_canales(
    antes: tuple[EvaluacionCanal, ...], ahora: tuple[EvaluacionCanal, ...]
) -> list[Diferencia]:
    salida: list[Diferencia] = []
    por_canal_antes = {c.canal: c for c in antes}
    por_canal_ahora = {c.canal: c for c in ahora}
    for canal in sorted(por_canal_antes.keys() | por_canal_ahora.keys(), key=lambda c: c.value):
        uno, otro = por_canal_antes.get(canal), por_canal_ahora.get(canal)
        if uno is None or otro is None:
            salida.append(
                Diferencia(
                    f"canales[{canal.value}]",
                    "null" if uno is None else uno.a_json(),
                    "null" if otro is None else otro.a_json(),
                )
            )
            continue
        for nombre, tipo in campos_dataclass(EvaluacionCanal):
            a, b = getattr(uno, nombre), getattr(otro, nombre)
            if a != b:
                salida.append(
                    Diferencia(
                        f"canales[{canal.value}].{_COLUMNAS_TAB11[nombre]}",
                        _texto(a, tipo),
                        _texto(b, tipo),
                    )
                )
    return salida
