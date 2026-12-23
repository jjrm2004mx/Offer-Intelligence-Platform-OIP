"""Tipos del dominio del motor: contexto y registro de evaluación (CMP-09; CTR-06, RNF-3).

- ``ContextoEvaluacion``: todo lo que el motor necesita, **ya leído** (design.md §3): la
  observación de la oferta, el historial del producto hasta el ``instante``, las fichas de
  Amazon, los comparables, estimados, MSRP y demanda local vigentes, la versión de
  configuración con su contenido completo (y con ella la versión de cada RN, PAR-01) y el
  ``instante``. También trae los identificadores que el motor no puede inventar porque es
  puro (sin reloj ni aleatoriedad): el de la evaluación, el de la versión de configuración
  (TAB-01), el de la carga y, en una reevaluación, el de la evaluación anterior y las
  referencias que cambiaron (CMP-18).
- ``RegistroEvaluacion``: el registro de REQ §7, con los campos de TAB-10 y, por canal, los
  de TAB-11 (``EvaluacionCanal``). ``entrada`` es el ``input_snapshot`` (CTR-06).
- Serialización **JSON canónica** (CTR-06): ``a_json`` y ``desde_json`` de cada tipo; la ida
  y vuelta da un objeto igual y un texto igual byte a byte (``_canonico``).

Todos los tipos son ``dataclass(frozen=True, slots=True)`` y verifican sus tipos al
construirse, sin conversiones implícitas (DEC-238): un ``float``, un booleano como entero o
una lista donde va una tupla levantan ``TypeError``. Este módulo no lee la base, no usa el
reloj y no hace I/O (design.md §14).

Correspondencia con las columnas (design.md §4; nombres en Python en español, §14).

TAB-10 ``evaluation`` → ``RegistroEvaluacion``:
- ``id`` → ``id``
- ``evaluated_at`` → ``evaluado_en``
- ``offer_observation_id`` → ``id_observacion_oferta``
- ``listing_id`` → ``id_publicacion``
- ``product_id`` → ``id_producto``
- ``config_version_id`` → ``id_version_configuracion``
- ``rn_versions`` → ``versiones_rn``
- ``result`` → ``resultado``
- ``main_reason`` → ``motivo_principal``
- ``reasons`` → ``motivos``
- ``rejection_reason`` → ``motivo_rechazo``
- ``marks`` → ``marcas``
- ``price_quality`` → ``calidad_precio``
- ``confidence`` → ``confianza``
- ``identification`` → ``identificacion``
- ``references`` → ``referencias``
- ``advertised_discount`` → ``descuento_anunciado``
- ``real_discount`` → ``descuento_real``
- ``purchase_cost`` → ``costo_compra``
- ``chosen_channel`` → ``canal_elegido``
- ``alert_level`` → ``nivel_aviso``
- ``alert_channel`` → ``canal_aviso``
- ``observations_used`` → ``observaciones_usadas``
- ``input_snapshot`` → ``entrada``
- ``previous_evaluation_id`` → ``id_evaluacion_anterior``
- ``changed_references`` → ``referencias_cambiadas``
- ``no_longer_recommended`` → ``ya_no_recomendado``
- ``load_run_id`` → ``id_carga``

TAB-11 ``evaluation_channel`` → ``EvaluacionCanal`` (en ``RegistroEvaluacion.canales``):
- ``evaluation_id`` → ``(el registro que lo contiene)``
- ``channel`` → ``canal``
- ``state`` → ``estado``
- ``closed_causes`` → ``causas_cerrado``
- ``review_causes`` → ``causas_por_revisar``
- ``sale_price`` → ``precio_venta``
- ``selling_cost`` → ``costo_venta``
- ``net_margin`` → ``margen_neto``
- ``net_margin_pct`` → ``margen_neto_pct``
- ``returns_cost`` → ``costo_devoluciones``
- ``drop_penalty`` → ``castigo``
- ``adjusted_margin`` → ``margen_ajustado``
- ``adjusted_margin_pct`` → ``margen_ajustado_pct``
- ``units`` → ``unidades``
- ``days_to_recover`` → ``dias_para_recuperar``
- ``monthly_yield_pct`` → ``rendimiento_mensual_pct``
- ``level`` → ``nivel``
- ``calculated_level`` → ``nivel_calculado``
- ``total_profit`` → ``ganancia_total``
- ``marks`` → ``marcas``
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import Any, ClassVar, Self
from uuid import UUID

from oip.catalogos import (
    CAUSAS_CERRADO_POR_CANAL,
    CAUSAS_POR_REVISAR_POR_CANAL,
    CalidadPrecio,
    Canal,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    Confianza,
    EstadoCanal,
    Identificacion,
    Motivo,
    Nivel,
    ReferenciaPrecio,
    Resultado,
    es_marca,
)
from oip.configuracion import ConfiguracionVersionada
from oip.entradas.capturas import (
    CapturaMsrp,
    ComparableLocal,
    DemandaLocalCapturada,
    EstimadoLocal,
)
from oip.entradas.contrato import Observacion
from oip.evaluacion._canonico import ErrorSerializacion, a_json, desde_json
from oip.evaluacion._tipos import campos_dataclass, verificar_tipo

__all__ = [
    "CON_CANAL_ELEGIDO",
    "ContextoEvaluacion",
    "Episodio",
    "ErrorSerializacion",
    "EvaluacionCanal",
    "ObservacionRegistrada",
    "ObservacionUsada",
    "Referencias",
    "RegistroEvaluacion",
]


_GTIN14 = re.compile(r"\d{14}")


class _Dominio:
    """Base de los tipos del dominio: verificación estricta y JSON canónico (CTR-06)."""

    __slots__ = ()

    def __post_init__(self) -> None:
        for campo in dataclasses.fields(self):  # type: ignore[arg-type]
            valor = getattr(self, campo.name)
            if isinstance(valor, Mapping) and not isinstance(valor, MappingProxyType):
                # Inmutable sin cambiar su contenido.
                valor = MappingProxyType(dict(valor))
                object.__setattr__(self, campo.name, valor)
            verificar_tipo(valor, _pistas(type(self))[campo.name], campo.name)
            if isinstance(valor, dt.datetime) and valor.tzinfo is not dt.UTC:
                # El mismo instante en UTC (CTR-06): el original y el leído del JSON quedan
                # idénticos también en su zona. El día evaluado usa la zona de PAR-01.
                object.__setattr__(self, campo.name, valor.astimezone(dt.UTC))

    def a_json(self) -> str:
        """JSON canónico (CTR-06): claves ordenadas, decimales como texto, fechas en UTC."""
        return a_json(self, type(self))

    @classmethod
    def desde_json(cls, texto: str | bytes) -> Self:
        """Lee el JSON canónico de ``a_json`` (estricto, DEC-238)."""
        return desde_json(texto, cls)


def _pistas(clase: type) -> dict[str, Any]:
    return dict(campos_dataclass(clase))


# --- Contexto -----------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class ObservacionRegistrada(_Dominio):
    """Una observación del contrato 3.1 con sus identificadores de TAB-05 (``observation_id``,
    ``listing_id``, ``product_id``). Solo la oferta de una evaluación que se rechaza en la
    validación puede no tenerlos: no se guarda (TAB-10, ``offer_observation_id`` null)."""

    observacion: Observacion
    id: UUID | None
    id_publicacion: UUID | None
    id_producto: UUID | None
    #: Todos los GTIN del producto, como GTIN-14, en orden y sin repetidos (DEC-297). Solo la
    #: oferta de una evaluación los lleva (los completa el ensamblador desde TAB-03); vacío en
    #: el historial, en las fichas y en una oferta sin producto o sin GTIN. Las listas de
    #: PAR-05 por producto se comparan contra cualquiera de ellos.
    gtins_producto: tuple[str, ...] = ()
    #: Coincidencia guardada de **esta** observación (TAB-05 ``identification``; RN-013,
    #: design.md §10 punto 7), la que decidió el cargador con la evidencia del renglón. La
    #: llena el repositorio al leer la observación; ``None`` en una observación que no viene
    #: de la base (el motor la decide entonces con la evidencia de la propia observación, T19).
    identificacion: Identificacion | None = None

    #: Campos agregados a CTR-06 después de que hubo ``input_snapshot`` guardados: un JSON sin
    #: ellos se lee con su valor por defecto (vacío o ``None``), DEC-297 y T19. Los demás
    #: siguen siendo obligatorios (DEC-238).
    CAMPOS_AGREGADOS: ClassVar[frozenset[str]] = frozenset({"gtins_producto", "identificacion"})

    def __post_init__(self) -> None:
        _Dominio.__post_init__(self)
        gtins = self.gtins_producto
        if any(_GTIN14.fullmatch(g) is None for g in gtins):
            raise ValueError("gtins_producto: cada GTIN va como GTIN-14 (14 dígitos)")
        if list(gtins) != sorted(set(gtins)):
            raise ValueError("gtins_producto: en orden y sin repetidos")


@dataclasses.dataclass(frozen=True, slots=True)
class ContextoEvaluacion(_Dominio):
    """Entrada del motor, completa y ya leída (design.md §3). Nada posterior al ``instante``
    entra al contexto (lo garantiza quien lo arma, CMP-21).

    ``historial`` y ``fichas_amazon`` traen siempre sus identificadores (son observaciones
    guardadas); las colecciones vacías equivalen a "no hay datos".
    """

    id_evaluacion: UUID
    instante: dt.datetime
    configuracion: ConfiguracionVersionada
    id_version_configuracion: int | None
    oferta: ObservacionRegistrada
    historial: tuple[ObservacionRegistrada, ...] = ()
    fichas_amazon: tuple[ObservacionRegistrada, ...] = ()
    comparables: tuple[ComparableLocal, ...] = ()
    estimados: tuple[EstimadoLocal, ...] = ()
    msrp: tuple[CapturaMsrp, ...] = ()
    demanda_local: tuple[DemandaLocalCapturada, ...] = ()
    id_evaluacion_anterior: UUID | None = None
    referencias_cambiadas: tuple[ReferenciaPrecio, ...] = ()
    id_carga: UUID | None = None
    #: Resultados reales de Jesús (T52, RNF-4): el producto ya se vendió (el tope de primera
    #: compra no aplica) y los días de venta de cada venta local de la categoría.
    producto_vendido: bool = False
    dias_ventas_locales: tuple[int, ...] = ()
    #: Cuándo se volvió a calcular la evaluación anterior con otra configuración (DEC-362). Los
    #: datos y el ``instante`` contra el que se mide su antigüedad son los de esa evaluación:
    #: solo cambian los valores. ``None`` en las demás evaluaciones.
    recalculado_en: dt.datetime | None = None

    #: Campos agregados por T52 y DEC-362: un JSON sin ellos se lee con su valor por defecto y,
    #: mientras estén vacíos, no se escriben (la entrada canónica anterior no cambia byte a byte).
    CAMPOS_AGREGADOS: ClassVar[frozenset[str]] = frozenset(
        {"producto_vendido", "dias_ventas_locales", "recalculado_en"}
    )
    CAMPOS_OMITIDOS_SI_VACIOS: ClassVar[frozenset[str]] = CAMPOS_AGREGADOS

    def __post_init__(self) -> None:
        _Dominio.__post_init__(self)
        for nombre in ("historial", "fichas_amazon"):
            for i, registrada in enumerate(getattr(self, nombre)):
                if None in (registrada.id, registrada.id_publicacion, registrada.id_producto):
                    raise ValueError(f"{nombre}[{i}]: una observación guardada lleva sus ids")
        _sin_repetidos(self.referencias_cambiadas, "referencias_cambiadas")
        if self.recalculado_en is not None:
            if self.id_evaluacion_anterior is None or self.referencias_cambiadas:
                raise ValueError(
                    "recalculado_en: va con la evaluación anterior y sin referencias cambiadas"
                )
            if self.recalculado_en <= self.instante:
                raise ValueError("recalculado_en: debe ser posterior al instante (DEC-362)")

    @property
    def evaluado_en(self) -> dt.datetime:
        """Cuándo se evaluó (TAB-10 ``evaluated_at``): el ``instante`` o, si solo cambió la
        configuración, cuándo se volvió a calcular (DEC-362)."""
        return self.recalculado_en or self.instante

    @property
    def versiones_rn(self) -> Mapping[str, int]:
        """Versión de cada RN (PAR-01, ``general.rn_versions``) de la configuración."""
        return self.configuracion.contenido.general.rn_versions


# --- Registro -----------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class ObservacionUsada(_Dominio):
    """Observación usada en la evaluación, con su fecha (REQ §7; ``observations_used``)."""

    id: UUID
    fecha: dt.datetime


@dataclasses.dataclass(frozen=True, slots=True)
class Episodio(_Dominio):
    """Episodio de liquidación de la publicación (REQ §3.2 paso 3; design.md §10.2): inicio y
    valor congelado del precio habitual, sin redondear (DEC-226 b)."""

    inicio: dt.date
    valor_congelado: Decimal


@dataclasses.dataclass(frozen=True, slots=True)
class Referencias(_Dominio):
    """Referencias de precio de la evaluación (TAB-10 ``references``; RN-002), sin redondear.

    ``fuente_precio_habitual`` es la fuente de ``FuentePrecios`` (``historial_propio``); vacía
    o solo de espacios levanta ``ValueError`` (vacío = ausente: va ``None``).

    ``valor_referencia_usados`` es el valor de referencia de un producto no nuevo (RN-014
    §4), redondeado una vez (``TipoMonto.VALOR_REFERENCIA_USADOS``); ``None`` en un nuevo o
    con menos comparables que ``local_sale.used.min_comparables``. En un no nuevo,
    ``precio_habitual``, su fuente y su episodio quedan vacíos (DEC-263; T20).
    """

    precio_habitual: Decimal | None = None
    fuente_precio_habitual: str | None = None
    episodio: Episodio | None = None
    precio_mercado_hoy: Decimal | None = None
    msrp: Decimal | None = None
    minimo_60_dias_amazon: Decimal | None = None
    precio_venta_amazon: Decimal | None = None
    valor_referencia_usados: Decimal | None = None

    def __post_init__(self) -> None:
        _Dominio.__post_init__(self)
        _sin_texto_vacio(self.fuente_precio_habitual, "fuente_precio_habitual")


@dataclasses.dataclass(frozen=True, slots=True)
class EvaluacionCanal(_Dominio):
    """Estado y números de un canal (TAB-11; REQ §3.2.1). Un dato que no se calcula en el
    estado del canal queda en ``None``.

    Las causas van sin repetidos y en el orden del catálogo del canal (design.md §9; DEC-269);
    las marcas, sin repetidos y del catálogo de marcas (DEC-266). Un canal **cerrado** no tiene
    ``nivel`` ni ``nivel_calculado`` (REQ §3.2.1, §3.2.2; DEC-224 a; decisión 14 del #34), y
    uno **por revisar** no tiene ``nivel``: solo ``nivel_calculado``, informativo (REQ §3.2.1;
    S-30; DEC-309). Si no, ``ValueError``.
    """

    canal: Canal
    estado: EstadoCanal
    causas_cerrado: tuple[CausaCanalCerrado, ...] = ()
    causas_por_revisar: tuple[CausaCanalPorRevisar, ...] = ()
    precio_venta: Decimal | None = None
    costo_venta: Decimal | None = None
    margen_neto: Decimal | None = None
    margen_neto_pct: Decimal | None = None
    costo_devoluciones: Decimal | None = None
    castigo: Decimal | None = None
    margen_ajustado: Decimal | None = None
    margen_ajustado_pct: Decimal | None = None
    unidades: int | None = None
    dias_para_recuperar: int | None = None
    rendimiento_mensual_pct: Decimal | None = None
    nivel: Nivel | None = None
    nivel_calculado: Nivel | None = None
    ganancia_total: Decimal | None = None
    marcas: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _Dominio.__post_init__(self)
        _en_orden_del_catalogo(
            self.causas_cerrado, CAUSAS_CERRADO_POR_CANAL[self.canal], "causas_cerrado"
        )
        _en_orden_del_catalogo(
            self.causas_por_revisar, CAUSAS_POR_REVISAR_POR_CANAL[self.canal], "causas_por_revisar"
        )
        _marcas_del_catalogo(self.marcas)
        if self.estado is EstadoCanal.CERRADO and (
            self.nivel is not None or self.nivel_calculado is not None
        ):
            raise ValueError("un canal cerrado no tiene nivel ni nivel_calculado (DEC-224 a)")
        if self.estado is EstadoCanal.POR_REVISAR and self.nivel is not None:
            raise ValueError("un canal por revisar no tiene nivel, solo nivel_calculado (DEC-309)")


@dataclasses.dataclass(frozen=True, slots=True)
class RegistroEvaluacion(_Dominio):
    """Registro de evaluación (REQ §7; TAB-10 y TAB-11).

    Invariantes de la precedencia (REQ §3.2.4; CMP-16): ``motivos`` sin repetidos y en el
    orden de §3.2.3; ``motivo_principal`` es el primero; con motivos, el resultado es el
    "lleva a" del principal; ``motivo_rechazo`` solo y siempre en ``RECHAZADA_VALIDACION``;
    nivel del aviso y su canal solo con ``NIVEL_ASIGNADO`` (design.md §10.6), que exige canal
    elegido, nivel del aviso y su canal (REQ §3.2.2); canal elegido solo con ``NIVEL_ASIGNADO``
    o ``SIN_NIVEL`` (DEC-306): una descartada, de solo referencia o en revisión manual no lo
    lleva. Por estado del canal (REQ §3.2.2;
    decisión 14 del #34): ``NIVEL_ASIGNADO`` exige al menos un canal disponible con nivel y
    ``SIN_NIVEL``, al menos un canal disponible (T19: con Amazon por revisar y la venta local
    cerrada, el motor da ``REVISION_MANUAL`` con ``DEMANDA DESCONOCIDA``, DEC-294).
    ``entrada`` no sale en el ``repr``.

    ``motivo_rechazo`` y cada marca no pueden ser texto vacío o solo de espacios; las marcas son
    del catálogo (DEC-266). ``id``, ``evaluado_en``, ``versiones_rn``, la evaluación anterior,
    las referencias cambiadas y la carga son los de la ``entrada`` (CTR-06, RNF-3).
    """

    id: UUID
    evaluado_en: dt.datetime
    id_observacion_oferta: UUID | None
    id_publicacion: UUID | None
    id_producto: UUID | None
    id_version_configuracion: int | None
    versiones_rn: Mapping[str, int]
    resultado: Resultado
    motivo_principal: Motivo | None
    motivos: tuple[Motivo, ...]
    motivo_rechazo: str | None
    marcas: tuple[str, ...]
    calidad_precio: CalidadPrecio | None
    confianza: Confianza | None
    identificacion: Identificacion | None
    referencias: Referencias | None
    descuento_anunciado: Decimal | None
    descuento_real: Decimal | None
    costo_compra: Decimal | None
    canal_elegido: Canal | None
    nivel_aviso: Nivel | None
    canal_aviso: Canal | None
    canales: tuple[EvaluacionCanal, ...]
    observaciones_usadas: tuple[ObservacionUsada, ...]
    entrada: ContextoEvaluacion = dataclasses.field(repr=False)
    id_evaluacion_anterior: UUID | None = None
    referencias_cambiadas: tuple[ReferenciaPrecio, ...] = ()
    ya_no_recomendado: bool = False
    id_carga: UUID | None = None

    def __post_init__(self) -> None:
        _Dominio.__post_init__(self)
        _sin_texto_vacio(self.motivo_rechazo, "motivo_rechazo")
        _marcas_del_catalogo(self.marcas)
        _sin_repetidos(self.referencias_cambiadas, "referencias_cambiadas")
        _igual_a_la_entrada(self)
        orden = list(Motivo)
        if list(self.motivos) != sorted(set(self.motivos), key=orden.index):
            raise ValueError("motivos: sin repetidos y en el orden de REQ §3.2.3")
        principal = self.motivos[0] if self.motivos else None
        if self.motivo_principal is not principal:
            raise ValueError("motivo_principal: debe ser el primero de motivos (§3.2.3)")
        rechazada = self.resultado is Resultado.RECHAZADA_VALIDACION
        if rechazada != (self.motivo_rechazo is not None):
            raise ValueError("motivo_rechazo: solo y siempre en RECHAZADA_VALIDACION")
        if principal is not None and self.resultado is not principal.lleva_a:
            raise ValueError("resultado: no sigue la precedencia de REQ §3.2.4")
        if principal is None and self.resultado not in _SIN_MOTIVO:
            raise ValueError("resultado: sin motivos solo puede ser rechazo, sin nivel o nivel")
        asignado = self.resultado is Resultado.NIVEL_ASIGNADO
        aviso = (self.canal_elegido, self.nivel_aviso, self.canal_aviso)
        if asignado and None in aviso:
            raise ValueError("NIVEL_ASIGNADO: lleva canal elegido, nivel del aviso y su canal")
        if not asignado and (self.nivel_aviso is not None or self.canal_aviso is not None):
            raise ValueError("nivel_aviso y canal_aviso: solo con NIVEL_ASIGNADO")
        if self.canal_elegido is not None and self.resultado not in CON_CANAL_ELEGIDO:
            raise ValueError("canal_elegido: solo con NIVEL_ASIGNADO o SIN_NIVEL (DEC-306)")
        canales = [c.canal for c in self.canales]
        if canales != sorted(set(canales), key=list(Canal).index):
            raise ValueError("canales: uno por canal, en el orden amazon, local")
        disponibles = [c for c in self.canales if c.estado is EstadoCanal.DISPONIBLE]
        if asignado and all(c.nivel is None for c in disponibles):
            raise ValueError("NIVEL_ASIGNADO: exige al menos un canal disponible con nivel")
        if self.resultado is Resultado.SIN_NIVEL and not disponibles:
            raise ValueError("SIN_NIVEL: exige al menos un canal disponible (REQ §3.2.2)")


#: Resultados que llevan canal elegido (DEC-306; design.md §10.6).
CON_CANAL_ELEGIDO = frozenset({Resultado.SIN_NIVEL, Resultado.NIVEL_ASIGNADO})

_SIN_MOTIVO = frozenset(
    {Resultado.RECHAZADA_VALIDACION, Resultado.SIN_NIVEL, Resultado.NIVEL_ASIGNADO}
)


def _sin_repetidos(valores: tuple[Any, ...], nombre: str) -> None:
    if len(set(valores)) != len(valores):
        raise ValueError(f"{nombre}: sin repetidos")


def _sin_texto_vacio(valor: str | None, nombre: str) -> None:
    """Vacío = ausente: un texto vacío o solo de espacios va como ``None``."""
    if valor is not None and not valor.strip():
        raise ValueError(f"{nombre}: texto vacío; si no hay valor, va None")


def _marcas_del_catalogo(marcas: tuple[str, ...]) -> None:
    """Sin repetidos, sin texto vacío y del catálogo de marcas (design.md §9; DEC-266). El
    mensaje cita la posición, no el texto."""
    for i, marca in enumerate(marcas):
        _sin_texto_vacio(marca, f"marcas[{i}]")
        if not es_marca(marca):
            raise ValueError(f"marcas[{i}]: fuera del catálogo de marcas (DEC-266)")
    _sin_repetidos(marcas, "marcas")


def _en_orden_del_catalogo(causas: tuple[Any, ...], catalogo: tuple[Any, ...], nombre: str) -> None:
    """Sin repetidos, del catálogo del canal y en su orden (design.md §9; DEC-269)."""
    _sin_repetidos(causas, nombre)
    if any(c not in catalogo for c in causas):
        raise ValueError(f"{nombre}: fuera del catálogo del canal (design.md §9)")
    if list(causas) != sorted(causas, key=catalogo.index):
        raise ValueError(f"{nombre}: en el orden del catálogo del canal (DEC-269)")


def _igual_a_la_entrada(registro: RegistroEvaluacion) -> None:
    """El registro y su ``entrada`` dicen lo mismo de la evaluación (decisión 13 del #34)."""
    entrada = registro.entrada
    pares = (
        ("id", registro.id, entrada.id_evaluacion),
        ("evaluado_en", registro.evaluado_en, entrada.evaluado_en),
        ("versiones_rn", dict(registro.versiones_rn), dict(entrada.versiones_rn)),
        (
            "id_evaluacion_anterior",
            registro.id_evaluacion_anterior,
            entrada.id_evaluacion_anterior,
        ),
        (
            "referencias_cambiadas",
            registro.referencias_cambiadas,
            entrada.referencias_cambiadas,
        ),
        ("id_carga", registro.id_carga, entrada.id_carga),
    )
    for nombre, del_registro, de_la_entrada in pares:
        if del_registro != de_la_entrada:
            raise ValueError(f"{nombre}: distinto del de la entrada (CTR-06)")
