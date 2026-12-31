"""Configuración versionada de la parte B (CMP-04; design.md §7, PAR-01 a PAR-13).

Reglas (REQ-2026-0001 §5 y §6; RNF-2; DEC-234):

- La configuración se lee de **un archivo YAML** con ``version`` y ``schemaVersion``. Vive en
  ``config/`` (fuera de ``src/``, por el gate de egress): este módulo no conoce ningún
  dominio de comercio, solo lo recibe del archivo.
- **No hay valores por defecto en el código**: todo número de las reglas sale del archivo.
  Un parámetro faltante, un tipo inválido o una sección desconocida rechazan el archivo
  entero (``ErrorConfiguracion``) con el nombre de cada parámetro.
- Un "—" de REQ §5 es una **clave ausente**. Solo pueden faltar las claves que el esquema
  declara opcionales (por ejemplo la comisión, la tasa de devolución o el tamaño de la
  categoría de una ``category``); su ausencia la interpretan las reglas (RN-004 §11,
  §3.2.1, DEC-225).
- Montos y porcentajes son ``Decimal``. Los números del YAML con punto se leen como
  ``Decimal`` desde su texto (nunca pasan por ``float``); los enteros se aceptan en campos
  decimales. Los porcentajes van **en puntos** (``15`` = 15%), igual que
  ``oip.dinero.formatear_porcentaje``.
- El resultado es inmutable (modelos congelados, tablas como ``MappingProxyType`` y listas
  como tuplas) y trae ``version``, ``schema_version`` y una huella ``sha256`` estable: la
  del contenido canónico del archivo (claves ordenadas, decimales como texto), que no
  cambia con comentarios, espacios ni fin de línea.

Este módulo no guarda la versión en la base (T06) ni tiene la CLI (T08). Las partes A, C y
D agregan sus secciones con un ``schemaVersion`` nuevo: "2" (parte C, CTR-16), "3" (parte A,
CTR-23: ``acquisition`` y los campos de consulta responsable de cada comercio) y "4" (parte D,
CTR-29: ``client_search``, la búsqueda por artículo).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum, StrEnum
from functools import cache
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    ValidationError,
    model_validator,
)

from oip.catalogos import Categoria, Condicion, DemandaLocal, Nivel, Zona

__all__ = [
    "ESQUEMAS_SOPORTADOS",
    "Configuracion",
    "ConfiguracionVersionada",
    "ErrorConfiguracion",
    "cargar_configuracion",
    "cargar_configuracion_texto",
    "configuracion_de_datos",
    "datos_de_configuracion",
    "texto_de_configuracion",
]

#: ``schemaVersion`` que entiende este módulo: "1" (parte B), "2" (parte C: viajes, avisos y
#: registros, CTR-16), "3" (parte A: adquisición, CTR-23) y "4" (parte D: búsqueda por
#: artículo, CTR-29).
ESQUEMAS_SOPORTADOS = ("1", "2", "3", "4")
#: Esquemas con la parte A (``acquisition`` y los campos de consulta de cada comercio).
_CON_ADQUISICION = ("3", "4")

_RN_DEL_REQ = tuple(f"RN-{n:03d}" for n in range(1, 19))  # REQ §4: RN-001 a RN-018


class ErrorConfiguracion(ValueError):
    """El archivo de configuración no es válido; no se carga nada.

    ``errores`` trae un texto por problema, cada uno con la ruta del parámetro
    (``categories.tools.return_loss_pct``).
    """

    def __init__(self, errores: list[str] | tuple[str, ...]) -> None:
        self.errores = tuple(errores)
        super().__init__("configuración inválida:\n- " + "\n- ".join(self.errores))


class _ErroresConRuta(ValueError):
    """Errores de una validación con la ruta de cada parámetro, relativa al campo validado.

    ``_traducir`` antepone la ruta del campo (``categories`` + ``tools``); una subruta vacía
    nombra el campo mismo.
    """

    def __init__(self, errores: list[tuple[str, str]]) -> None:
        self.errores = tuple(errores)
        super().__init__("; ".join(f"{r}: {m}" if r else m for r, m in self.errores))


# --- Tipos de valor -------------------------------------------------------------------


def _a_decimal(valor: object) -> Decimal:
    # bool es subclase de int: se rechaza antes.
    if isinstance(valor, bool) or isinstance(valor, float) or isinstance(valor, str):
        raise ValueError(f"se esperaba un número decimal, no {type(valor).__name__}")
    if isinstance(valor, int):
        return Decimal(valor)
    if isinstance(valor, Decimal):
        if not valor.is_finite():
            raise ValueError("se esperaba un número finito")
        return valor
    raise ValueError(f"se esperaba un número decimal, no {type(valor).__name__}")


def _a_tupla(valor: object) -> object:
    # Solo listas del YAML; un texto o un mapa no son listas.
    if isinstance(valor, list):
        return tuple(valor)
    return valor


def _congelar(valor: Mapping[Any, Any]) -> Mapping[Any, Any]:
    return MappingProxyType(dict(valor))


_Dec = Annotated[Decimal, BeforeValidator(_a_decimal)]
Monto = Annotated[_Dec, Field(ge=0)]
"""Monto en USD (``Decimal`` ≥ 0)."""
Porcentaje = Annotated[_Dec, Field(ge=0, le=100)]
"""Porcentaje en puntos (``15`` = 15%), sin redondear."""
Factor = Annotated[_Dec, Field(gt=0)]
Entero = Annotated[int, Strict(), Field(ge=0)]
EnteroPositivo = Annotated[int, Strict(), Field(ge=1)]
Texto = Annotated[str, Strict(), Field(min_length=1)]


def _una_linea(valor: str) -> str:
    # D-4 y O-3: ningún carácter de control Unicode (categoría Cc: \x00-\x1f y \x7f-\x9f,
    # que incluye FS, GS, RS, NEL, BEL y el ESC de las secuencias ANSI), en ninguna posición.
    control = next((c for c in valor if unicodedata.category(c) == "Cc"), None)
    if control is not None:
        raise ValueError(f"version no admite caracteres de control (U+{ord(control):04X})")
    # Cualquier separador que ``str.splitlines`` trate como salto, también los que no son Cc
    # (U+2028, U+2029), parte el texto en dos líneas.
    if len(valor.splitlines()) != 1:
        raise ValueError("version debe ser un texto en una sola línea")
    # Sin nada que ``strip()`` quite en los extremos (el ``\S`` del patrón no lo garantiza).
    if valor.strip() != valor:
        raise ValueError("version no admite espacios ni separadores al inicio o al final")
    return valor


TextoRecortado = Annotated[
    str, Strict(), Field(pattern=r"^\S(?:.*\S)?$"), AfterValidator(_una_linea)
]
"""Texto no vacío, en una línea, sin caracteres de control ni espacios en los extremos
(``version``)."""
Bandera = Annotated[bool, Strict()]
Fecha = Annotated[date, Strict()]
Codigo = Annotated[str, Strict(), Field(pattern=r"^[a-z0-9]+(?:[_-][a-z0-9]+)*$")]
"""Código en minúsculas y snake_case (o con guion, como ``hd-0123``)."""


# Etiqueta de 1 a 63 caracteres [a-z0-9-], sin guion al inicio ni al final; el último
# segmento (TLD) solo letras, con lo que quedan fuera las IP en cualquier forma que entienda
# inet_aton (10.0.0.1, 127.0x1, 0x7f.0x1) y TLD como 123 o c0m. Sin look-around: el motor
# de expresiones de pydantic (Rust) no lo admite.
_ETIQUETA = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TLD = re.compile(r"[a-z]{2,63}")


def _dominio_con_nombre(valor: str) -> str:
    *etiquetas, tld = valor.split(".")
    if not _TLD.fullmatch(tld):
        raise ValueError(f"se esperaba un nombre de dominio con TLD de letras, no una IP: {valor}")
    if not all(_ETIQUETA.fullmatch(e) for e in etiquetas):
        raise ValueError(
            f"cada etiqueta del dominio va de 1 a 63 caracteres [a-z0-9-], "
            f"sin guion al inicio ni al final: {valor}"
        )
    return valor


Dominio = Annotated[
    str,
    Strict(),
    Field(max_length=253, pattern=r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$"),
    AfterValidator(_dominio_con_nombre),
]
"""Dominio sin esquema ni ruta, en minúsculas y con nombre, no IP (``example.com``)."""
MesDia = Annotated[str, Strict(), Field(pattern=r"^\d{2}-\d{2}$")]


def _tupla(tipo: Any) -> Any:
    return Annotated[tuple[tipo, ...], BeforeValidator(_a_tupla)]


def _tabla(clave: Any, valor: Any, *, minimo: int = 0) -> Any:
    return Annotated[dict[clave, valor], Field(min_length=minimo), AfterValidator(_congelar)]


class _Seccion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Cada evaluación y cada versión guardan la configuración como era ese día. Al leerlas, un
    #: parámetro opcional que se agregó después cuenta como no escrito, igual que en un archivo
    #: que no lo trae (DEC-363). Uno nuevo es opcional o pide otro ``schemaVersion``.
    LO_OPCIONAL_PUEDE_FALTAR: ClassVar[bool] = True


# --- PAR-01 general --------------------------------------------------------------------


class CuentaAmazon(StrEnum):
    NEW = "new"
    ESTABLISHED = "established"


# Zona IANA con la forma Región/Ciudad (America/Tijuana, America/Argentina/Salta). Fuera
# quedan los nombres que dependen del equipo (localtime), los que no son una ciudad (UTC,
# Etc/*, US/Pacific) y los alias antiguos de IANA aunque tengan forma Región/Ciudad
# (America/Ensenada, Asia/Calcutta). La lista canónica es ``zone.tab`` del paquete tzdata
# (las zonas vigentes de cada país y región, sin los nombres antiguos): igual en Windows y
# en Linux y sin mantener una lista a mano. Distingue mayúsculas (America/tijuana no vale).
_ZONA_IANA = re.compile(
    r"^(?:Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Europe|Indian|Pacific)"
    r"(?:/[A-Za-z][A-Za-z0-9_+-]*){1,2}$"
)


@cache
def _zonas_canonicas() -> frozenset[str]:
    texto = resources.files("tzdata").joinpath("zoneinfo", "zone.tab").read_text("utf-8")
    return frozenset(
        campos[2]
        for linea in texto.splitlines()
        if linea and not linea.startswith("#")
        for campos in [linea.split("\t")]
        if len(campos) >= 3
    )


def _zona_valida(nombre: str) -> str:
    if not _ZONA_IANA.fullmatch(nombre):
        raise ValueError(f"se esperaba una zona IANA Región/Ciudad, como America/Tijuana: {nombre}")
    if nombre not in _zonas_canonicas():
        raise ValueError(f"zona horaria desconocida o alias antiguo de IANA: {nombre}")
    try:
        ZoneInfo(nombre)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"zona horaria desconocida: {nombre}") from None
    return nombre


class General(_Seccion):
    """PAR-01: zona del día calendario, moneda, cuenta de Amazon y versión de cada RN."""

    timezone: Annotated[Texto, AfterValidator(_zona_valida)]
    currency: Literal["USD"]
    amazon_account: CuentaAmazon
    rn_versions: _tabla(Annotated[str, Strict(), Field(pattern=r"^RN-\d{3}$")], EnteroPositivo)

    @model_validator(mode="after")
    def _todas_las_rn(self) -> General:
        faltan = [rn for rn in _RN_DEL_REQ if rn not in self.rn_versions]
        sobran = [rn for rn in self.rn_versions if rn not in _RN_DEL_REQ]
        if faltan or sobran:
            raise ValueError(
                f"rn_versions debe traer RN-001 a RN-018; faltan {faltan}, sobran {sobran}"
            )
        return self


# --- PAR-02 retailers y PAR-03 stores --------------------------------------------------


class ModoAcceso(StrEnum):
    """Escalón de la escalera de acceso (arquitectura ADR-016)."""

    API_FEED = "api_feed"
    #: Servicio de terceros que trae la ficha por ID (SerpApi en Home Depot, DEC-355; T77). No
    #: sale de la IP de casa hacia el comercio: sus consultas no cuentan en la tasa de bloqueo,
    #: el tope diario ni el horario de la fase 1 (RN-010 v4 §4.6).
    API = "api"
    HTTP = "http"
    BROWSER = "browser"
    BROWSER_STEALTH = "browser_stealth"


class DecisionG5(_Seccion):
    """Decisión registrada de Jesús (G5): fecha y motivo (RN-010 v3 §4.4)."""

    date: Fecha
    reason: Texto


#: Campos de PAR-02 que solo existen con el esquema "3" (CTR-23). ``stealth_g5`` es opcional.
CAMPOS_COMERCIO_V3 = ("active", "terms_reviewed_on", "robots_exception", "access_mode", "stealth")
_CAMPOS_V3_CON_NULL = frozenset({"terms_reviewed_on", "robots_exception"})


class Comercio(_Seccion):
    """PAR-02: cadena, dominios autorizados y si es la ficha de Amazon. Con el esquema "3"
    (CTR-23; RN-010 v3 §4.4) también si está activo, cuándo se revisaron sus términos, la
    excepción de robots.txt (G5), el escalón de acceso y el stealth (siempre ``false`` sin un
    ``stealth_g5`` con fecha y motivo). Que esos campos estén o falten según el esquema lo
    revisa ``Configuracion``."""

    chain: Codigo
    domains: Annotated[_tupla(Dominio), Field(min_length=1)]
    amazon_listing: Bandera
    active: Bandera | None = None
    terms_reviewed_on: Fecha | None = None
    robots_exception: DecisionG5 | None = None
    access_mode: ModoAcceso | None = None
    stealth: Bandera | None = None
    stealth_g5: DecisionG5 | None = None

    @model_validator(mode="after")
    def _consulta_responsable(self) -> Comercio:
        errores: list[tuple[str, str]] = []
        if self.stealth and self.stealth_g5 is None:
            errores.append(("stealth", "stealth: true exige stealth_g5 con fecha y motivo (G5)"))
        if self.access_mode is ModoAcceso.BROWSER_STEALTH and not self.stealth:
            errores.append(("access_mode", "browser_stealth exige stealth: true"))
        if self.active and self.terms_reviewed_on is None:
            errores.append(
                (
                    "terms_reviewed_on",
                    "un comercio activo necesita la fecha de revisión de sus términos",
                )
            )
        if errores:
            raise _ErroresConRuta(errores)
        return self


class Sucursal(_Seccion):
    """PAR-03: comercio, límite de unidades por cliente (RN-008 §4.4) y, con el esquema "2",
    la distancia para los viajes (km y horas sin redondear; design.md §4)."""

    retailer: Codigo
    max_units_per_customer: EnteroPositivo | None = None
    garita_km: Monto | None = None
    trip_km: Monto | None = None
    trip_drive_hours: Monto | None = None


# --- PAR-04 categories -----------------------------------------------------------------


class ComisionFija(_Seccion):
    """Un porcentaje del precio de venta (RN-006 §4.1)."""

    type: Literal["flat"]
    rate_pct: Porcentaje
    min_per_unit: Monto


class ComisionConUmbral(_Seccion):
    """Un porcentaje del **total** según el total quede hasta el umbral o lo pase (DEC-217)."""

    type: Literal["total_threshold"]
    threshold: Monto
    rate_pct_at_or_below: Porcentaje
    rate_pct_above: Porcentaje
    min_per_unit: Monto


class Tramo(_Seccion):
    up_to: Monto | None
    rate_pct: Porcentaje


class ComisionPorTramos(_Seccion):
    """Porcentaje parte por parte (DEC-217). El último tramo no tiene ``up_to``."""

    type: Literal["tiers"]
    tiers: Annotated[_tupla(Tramo), Field(min_length=2)]
    min_per_unit: Monto

    @model_validator(mode="after")
    def _tramos_crecientes(self) -> ComisionPorTramos:
        limites = [t.up_to for t in self.tiers]
        if limites[-1] is not None or any(lim is None for lim in limites[:-1]):
            raise ValueError("solo el último tramo va sin up_to")
        if any(a >= b for a, b in zip(limites[:-2], limites[1:-1], strict=True)):
            raise ValueError("los up_to de los tramos deben ser crecientes")
        return self


Comision = Annotated[
    ComisionFija | ComisionConUmbral | ComisionPorTramos, Field(discriminator="type")
]


class TasaPropia(_Seccion):
    source: Literal["own"]
    rate_pct: Porcentaje


class TasaAsignada(_Seccion):
    """Tasa de otra categoría, con marca ``ESTIMADO (devolución)`` (S-27)."""

    source: Literal["assigned"]
    from_category: Categoria


TasaDevolucion = Annotated[TasaPropia | TasaAsignada, Field(discriminator="source")]


class ValoresCategoria(_Seccion):
    """PAR-04: valores por código de ``category``. Las claves opcionales son el "—" del REQ."""

    commission: Comision | None = None
    return_rate: TasaDevolucion | None = None
    return_loss_pct: Porcentaje
    amazon_restricted: Bandera
    main_category_size: EnteroPositivo | None = None
    subcategory_rank_required: Bandera
    initial_local_demand: DemandaLocal
    provenance_risk: Bandera


# --- PAR-05 lists ----------------------------------------------------------------------


class ProductoRef(_Seccion):
    """Un producto por GTIN o por marca + modelo (RN-013)."""

    gtin: Annotated[str, Strict(), Field(pattern=r"^\d{8,14}$")] | None = None
    brand: Texto | None = None
    model: Texto | None = None

    @model_validator(mode="after")
    def _identificado(self) -> ProductoRef:
        if self.gtin is None and (self.brand is None or self.model is None):
            raise ValueError("el producto necesita gtin, o brand y model")
        return self


def _mes_dia_valido(valor: str) -> str:
    mes, dia = (int(x) for x in valor.split("-"))
    try:
        date(2024, mes, dia)  # año bisiesto: admite 02-29
    except ValueError:
        raise ValueError(f"no es una fecha MM-DD válida: {valor}") from None
    return valor


class Temporada(_Seccion):
    """Fechas ``MM-DD`` de inicio y fin, inclusivas (S-10)."""

    start: Annotated[MesDia, AfterValidator(_mes_dia_valido)]
    end: Annotated[MesDia, AfterValidator(_mes_dia_valido)]


class Listas(_Seccion):
    """PAR-05: restricciones de Amazon, evitar siempre, lujo, material peligroso, procedencia."""

    amazon_restricted_brands: _tupla(Texto)
    amazon_restricted_products: _tupla(ProductoRef)
    avoid_always: _tupla(ProductoRef)
    luxury_brands: _tupla(Texto)
    hazmat_brands: _tupla(Texto)
    hazmat_products: _tupla(ProductoRef)
    provenance_risk_brands: _tupla(Texto)
    provenance_risk_products: _tupla(ProductoRef)
    toy_season: Temporada


# --- PAR-06 shipping -------------------------------------------------------------------


class RangoPeso(_Seccion):
    max_kg: Factor
    shipping: Monto
    packaging: Monto


class EnvioSinPeso(_Seccion):
    shipping: Monto
    packaging: Monto


class Cotizacion(_Seccion):
    product: ProductoRef
    shipping: Monto
    date: Fecha


class Envio(_Seccion):
    """PAR-06: rangos FBM, sin peso (S-06), límite para cotizar y cotizaciones capturadas."""

    weight_bands: Annotated[_tupla(RangoPeso), Field(min_length=1)]
    unknown_weight: EnvioSinPeso
    quote_above_kg: Factor
    quotes: _tupla(Cotizacion)
    shipping_to_me_default: Monto

    @model_validator(mode="after")
    def _rangos_hasta_el_limite(self) -> Envio:
        pesos = [r.max_kg for r in self.weight_bands]
        if any(a >= b for a, b in zip(pesos, pesos[1:], strict=False)):
            raise ValueError("los max_kg de weight_bands deben ser crecientes")
        if pesos[-1] != self.quote_above_kg:
            raise ValueError("el último max_kg de weight_bands debe ser quote_above_kg")
        return self


# --- PAR-07 taxes ----------------------------------------------------------------------


class TasaUbicacion(_Seccion):
    rate_pct: Porcentaje
    source: Texto
    effective_date: Fecha


class Impuestos(_Seccion):
    """PAR-07: tasa por ``taxLocation``, respaldo (DEC-220) y particulares (S-14)."""

    locations: _tabla(Codigo, TasaUbicacion)
    fallback_rate_pct: Porcentaje
    private_sellers_exempt: Bandera


# --- PAR-08 price_reference ------------------------------------------------------------


class ReferenciaPrecio(_Seccion):
    """PAR-08: ventanas del precio habitual, del episodio y del mercado hoy (RN-002, DEC-201)."""

    usual_window_days: EnteroPositivo
    sufficient_history_observations: EnteroPositivo
    sufficient_history_days: EnteroPositivo
    clearance_episode_max_days: EnteroPositivo
    market_today_max_age_hours: EnteroPositivo
    store_typical_window_days: EnteroPositivo
    amazon_min_window_days: EnteroPositivo


# --- PAR-09 private_sellers ------------------------------------------------------------


class Plataforma(_Seccion):
    domains: Annotated[_tupla(Dominio), Field(min_length=1)]
    path_prefix: Annotated[str, Strict(), Field(pattern=r"^/[^\s]*$")] | None = None


class Ciudad(_Seccion):
    pickup_km: Monto
    pickup_hours: Monto
    in_local_sale_zone: Bandera


class Particulares(_Seccion):
    """PAR-09: plataformas permitidas (DEC-212) y ciudades de recogida (DEC-223, DEC-171)."""

    platforms: _tabla(Codigo, Plataforma, minimo=1)
    cities: _tabla(Codigo, Ciudad, minimo=1)


# --- PAR-10 discount_quality -----------------------------------------------------------


class CalidadPrecio(_Seccion):
    good_offer_min_discount_pct: Porcentaje
    cheapest_tolerance_pct: Porcentaje
    exceptional_min_history_days: EnteroPositivo
    min_other_retailers: EnteroPositivo


class DescuentoYCalidad(_Seccion):
    """PAR-10: franjas del descuento real, inflado (RN-003) y calidad del precio (RN-012)."""

    discard_below_pct: Porcentaje
    reference_only_below_pct: Porcentaje
    inflated_factor: Factor
    quality: CalidadPrecio

    @model_validator(mode="after")
    def _franjas_ordenadas(self) -> DescuentoYCalidad:
        if self.discard_below_pct > self.reference_only_below_pct:
            raise ValueError("discard_below_pct no puede pasar de reference_only_below_pct")
        return self


# --- PAR-11 amazon ---------------------------------------------------------------------


class DemandaAmazon(_Seccion):
    category_rank_pct: Porcentaje
    subcategory_max_rank: EnteroPositivo
    max_new_sellers: Entero
    worsening_pct: Porcentaje
    rank_window_days: EnteroPositivo
    trend_lookback_days: EnteroPositivo


class DiasVenta(_Seccion):
    """Días de venta por ranking: < ``fast_below_rank``; ≤ ``medium_up_to_rank``; el resto."""

    fast_below_rank: EnteroPositivo
    fast_days: EnteroPositivo
    medium_up_to_rank: EnteroPositivo
    medium_days: EnteroPositivo
    slow_days: EnteroPositivo

    @model_validator(mode="after")
    def _cortes_crecientes(self) -> DiasVenta:
        if self.fast_below_rank > self.medium_up_to_rank:
            raise ValueError("fast_below_rank no puede pasar de medium_up_to_rank")
        return self


class DiasPago(_Seccion):
    new: Entero
    established: Entero


class Castigo(_Seccion):
    drop_weight_pct: Porcentaje
    without_minimum_pct: Porcentaje


class TopePrimeraCompra(_Seccion):
    units: EnteroPositivo
    boosted_units: EnteroPositivo
    boosted_below_rank: EnteroPositivo
    boosted_levels: Annotated[_tupla(Nivel), Field(min_length=1)]


class Amazon(_Seccion):
    """PAR-11: demanda (RN-004), ranking (DEC-206), días, pago, castigo y tope (RN-005)."""

    demand: DemandaAmazon
    sale_days_by_rank: DiasVenta
    payment_days: DiasPago
    drop_penalty: Castigo
    first_purchase_cap: TopePrimeraCompra
    max_units_without_monthly_sales: EnteroPositivo
    other_selling_costs: Monto


# --- PAR-12 local_sale -----------------------------------------------------------------


class Usados(_Seccion):
    min_comparables: EnteroPositivo
    asking_price_factor_pct: Porcentaje


class DemandaLocalConfig(_Seccion):
    days_per_unit_high: EnteroPositivo
    days_per_unit_medium: EnteroPositivo
    competition_threshold: Entero


class Traslados(_Seccion):
    cost_per_km: Monto
    hour_value: Monto
    fixed_costs: Monto
    default_delivery_km: Monto
    default_delivery_hours: Monto


class VentaLocal(_Seccion):
    """PAR-12: precio local (RN-016), usados (RN-014), demanda (RN-017) y traslados (RN-008)."""

    market_today_pct: Porcentaje
    negotiation_pct: Porcentaje
    used_reference_value_pct: Porcentaje
    used: Usados
    demand: DemandaLocalConfig
    return_rate_pct: Porcentaje
    payment_days: Entero
    transport: Traslados


# --- PAR-13 levels ---------------------------------------------------------------------


class TipoAviso(StrEnum):
    IMMEDIATE = "immediate"
    DIGEST = "digest"
    DASHBOARD = "dashboard"


class UmbralNivel(_Seccion):
    min_real_discount_pct: Porcentaje
    min_adjusted_margin_pct: Porcentaje
    alert: TipoAviso


class MinimoPorUnidad(_Seccion):
    amount: Monto
    pct_of_purchase_cost: Porcentaje


class VentanasConfianza(_Seccion):
    """Horas de RN-007 §4.1: cantidad exacta Alta, sin número Media y límite de cualquier dato."""

    exact_high_max_hours: Factor
    no_number_medium_max_hours: Factor
    max_age_hours: Factor


class Confianza(_Seccion):
    normal: VentanasConfianza
    clearance: VentanasConfianza
    few_units_medium_max_hours: Factor


class Niveles(_Seccion):
    """PAR-13: niveles (RN-009), mínimo por unidad, competencia, confianza y desempate."""

    thresholds: _tabla(Nivel, UmbralNivel)
    min_per_unit: MinimoPorUnidad
    cheaper_competition_pct: Porcentaje
    confidence: Confianza
    channel_tiebreak_pct: Porcentaje

    @model_validator(mode="after")
    def _los_cuatro_niveles(self) -> Niveles:
        faltan = [n.value for n in Nivel if n not in self.thresholds]
        if faltan:
            raise ValueError(f"thresholds debe traer los cuatro niveles; faltan {faltan}")
        return self


# --- PAR-14 trips, PAR-15 alerts y PAR-16 records (esquema "2", CTR-16) ------------------


class Zonas(_Seccion):
    """Límites de zona en km desde la garita (RN-008 §4)."""

    zone1_max_km: Monto
    zone2_max_km: Monto

    @model_validator(mode="after")
    def _en_orden(self) -> Zonas:
        if self.zone1_max_km >= self.zone2_max_km:
            raise _ErroresConRuta([("zone1_max_km", "debe ser menor que zone2_max_km")])
        return self


class EsperaDias(_Seccion):
    normal: EnteroPositivo
    clearance: EnteroPositivo


class Llamada(_Seccion):
    """Ganancia mínima del viaje para llamar a la tienda (RN-007 §4.1)."""

    min_profit: Monto
    min_profit_medium: Monto


class Viajes(_Seccion):
    """PAR-14: tiempos, zonas, ganancia mínima, espera y llamada del viaje (RN-008 §4)."""

    border_wait_hours: Monto
    hours_per_store: Monto
    zones: Zonas
    zone_min_profit: _tabla(Zona, Monto)
    wait_days: EsperaDias
    max_stores: EnteroPositivo
    max_candidate_stores: EnteroPositivo
    extra_store_km: Monto
    extra_store_hours: Monto
    call: Llamada
    call_confirmation_hours: Factor

    @model_validator(mode="after")
    def _las_tres_zonas(self) -> Viajes:
        faltan = [
            (f"zone_min_profit.{z.value}", "falta el parámetro")
            for z in Zona
            if z not in self.zone_min_profit
        ]
        if faltan:
            raise _ErroresConRuta(faltan)
        return self


_HORA_HHMM = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _minutos_crecientes(valores: tuple[int, ...]) -> tuple[int, ...]:
    if not valores:
        raise ValueError("debe traer al menos un valor")
    if any(a >= b for a, b in zip(valores, valores[1:], strict=False)):
        raise ValueError("los minutos deben ser estrictamente crecientes")
    return valores


def _horas_sin_repetir(valores: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(valores)) != len(valores):
        raise ValueError("las horas no deben repetirse")
    return valores


class Agrupacion(_Seccion):
    max_per_window: EnteroPositivo
    window_minutes: EnteroPositivo


class TelegramConfig(_Seccion):
    """Chat de Jesús (DEC-211); ``0`` deja ``oip-avisos`` sin arrancar. Sin token aquí."""

    chat_id: Annotated[int, Strict()]


class Avisos(_Seccion):
    """PAR-15: resúmenes, repetición, agrupación y reintentos (RN-009 §4.4; S-29, S-32)."""

    digest_times: Annotated[
        _tupla(Annotated[str, Strict(), Field(pattern=_HORA_HHMM.pattern)]),
        Field(min_length=1),
        AfterValidator(_horas_sin_repetir),
    ]
    no_repeat_hours: Factor
    price_drop_pct: Porcentaje
    grouping: Agrupacion
    retry_minutes: Annotated[_tupla(EnteroPositivo), AfterValidator(_minutos_crecientes)]
    telegram: TelegramConfig


class HistorialTienda(_Seccion):
    min_visits: EnteroPositivo
    last_n: EnteroPositivo
    failures_to_downgrade: EnteroPositivo
    hits_to_recover: EnteroPositivo
    price_mismatch_to_alert: EnteroPositivo


class Recalibracion(_Seccion):
    min_sales: EnteroPositivo
    high_max_days: EnteroPositivo
    medium_max_days: EnteroPositivo


class Registros(_Seccion):
    """PAR-16: historial de tienda y recalibración local (RN-007 §4.1, §11; RN-017 §4)."""

    store_history: HistorialTienda
    local_recalibration: Recalibracion


# --- PAR-17 acquisition (esquema "3", CTR-23; RN-010 v3) --------------------------------


class TiemposEspera(_Seccion):
    """Segundos de espera de respuesta: página normal y con navegador (RN-010 v3 §4.1)."""

    http: EnteroPositivo
    browser: EnteroPositivo


class Ritmo(_Seccion):
    """Límites por comercio (RN-010 v3 §4.1): consultas por minuto, pausa aleatoria
    ``[mínimo, máximo]`` en segundos, simultáneas y tiempos de espera."""

    per_minute: EnteroPositivo
    delay_s: Annotated[_tupla(EnteroPositivo), Field(min_length=2, max_length=2)]
    concurrent: EnteroPositivo
    timeout_s: TiemposEspera

    @model_validator(mode="after")
    def _pausa_ordenada(self) -> Ritmo:
        if self.delay_s[0] > self.delay_s[1]:
            raise _ErroresConRuta([("delay_s", "el mínimo no puede pasar del máximo")])
        return self


class CacheHoras(_Seccion):
    """Horas que se reutiliza un dato: búsqueda automatizada y solicitud de cliente
    (RN-010 v3 §4.2). La re-consulta nunca usa caché."""

    automatic: EnteroPositivo
    request: EnteroPositivo


def _horas_crecientes(valores: tuple[int, ...]) -> tuple[int, ...]:
    if any(a >= b for a, b in zip(valores, valores[1:], strict=False)):
        raise ValueError("las horas deben ser estrictamente crecientes")
    return valores


class Bloqueo(_Seccion):
    """Pausa por bloqueo (RN-010 v3 §4.3; S-19, S-20): ventana, mínimo de consultas, umbral,
    horas de cada escalón con fin (el siguiente queda hasta autorizar), días de la racha y
    si en la fase 1 el primer escalón ya espera la autorización (DEC-349 punto 2)."""

    window_minutes: EnteroPositivo
    min_requests: EnteroPositivo
    max_blocked_pct: Porcentaje
    steps_hours: Annotated[
        _tupla(EnteroPositivo), Field(min_length=1), AfterValidator(_horas_crecientes)
    ]
    escalation_days: EnteroPositivo
    phase1_first_step_until_authorized: Bandera


_HORARIO = re.compile(r"^((?:[01]\d|2[0-3]):[0-5]\d)-((?:[01]\d|2[0-3]):[0-5]\d)$")


def _horario_valido(valor: str) -> str:
    coincide = _HORARIO.fullmatch(valor)
    if coincide is None:
        raise ValueError(f"se esperaba un horario HH:MM-HH:MM, como 08:00-22:00: {valor}")
    if coincide.group(1) >= coincide.group(2):
        raise ValueError(f"el inicio del horario debe ser anterior a su fin: {valor}")
    return valor


class Fase1(_Seccion):
    """Controles extra de la fase 1, desde la casa (RN-010 v3 §4.3; DEC-349 punto 2): tope
    diario de consultas por comercio y horario ``HH:MM-HH:MM`` en ``general.timezone``
    (inicio incluido, fin excluido)."""

    daily_cap: EnteroPositivo
    hours: Annotated[Texto, AfterValidator(_horario_valido)]


def _sin_repetidas(valores: tuple[Any, ...]) -> tuple[Any, ...]:
    if len(set(valores)) != len(valores):
        raise ValueError("los valores no deben repetirse")
    return valores


class SeguimientoExterno(_Seccion):
    """Seguimiento por ID con un servicio de terceros (DEC-355, design.md §13.5; T77): hoy solo
    ``serpapi``, un tope de búsquedas por día calendario de ``general.timezone`` y las tiendas
    (``storeCode``) de cada ``TRACK`` (una búsqueda por producto y tienda). ``client_reserve``
    (T76; opcional, si falta no se aparta nada): cuántas de ``daily_cap`` son solo para las
    búsquedas de cliente (``REQUEST``); el seguimiento usa a lo más las demás."""

    via: Literal["serpapi"]
    daily_cap: EnteroPositivo
    client_reserve: Annotated[int, Strict(), Field(ge=0)] | None = None
    store_codes: Annotated[_tupla(Codigo), Field(min_length=1), AfterValidator(_sin_repetidas)]

    @model_validator(mode="after")
    def _reserva_menor_que_el_tope(self) -> SeguimientoExterno:
        if (self.client_reserve or 0) >= self.daily_cap:
            raise ValueError("client_reserve: debe ser menor que daily_cap")
        return self


class Seguimiento(_Seccion):
    """Seguimiento de publicaciones (REQ §3.1 punto 2; DEC-349 punto 12). ``sources``
    (opcional, DEC-355; T77): por comercio, el seguimiento por un servicio de terceros
    (``SeguimientoExterno``), que reemplaza al seguimiento por URL de ese comercio."""

    every_hours: EnteroPositivo
    max_listings: EnteroPositivo
    sources: _tabla(Codigo, SeguimientoExterno) | None = None


class EquipoWorker(_Seccion):
    """Lo que Jesús decide de su PC en el tablero y el Worker toma por ``POST /v1/ajustes``
    (DEC-378; T93; CTR-24 v1.4). Todo es opcional: lo que falta se queda como lo tiene la PC.
    ``monthly_cap``: las consultas al mes del plan de SerpApi. ``start_hour`` y ``end_hour``: el
    horario de la PC, en horas completas de ``general.timezone`` (fin excluido; 24 = medianoche).
    El tope diario no está aquí: es la suma de ``tracking.sources`` de lo encendido."""

    monthly_cap: EnteroPositivo | None = None
    start_hour: Annotated[int, Strict(), Field(ge=0, le=23)] | None = None
    end_hour: Annotated[int, Strict(), Field(ge=1, le=24)] | None = None

    @model_validator(mode="after")
    def _horario_completo(self) -> EquipoWorker:
        if (self.start_hour is None) != (self.end_hour is None):
            raise ValueError("start_hour y end_hour: van los dos o ninguno")
        if self.start_hour is not None and self.start_hour >= (self.end_hour or 0):
            raise ValueError("start_hour: debe ser menor que end_hour")
        return self


class FuenteFichaAmazon(_Seccion):
    """De dónde sale la ficha de Amazon (DEC-359; T70): hoy solo ``keepa``, un servicio de
    terceros que el Worker consulta por código de barras o por marca + modelo.
    ``history_days`` es cuántos días de historial se piden la primera vez que se lee un
    producto (cuentan como historial propio, RN-002 v3); ``null`` = no se pide historial."""

    via: Literal["keepa"]
    history_days: Annotated[int, Strict(), Field(ge=1, le=365)] | None


class FichaAmazonAdquisicion(_Seccion):
    """Ficha de Amazon por producto confirmado (DEC-349 13). ``source`` (opcional, DEC-359;
    T70): el servicio externo que la da, en lugar de abrir la página."""

    every_hours: EnteroPositivo
    source: FuenteFichaAmazon | None = None


_URL_HTTPS = re.compile(r"^https://([a-z0-9.-]+)(?:/[^\s]*)?$")

UrlHttps = Annotated[str, Strict(), Field(max_length=2048, pattern=_URL_HTTPS.pattern)]


class Descubrimiento(_Seccion):
    """Descubrimiento de un comercio (CMP-63; design.md §5): categorías, descuento mínimo del
    filtro previo y URLs de liquidación y ofertas por categoría (las fija la PoC-A).

    ``source: external`` (DEC-355, design.md §13.5; T77): las páginas las recorre una fuente
    externa (la tarea de Claude in Chrome de Jesús en la fase 1) y llegan por
    ``POST /v1/descubrimientos``; el planificador **no** crea ``DISCOVER`` para el comercio y
    el filtro previo lo aplica el Core al recibirlas. ``source: serpapi`` (DEC-365; T81): el
    planificador crea un ``DISCOVER`` al día por categoría, que el Worker resuelve con una búsqueda
    del servicio de ``tracking.sources`` y entrega por la misma vía. Ausente, el Worker descubre
    (T69 directo, en espera).

    ``backup_from_hour`` (DEC-379; T94; opcional, solo con ``external``): desde esa hora local,
    cada categoría de la que hoy no llegó ninguna página de la fuente externa se busca una vez
    con el servicio de ``tracking.sources``. Ausente, no hay respaldo.

    ``default_category`` (DEC-382; T97; opcional): la ``category`` con la que se confirma y evalúa
    lo descubierto en una página que no dice la suya. Ausente, eso no se sigue.

    ``min_price`` y ``max_price`` (DEC-384; T99; opcionales): el precio actual por pieza, en USD,
    entre el que un descubierto pasa el filtro previo, con los dos extremos. Ausente, sin límite."""

    categories: Annotated[_tupla(Categoria), Field(min_length=1), AfterValidator(_sin_repetidas)]
    prefilter_min_discount_pct: Porcentaje
    urls: _tabla(Categoria, Annotated[_tupla(UrlHttps), Field(min_length=1)])
    source: Literal["external", "serpapi"] | None = None
    backup_from_hour: Annotated[int, Strict(), Field(ge=0, le=23)] | None = None
    default_category: Categoria | None = None
    min_price: Monto | None = None
    max_price: Monto | None = None

    @model_validator(mode="after")
    def _precios_en_orden(self) -> Descubrimiento:
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise _ErroresConRuta([("max_price", "no puede ser menor que min_price")])
        return self


class Adquisicion(_Seccion):
    """PAR-17: consulta responsable de la parte A (CTR-23; RN-010 v3; DEC-348, DEC-349)."""

    phase: Annotated[int, Strict(), Field(ge=1, le=2)]
    authorized_host: (
        Annotated[str, Strict(), Field(max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9.:_-]*$")]
        | None
    )
    rate: Ritmo
    cache_hours: CacheHoras
    retry_minutes: Annotated[_tupla(EnteroPositivo), AfterValidator(_minutos_crecientes)]
    block: Bloqueo
    phase1: Fase1
    tracking: Seguimiento
    amazon: FichaAmazonAdquisicion
    worker_silence_minutes: EnteroPositivo
    recheck_timeout_s: EnteroPositivo
    discovery: _tabla(Codigo, Descubrimiento)
    worker: EquipoWorker | None = None
    #: Días sin ver una oferta para pasarla a histórico (DEC-385); sin valor, 3.
    offer_expiry_days: Annotated[int, Strict(), Field(ge=1, le=14)] | None = None

    @model_validator(mode="after")
    def _urls_de_sus_categorias(self) -> Adquisicion:
        errores = [
            (f"discovery.{comercio}.urls.{categoria}", "categoría fuera de categories")
            for comercio, d in self.discovery.items()
            for categoria in d.urls
            if categoria not in d.categories
        ]
        if errores:
            raise _ErroresConRuta(errores)
        return self


def _del_dominio(host: str, dominios: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in dominios)


# --- PAR-18 client_search (esquema "4", CTR-29; RN-011 v2; d-busqueda-articulo §6) -------

CodigoPostal = Annotated[str, Strict(), Field(pattern=r"^\d{5}$")]
"""Código postal de EE. UU. de 5 dígitos, como texto (``"92174"``: en el YAML va entre
comillas, porque sin ellas es un número)."""


class CombinarPiezas(_Seccion):
    """Juntar piezas en varios comercios (RN-011 v2 §4.4; DEC-351 13): como máximo
    ``max_retailers`` (1 = no se juntan; el motor junta en 2) y solo si ahorra
    ``min_savings_pct`` puntos o más frente a la mejor opción en un solo comercio."""

    max_retailers: Annotated[int, Strict(), Field(ge=1, le=2)]
    min_savings_pct: Porcentaje


class BusquedaCliente(_Seccion):
    """Búsqueda por artículo (PAR-18; RN-011 v2; DEC-351 3): antigüedad máxima del dato,
    estados aceptados por defecto (DEC-246), tiendas a revisar (Zonas, máximo por comercio),
    candidatas por modelo, juntar piezas, tiempo de respuesta y el impuesto estimado (tasa
    por código postal o la de respaldo; S-25). Porcentajes en puntos."""

    max_age_minutes: EnteroPositivo
    default_conditions: Annotated[
        _tupla(Condicion), Field(min_length=1), AfterValidator(_sin_repetidas)
    ]
    zones: Annotated[_tupla(Zona), Field(min_length=1), AfterValidator(_sin_repetidas)]
    max_stores_per_retailer: EnteroPositivo
    max_candidates: EnteroPositivo
    combine: CombinarPiezas
    response_minutes: EnteroPositivo
    default_tax_rate_pct: Porcentaje
    tax_by_postal_code: _tabla(CodigoPostal, Porcentaje)


# --- Archivo completo ------------------------------------------------------------------


def _todas_las_categorias(tabla: Mapping[Categoria, ValoresCategoria]) -> Any:
    # Cada category del catálogo cerrado trae parámetros obligatorios (PAR-04; REQ §5).
    faltan = [(c.value, "falta el parámetro") for c in Categoria if c not in tabla]
    if faltan:
        raise _ErroresConRuta(faltan)
    return tabla


def _una_ficha_de_amazon(tabla: Mapping[str, Comercio]) -> Any:
    fichas = [c for c, v in tabla.items() if v.amazon_listing]
    if len(fichas) != 1:
        raise _ErroresConRuta(
            [
                (
                    "",
                    "debe haber exactamente un comercio con amazon_listing: true; "
                    f"hay {len(fichas)} {fichas}",
                )
            ]
        )
    return tabla


class Configuracion(_Seccion):
    """Contenido validado de un archivo de configuración (PAR-01 a PAR-18)."""

    version: TextoRecortado
    schema_version: Literal["1", "2", "3", "4"] = Field(alias="schemaVersion")
    general: General
    retailers: Annotated[_tabla(Codigo, Comercio, minimo=1), AfterValidator(_una_ficha_de_amazon)]
    stores: _tabla(Codigo, Sucursal)
    categories: Annotated[
        _tabla(Categoria, ValoresCategoria, minimo=1), AfterValidator(_todas_las_categorias)
    ]
    lists: Listas
    shipping: Envio
    taxes: Impuestos
    price_reference: ReferenciaPrecio
    private_sellers: Particulares
    discount_quality: DescuentoYCalidad
    amazon: Amazon
    local_sale: VentaLocal
    levels: Niveles
    trips: Viajes | None = None
    alerts: Avisos | None = None
    records: Registros | None = None
    acquisition: Adquisicion | None = None
    client_search: BusquedaCliente | None = None

    @model_validator(mode="after")
    def _secciones_del_esquema(self) -> Configuracion:
        # Con "2" y "3" las tres secciones de la parte C son obligatorias; con "1" no existen
        # (CTR-16). Con "3" y "4" acquisition y los campos nuevos de cada comercio son
        # obligatorios; con "1" y "2" no existen (CTR-23). Con "4" client_search es obligatoria;
        # con "1" a "3" no existe (CTR-29).
        secciones = (("trips", self.trips), ("alerts", self.alerts), ("records", self.records))
        errores: list[tuple[str, str]]
        if self.schema_version in _CON_ADQUISICION:
            errores = [(n, "falta el parámetro") for n, v in secciones if v is None]
            if self.acquisition is None:
                errores.append(("acquisition", "falta el parámetro"))
            # terms_reviewed_on y robots_exception van siempre, con null si no hay; los demás
            # no admiten null.
            errores += [
                (f"retailers.{codigo}.{campo}", "falta el parámetro")
                for codigo, comercio in self.retailers.items()
                for campo in CAMPOS_COMERCIO_V3
                if campo not in comercio.model_fields_set
                or (campo not in _CAMPOS_V3_CON_NULL and getattr(comercio, campo) is None)
            ]
        elif self.schema_version == "2":
            errores = [(n, "falta el parámetro") for n, v in secciones if v is None]
        else:
            errores = [(n, "no existe con schemaVersion 1") for n, v in secciones if v is not None]
            errores += [
                (f"stores.{codigo}.{campo}", "no existe con schemaVersion 1")
                for codigo, sucursal in self.stores.items()
                for campo in ("garita_km", "trip_km", "trip_drive_hours")
                if getattr(sucursal, campo) is not None
            ]
        if self.schema_version == "4":
            if self.client_search is None:
                errores.append(("client_search", "falta el parámetro"))
        elif self.client_search is not None:
            errores.append(("client_search", f"no existe con schemaVersion {self.schema_version}"))
        if self.schema_version not in _CON_ADQUISICION:
            sin = f"no existe con schemaVersion {self.schema_version}"
            if self.acquisition is not None:
                errores.append(("acquisition", sin))
            errores += [
                (f"retailers.{codigo}.{campo}", sin)
                for codigo, comercio in self.retailers.items()
                for campo in (*CAMPOS_COMERCIO_V3, "stealth_g5")
                if getattr(comercio, campo) is not None
            ]
        if errores:
            raise _ErroresConRuta(errores)
        return self

    @model_validator(mode="after")
    def _adquisicion_coherente(self) -> Configuracion:
        # CTR-23: el descubrimiento es de comercios de compra conocidos y sus URLs son de sus
        # dominios; en la fase 1 (IP de casa) ni stealth ni excepción de robots.txt (DEC-349 2).
        adquisicion = self.acquisition
        if adquisicion is None:
            return self
        errores: list[tuple[str, str]] = []
        for codigo, descubrimiento in adquisicion.discovery.items():
            ruta = f"acquisition.discovery.{codigo}"
            comercio = self.retailers.get(codigo)
            if comercio is None:
                errores.append((ruta, "comercio desconocido"))
                continue
            if comercio.amazon_listing:
                errores.append((ruta, "la ficha de Amazon no tiene descubrimiento"))
            if descubrimiento.source == "serpapi" and codigo not in (
                adquisicion.tracking.sources or {}
            ):
                errores.append(
                    (
                        f"{ruta}.source",
                        "serpapi exige acquisition.tracking.sources del comercio",
                    )
                )
            if descubrimiento.backup_from_hour is not None and (
                descubrimiento.source != "external"
                or codigo not in (adquisicion.tracking.sources or {})
            ):
                errores.append(
                    (
                        f"{ruta}.backup_from_hour",
                        "exige source: external y acquisition.tracking.sources del comercio",
                    )
                )
            for categoria, urls in descubrimiento.urls.items():
                for i, url in enumerate(urls):
                    coincide = _URL_HTTPS.fullmatch(url)
                    if coincide is None or not _del_dominio(coincide.group(1), comercio.domains):
                        errores.append(
                            (
                                f"{ruta}.urls.{categoria}.{i}",
                                "la URL no es de los domains del comercio",
                            )
                        )
        externos = adquisicion.tracking.sources or {}
        for codigo, externo in externos.items():
            ruta = f"acquisition.tracking.sources.{codigo}"
            comercio = self.retailers.get(codigo)
            if comercio is None:
                errores.append((ruta, "comercio desconocido"))
                continue
            if comercio.amazon_listing:
                errores.append((ruta, "la ficha de Amazon no se sigue por un servicio externo"))
            if comercio.active and comercio.access_mode is not ModoAcceso.API:
                # Sin "api", el Worker consultaría el comercio directo con la IP de casa.
                errores.append(
                    (f"retailers.{codigo}.access_mode", f"{externo.via} exige access_mode: api")
                )
        ficha = adquisicion.amazon.source
        for codigo, comercio in self.retailers.items():
            if comercio.amazon_listing:
                es_api = comercio.access_mode is ModoAcceso.API
                if es_api and ficha is None:
                    errores.append(
                        (
                            f"retailers.{codigo}.access_mode",
                            "access_mode: api exige acquisition.amazon.source",
                        )
                    )
                elif ficha is not None and comercio.active and not es_api:
                    # Sin "api", el Worker abriría Amazon directo con la IP de casa.
                    errores.append(
                        (f"retailers.{codigo}.access_mode", f"{ficha.via} exige access_mode: api")
                    )
                continue
            if comercio.access_mode is ModoAcceso.API and codigo not in externos:
                errores.append(
                    (
                        f"retailers.{codigo}.access_mode",
                        "access_mode: api exige acquisition.tracking.sources del comercio",
                    )
                )
        if adquisicion.phase == 1:
            for codigo, comercio in self.retailers.items():
                if comercio.stealth:
                    errores.append(
                        (
                            f"retailers.{codigo}.stealth",
                            "en la fase 1 el stealth va apagado (DEC-349)",
                        )
                    )
                if comercio.robots_exception is not None:
                    errores.append(
                        (
                            f"retailers.{codigo}.robots_exception",
                            "en la fase 1 no hay excepciones de robots.txt (DEC-349)",
                        )
                    )
        if errores:
            raise _ErroresConRuta(errores)
        return self

    @model_validator(mode="after")
    def _referencias_cruzadas(self) -> Configuracion:
        errores: list[tuple[str, str]] = []
        for codigo, sucursal in self.stores.items():
            if sucursal.retailer not in self.retailers:
                errores.append((f"stores.{codigo}.retailer", "comercio desconocido"))
        for codigo, valores in self.categories.items():
            tasa = valores.return_rate
            if isinstance(tasa, TasaAsignada):
                origen = self.categories.get(tasa.from_category)
                if origen is None or not isinstance(origen.return_rate, TasaPropia):
                    errores.append(
                        (
                            f"categories.{codigo}.return_rate.from_category",
                            f"{tasa.from_category} no tiene tasa propia",
                        )
                    )
        if errores:
            raise _ErroresConRuta(errores)
        return self


@dataclass(frozen=True, slots=True)
class ConfiguracionVersionada:
    """Configuración cargada: el contenido validado más su versión y su huella."""

    version: str
    schema_version: str
    sha256: str
    contenido: Configuracion
    origen: str


# --- Lectura del YAML ------------------------------------------------------------------


class _CargadorYaml(yaml.SafeLoader):
    """``SafeLoader`` que lee los números con punto como ``Decimal``, rechaza claves repetidas
    y las formas de YAML 1.1 que cambian un número en silencio (``060`` octal = 48,
    ``1:30`` sexagesimal = 90; decisión de Jesús del 2026-11-18)."""


# Entero decimal sin cero inicial (0, 60, -5, 1_000); fuera quedan 060, 0x1F, 0b11 y 1:30.
_ENTERO_DECIMAL = re.compile(r"[-+]?(?:0|[1-9][0-9_]*)")


def _entero_desde_yaml(cargador: yaml.SafeLoader, nodo: yaml.ScalarNode) -> int:
    texto = str(cargador.construct_scalar(nodo))
    if not _ENTERO_DECIMAL.fullmatch(texto):
        raise yaml.constructor.ConstructorError(
            None,
            None,
            f"número no admitido: {texto} (sin cero inicial, sin base ni ':'; YAML 1.1 lo "
            "leería como octal, hexadecimal, binario o sexagesimal)",
            nodo.start_mark,
        )
    return int(texto.replace("_", ""))


def _decimal_desde_yaml(cargador: yaml.SafeLoader, nodo: yaml.ScalarNode) -> Decimal:
    texto = str(cargador.construct_scalar(nodo)).replace("_", "")
    if ":" in texto:
        raise yaml.constructor.ConstructorError(
            None,
            None,
            f"número no admitido: {texto} (YAML 1.1 lo leería como sexagesimal)",
            nodo.start_mark,
        )
    try:
        valor = Decimal(texto)
    except InvalidOperation:
        raise yaml.constructor.ConstructorError(
            None, None, f"número no válido: {texto}", nodo.start_mark
        ) from None
    if not valor.is_finite():
        raise yaml.constructor.ConstructorError(
            None, None, f"número no finito: {texto}", nodo.start_mark
        )
    return valor


def _mapa_sin_repetidos(cargador: yaml.SafeLoader, nodo: yaml.MappingNode) -> dict[Any, Any]:
    cargador.flatten_mapping(nodo)
    resultado: dict[Any, Any] = {}
    for nodo_clave, nodo_valor in nodo.value:
        clave = cargador.construct_object(nodo_clave, deep=True)
        if clave in resultado:
            raise yaml.constructor.ConstructorError(
                None, None, f"clave repetida: {clave}", nodo_clave.start_mark
            )
        try:
            resultado[clave] = cargador.construct_object(nodo_valor, deep=True)
        except yaml.constructor.ConstructorError as error:
            if error.context is not None or not isinstance(nodo_valor, yaml.ScalarNode):
                raise
            # Nombra el parámetro del valor rechazado, además de su posición.
            raise yaml.constructor.ConstructorError(
                f"en el parámetro {clave}", nodo_clave.start_mark, error.problem, error.problem_mark
            ) from None
    return resultado


_CargadorYaml.add_constructor("tag:yaml.org,2002:int", _entero_desde_yaml)
_CargadorYaml.add_constructor("tag:yaml.org,2002:float", _decimal_desde_yaml)
_CargadorYaml.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapa_sin_repetidos)


def _canonico(valor: Any) -> Any:
    if isinstance(valor, Mapping):
        return {str(k): _canonico(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [_canonico(v) for v in valor]
    if isinstance(valor, Decimal):
        return {"$decimal": str(valor)}
    if isinstance(valor, date):
        return {"$date": valor.isoformat()}
    return valor


def _huella(datos: Mapping[str, Any]) -> str:
    texto = json.dumps(_canonico(datos), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# Uniones discriminadas: campo de la unión y etiquetas de sus variantes.
_VARIANTES = {
    "commission": {"flat", "total_threshold", "tiers"},
    "return_rate": {"own", "assigned"},
}


def _ruta(loc: tuple[int | str, ...]) -> str:
    # pydantic agrega la etiqueta de la variante justo después del campo de la unión
    # (commission.tiers.tiers.0 → commission.tiers.0). Solo se quita esa etiqueta, no un
    # campo que se llame igual.
    partes = [
        str(p)
        for i, p in enumerate(loc)
        if not (i > 0 and isinstance(p, str) and p in _VARIANTES.get(str(loc[i - 1]), ()))
    ]
    return ".".join(partes) or "(archivo)"


def _traducir(error: ValidationError) -> list[str]:
    mensajes = []
    for detalle in error.errors(include_url=False):
        ruta = _ruta(detalle["loc"])
        tipo = detalle["type"]
        causa = detalle.get("ctx", {}).get("error")
        if isinstance(causa, _ErroresConRuta):
            base = ruta if detalle["loc"] else ""
            for subruta, mensaje in causa.errores:
                completa = ".".join(p for p in (base, subruta) if p) or "(archivo)"
                mensajes.append(f"{completa}: {mensaje}")
        elif tipo == "missing":
            mensajes.append(f"{ruta}: falta el parámetro")
        elif tipo == "extra_forbidden":
            mensajes.append(f"{ruta}: sección o parámetro desconocido")
        else:
            mensajes.append(f"{ruta}: tipo o valor inválido ({detalle['msg']})")
    return mensajes


def cargar_configuracion_texto(texto: str, origen: str = "<texto>") -> ConfiguracionVersionada:
    """Valida el texto YAML completo y devuelve la configuración con su huella.

    Levanta ``ErrorConfiguracion`` si el archivo no es YAML válido o no cumple el esquema.
    """
    try:
        # _CargadorYaml es un SafeLoader que lee los números con punto como Decimal.
        datos = yaml.load(texto, Loader=_CargadorYaml)  # noqa: S506  # nosec B506
    except yaml.YAMLError as error:
        raise ErrorConfiguracion([f"el archivo no es YAML válido: {error}"]) from None
    if not isinstance(datos, dict):
        raise ErrorConfiguracion(["el archivo debe ser un mapa de secciones"])
    return configuracion_de_datos(datos, origen)


def configuracion_de_datos(datos: Mapping[str, Any], origen: str) -> ConfiguracionVersionada:
    """Valida el mapa de secciones ya leído y devuelve la configuración con su huella. Es el
    mismo camino del archivo; lo usa también el tablero al guardar un cambio (DEC-361).

    Levanta ``ErrorConfiguracion`` si no cumple el esquema.
    """
    try:
        contenido = Configuracion.model_validate(datos)
    except ValidationError as error:
        raise ErrorConfiguracion(_traducir(error)) from None
    return ConfiguracionVersionada(
        version=contenido.version,
        schema_version=contenido.schema_version,
        sha256=_huella(datos),
        contenido=contenido,
        origen=origen,
    )


def _plano(valor: Any) -> Any:
    """``valor`` como lo trae el YAML: mapas con claves de texto, listas y catálogos en texto. De
    una sección salen solo los parámetros escritos, con el nombre que tienen en el archivo."""
    if isinstance(valor, _Seccion):
        campos = type(valor).model_fields
        return {
            campo.alias or nombre: _plano(getattr(valor, nombre))
            for nombre, campo in campos.items()
            if nombre in valor.model_fields_set
        }
    if isinstance(valor, Enum):
        return valor.value
    if isinstance(valor, Mapping):
        return {_plano(k): _plano(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [_plano(v) for v in valor]
    return valor


def datos_de_configuracion(configuracion: Configuracion) -> dict[str, Any]:
    """El mapa de secciones de una configuración válida, editable y listo para
    ``configuracion_de_datos``. Trae solo los parámetros escritos: uno opcional ausente sigue
    ausente (DEC-234 punto 7)."""
    if not isinstance(configuracion, Configuracion):
        raise TypeError("configuracion: se esperaba una Configuracion")
    datos: dict[str, Any] = _plano(configuracion)
    return datos


class _EscritorYaml(yaml.SafeDumper):
    """``SafeDumper`` que escribe un ``Decimal`` como el número que se lee en el archivo."""


def _numero_en_yaml(escritor: yaml.SafeDumper, valor: Decimal) -> yaml.ScalarNode:
    texto = format(valor, "f")
    tipo = "float" if "." in texto else "int"
    return escritor.represent_scalar(f"tag:yaml.org,2002:{tipo}", texto)


_EscritorYaml.add_representer(Decimal, _numero_en_yaml)


def texto_de_configuracion(configuracion: Configuracion) -> str:
    """El YAML de una configuración, sin comentarios: leerlo con ``cargar_configuracion_texto``
    da el mismo contenido. Sirve para llevar al archivo lo que se cambió en el tablero (DEC-361).
    """
    datos = datos_de_configuracion(configuracion)
    # _EscritorYaml es un SafeDumper: solo escribe tipos simples.
    return yaml.dump(datos, Dumper=_EscritorYaml, allow_unicode=True, sort_keys=False)


def cargar_configuracion(ruta: str | Path) -> ConfiguracionVersionada:
    """Lee y valida un archivo YAML de configuración (UTF-8)."""
    ruta = Path(ruta)
    return cargar_configuracion_texto(ruta.read_text(encoding="utf-8"), origen=ruta.name)
