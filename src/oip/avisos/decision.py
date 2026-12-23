"""Decisión del aviso (CMP-49; RN-009 §4.3 y §4.4; S-16, S-17, S-33; design.md §6;
DEC-345 1, 17 y 18).

``decidir_aviso`` aplica la tabla de design.md §6 en su orden y devuelve la primera fila que
se cumple. El tipo de aviso de cada nivel sale de ``levels.thresholds.<NIVEL>.alert``
(PAR-13) y la regla de no repetir de ``alerts`` (PAR-15): nada fijo en el código.

Puro: el instante llega como parámetro ``ahora`` (con zona); sin reloj, sin I/O y sin red.
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from oip.catalogos import Canal, Confianza, EstadoDisponibilidad, ModoCompra, Nivel, Resultado
from oip.configuracion import Avisos, Configuracion, TipoAviso
from oip.viajes.rutas import Recomendacion

__all__ = [
    "AvisoPrevio",
    "ClaveAviso",
    "DecisionAviso",
    "OportunidadParaAviso",
    "SucursalAviso",
    "TipoDecision",
    "decidir_aviso",
]

_MICROSEGUNDO = timedelta(microseconds=1)
_MICROSEGUNDOS_POR_HORA = Decimal(3_600_000_000)
_CIEN = Decimal(100)
_ORDEN_NIVEL = {nivel: posicion for posicion, nivel in enumerate(Nivel)}  # 0 = el más alto
_CON_VIAJE = frozenset({ModoCompra.TIENDA, ModoCompra.RECOLECCION})
_CON_DISPONIBILIDAD_CONFIRMADA = frozenset({ModoCompra.ENVIO, ModoCompra.RECOLECCION})


class TipoDecision(StrEnum):
    """Decisiones de la tabla de design.md §6."""

    YA_NO_RECOMENDADO = "YA_NO_RECOMENDADO"
    SOLO_TABLERO = "SOLO_TABLERO"
    NO_AVISA_DISPONIBILIDAD = "NO_AVISA_DISPONIBILIDAD"
    EN_ESPERA = "EN_ESPERA"
    NO_IR = "NO_IR"
    REPETIDO = "REPETIDO"
    INMEDIATO = "INMEDIATO"
    RESUMEN = "RESUMEN"

    @property
    def es_final(self) -> bool:
        """``EN_ESPERA`` y ``NO_AVISA_DISPONIBILIDAD`` se vuelven a decidir en cada ``tick``
        mientras la evaluación siga vigente; las demás son finales para esa evaluación."""
        return self not in _NO_FINALES


_NO_FINALES = frozenset({TipoDecision.EN_ESPERA, TipoDecision.NO_AVISA_DISPONIBILIDAD})
_AGRUPAN = frozenset({TipoDecision.INMEDIATO, TipoDecision.RESUMEN})
_DESDE_VIAJE = {
    Recomendacion.EN_ESPERA: TipoDecision.EN_ESPERA,
    Recomendacion.NO_IR: TipoDecision.NO_IR,
}


def _exigir_instante(valor: object, nombre: str) -> None:
    if not isinstance(valor, datetime) or valor.tzinfo is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")


def _exigir_monto(valor: object, nombre: str) -> None:
    if isinstance(valor, float) or not isinstance(valor, Decimal):
        raise TypeError(f"{nombre} debe ser Decimal")


@dataclass(frozen=True)
class ClaveAviso:
    """ "La misma oferta" = producto + cadena (DEC-345 17)."""

    producto: Hashable
    cadena: str


@dataclass(frozen=True)
class OportunidadParaAviso:
    """La evaluación vigente de una publicación, con lo que la decisión necesita.

    - ``resultado`` y ``alert_level``: los de la evaluación (S-33, ya calculados por la parte B).
    - ``chosen_channel`` y ``canales`` (canal → nivel): para el cuerpo del aviso (T56); la
      decisión no los usa.
    - ``disponibilidad``: ``availability.state`` de la oferta.
    - ``precio``: ``price_observation.price`` de la oferta (regla de no repetir).
    - ``no_longer_recommended`` y ``anterior_con_aviso_entregado``: la reevaluación perdió el
      nivel y su evaluación anterior tuvo un aviso entregado (DEC-345 18).
    - ``viaje``: recomendación del viaje (solo tienda física y recoger en tienda).
    - ``tienda``, ``garita_km`` y ``confianza``: la sucursal, su cercanía a la garita (``None``
      sin distancia) y la confianza del viaje, para ordenar y mostrar las sucursales (C6).
    - ``nivel_avisado``: si la evaluación es la misma oferta vuelta a calcular con otros valores
      (DEC-362), el mejor nivel con que ya se avisó antes; ``None`` si no se avisó.
    """

    evaluacion: Hashable
    producto: Hashable
    cadena: str
    resultado: Resultado
    alert_level: Nivel | None
    purchase_mode: ModoCompra
    disponibilidad: EstadoDisponibilidad
    precio: Decimal
    chosen_channel: Canal | None = None
    canales: tuple[tuple[Canal, Nivel | None], ...] = ()
    no_longer_recommended: bool = False
    anterior_con_aviso_entregado: bool = False
    viaje: Recomendacion | None = None
    tienda: str | None = None
    garita_km: Decimal | None = None
    confianza: Confianza | None = None
    nivel_avisado: Nivel | None = None

    def __post_init__(self) -> None:
        if self.producto is None:
            raise ValueError("producto es obligatorio: la clave del aviso es producto + cadena")
        if not isinstance(self.cadena, str) or not self.cadena:
            raise ValueError("cadena es obligatoria: la clave del aviso es producto + cadena")
        _exigir_monto(self.precio, "precio")
        if self.garita_km is not None:
            _exigir_monto(self.garita_km, "garita_km")

    @property
    def clave(self) -> ClaveAviso:
        return ClaveAviso(self.producto, self.cadena)


@dataclass(frozen=True)
class AvisoPrevio:
    """El último aviso **entregado** de la clave: instante de entrega, nivel y precio."""

    instante: datetime
    nivel: Nivel
    precio: Decimal

    def __post_init__(self) -> None:
        _exigir_instante(self.instante, "instante")
        _exigir_monto(self.precio, "precio")


@dataclass(frozen=True)
class SucursalAviso:
    """Una sucursal del aviso, con su cercanía a la garita y la confianza del viaje."""

    tienda: str | None
    garita_km: Decimal | None
    confianza: Confianza | None


@dataclass(frozen=True)
class DecisionAviso:
    """La decisión de una oportunidad.

    Con ``INMEDIATO`` o ``RESUMEN``, ``oportunidades`` trae todas las de la clave que en ese
    momento tienen la misma decisión (un aviso por cadena, C6), en el orden de las
    sucursales: por ``garita_km`` (sin distancia al final), después el código de la tienda.
    Con las demás decisiones, solo la oportunidad decidida.
    """

    tipo: TipoDecision
    clave: ClaveAviso
    nivel: Nivel | None
    oportunidades: tuple[OportunidadParaAviso, ...]

    @property
    def sucursales(self) -> tuple[SucursalAviso, ...]:
        return tuple(SucursalAviso(o.tienda, o.garita_km, o.confianza) for o in self.oportunidades)

    @property
    def evaluaciones(self) -> tuple[Hashable, ...]:
        return tuple(o.evaluacion for o in self.oportunidades)


def _horas_desde(previo: AvisoPrevio, ahora: datetime) -> Decimal:
    edad = ahora - previo.instante
    if edad < timedelta(0):
        raise ValueError("el aviso previo es posterior a ahora")
    # timedelta.total_seconds() es float: se cuenta en microsegundos enteros.
    return Decimal(edad // _MICROSEGUNDO) / _MICROSEGUNDOS_POR_HORA


def _no_sube(nivel: Nivel, antes: Nivel) -> bool:
    return _ORDEN_NIVEL[nivel] >= _ORDEN_NIVEL[antes]


def _repetido(
    nivel: Nivel,
    precio: Decimal,
    previo: AvisoPrevio | None,
    ahora: datetime,
    alertas: Avisos,
) -> bool:
    """Fila 6: aviso entregado de la clave hace menos de ``no_repeat_hours``, sin subir de nivel
    y sin bajar el precio ``price_drop_pct`` o más (RN-009 §4.4). Sin redondear."""
    if previo is None or _horas_desde(previo, ahora) >= alertas.no_repeat_hours:
        return False
    if not _no_sube(nivel, previo.nivel):
        return False
    return precio > previo.precio * (1 - alertas.price_drop_pct / _CIEN)


def _tipo(
    oportunidad: OportunidadParaAviso,
    previo: AvisoPrevio | None,
    ahora: datetime,
    configuracion: Configuracion,
    alertas: Avisos,
) -> TipoDecision:
    """La tabla de design.md §6, en su orden."""
    o = oportunidad
    # 1. Reevaluación que perdió el nivel y cuya anterior tuvo aviso entregado (DEC-345 18).
    if o.no_longer_recommended and o.anterior_con_aviso_entregado:
        return TipoDecision.YA_NO_RECOMENDADO
    # 2. Sin nivel.
    if o.resultado is not Resultado.NIVEL_ASIGNADO or o.alert_level is None:
        return TipoDecision.SOLO_TABLERO
    alerta = configuracion.levels.thresholds[o.alert_level].alert
    # 3. Vigilar (PAR-13: ``alert: dashboard``).
    if alerta is TipoAviso.DASHBOARD:
        return TipoDecision.SOLO_TABLERO
    # 4. Envío o recoger en tienda sin "disponible confirmada" (DEC-345 1).
    if (
        o.purchase_mode in _CON_DISPONIBILIDAD_CONFIRMADA
        and o.disponibilidad is not EstadoDisponibilidad.IN_STOCK_CONFIRMED
    ):
        return TipoDecision.NO_AVISA_DISPONIBILIDAD
    # 5. Tienda física o recoger en tienda: solo con viaje recomendado (S-17).
    if o.purchase_mode in _CON_VIAJE:
        if o.viaje is None:
            raise ValueError(
                f"la oportunidad {o.evaluacion!r} es de {o.purchase_mode.value} y no trae la "
                "recomendación del viaje"
            )
        if o.viaje is not Recomendacion.IR:
            return _DESDE_VIAJE[o.viaje]
    # 6. No repetir (RN-009 §4.4). Volver a calcular la misma oferta con otros valores tampoco
    # la repite, pasen las horas que pasen, si no sube de nivel (DEC-362).
    if o.nivel_avisado is not None and _no_sube(o.alert_level, o.nivel_avisado):
        return TipoDecision.REPETIDO
    if _repetido(o.alert_level, o.precio, previo, ahora, alertas):
        return TipoDecision.REPETIDO
    # 7 y 8. Tipo de aviso del nivel (PAR-13).
    if alerta is TipoAviso.IMMEDIATE:
        return TipoDecision.INMEDIATO
    return TipoDecision.RESUMEN


def _orden_sucursal(o: OportunidadParaAviso) -> tuple[bool, Decimal, str]:
    return (o.garita_km is None, o.garita_km or Decimal(0), o.tienda or "")


def decidir_aviso(
    oportunidad: OportunidadParaAviso,
    previo: AvisoPrevio | None,
    configuracion: Configuracion,
    *,
    ahora: datetime,
    misma_clave: Iterable[OportunidadParaAviso] = (),
) -> DecisionAviso:
    """Decide el aviso de ``oportunidad`` a ``ahora``.

    ``previo`` es el último aviso entregado de su clave (producto + cadena), o ``None``.
    ``misma_clave`` son las demás oportunidades vigentes de la clave: si la decisión es
    ``INMEDIATO`` o ``RESUMEN``, las que en ese momento tienen la misma decisión van en el mismo
    aviso (C6). Levanta ``ValueError`` si la configuración no trae ``alerts`` (esquema "1"), si
    una oportunidad de ``misma_clave`` es de otra clave o si a una de tienda física o de recoger
    en tienda le falta la recomendación del viaje.
    """
    _exigir_instante(ahora, "ahora")
    alertas = configuracion.alerts
    if alertas is None:
        raise ValueError("la decisión del aviso necesita la sección alerts (schemaVersion 2)")
    tipo = _tipo(oportunidad, previo, ahora, configuracion, alertas)
    incluidas = [oportunidad]
    vistas = {oportunidad.evaluacion}
    for otra in misma_clave:
        if otra.clave != oportunidad.clave:
            raise ValueError(f"la oportunidad {otra.evaluacion!r} es de otra clave")
        if otra.evaluacion in vistas:
            continue
        vistas.add(otra.evaluacion)
        if tipo in _AGRUPAN and _tipo(otra, previo, ahora, configuracion, alertas) is tipo:
            incluidas.append(otra)
    incluidas.sort(key=_orden_sucursal)
    return DecisionAviso(tipo, oportunidad.clave, oportunidad.alert_level, tuple(incluidas))
