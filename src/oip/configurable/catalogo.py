"""Catálogo de valores configurables (CMP-88; DEC-361).

Cada ``Campo`` es un parámetro de la configuración versionada (su ``ruta`` en el archivo) con lo
que Jesús necesita para decidir: nombre, ayuda en una o dos frases, unidad y límites. Los límites
de aquí son más estrechos que los del esquema a propósito: evitan un error de dedo, no una
decisión. El esquema (``oip.configuracion``) valida siempre al final.

``secciones(configuracion)`` arma las secciones para esa configuración: las categorías, los
comercios y las tiendas salen de ella. Una sección cuya parte no está en el esquema (por ejemplo,
los viajes en el "1") no aparece.

De cada comercio **preparado** (``esta_preparado``) se cambian ``active`` y ``terms_reviewed_on``:
encenderlo es el G5 de Jesús, hecho en pantalla con su sesión (DEC-367).

Un parámetro que no está aquí **no se cambia desde el tablero**. Fuera a propósito: lo demás de
``retailers`` (``access_mode``, que se ajusta solo al encender, ``domains``, ``robots_exception`` y
``stealth``: G5, DEC-195), ``acquisition.phase``, ``authorized_host``, ``rate``, ``block``,
``phase1``, ``cache_hours`` y ``retry_minutes`` (RN-010), ``alerts.telegram`` (DEC-211),
``general.timezone``, ``currency`` y ``rn_versions``. ``protegidos`` explica en pantalla los de la
consulta. También quedan en el archivo los que describen cómo cobra Amazon o qué dominio es de quién
y casi nunca cambian: el tipo y el mínimo de cada comisión, ``subcategory_rank_required``,
``private_sellers.platforms`` y ``shipping.quotes``.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

from oip.catalogos import Categoria, Condicion, DemandaLocal, Nivel, Zona
from oip.configuracion import (
    Adquisicion,
    BusquedaCliente,
    ComisionConUmbral,
    ComisionFija,
    ComisionPorTramos,
    Configuracion,
    CuentaAmazon,
    Descubrimiento,
    TasaAsignada,
    TasaPropia,
    TipoAviso,
)
from oip.lectura import textos

__all__ = [
    "Campo",
    "Celda",
    "Coleccion",
    "Fila",
    "Grupo",
    "Protegido",
    "Ruta",
    "Seccion",
    "TEMAS",
    "Tabla",
    "Tipo",
    "clave_de",
    "esta_preparado",
    "protegidos",
    "secciones",
    "valor_en",
]

Ruta = tuple[str | int, ...]


class Tipo(StrEnum):
    """Cómo se escribe y se muestra un valor."""

    PORCENTAJE = "porcentaje"
    MONTO = "monto"
    ENTERO = "entero"
    DECIMAL = "decimal"
    OPCION = "opcion"
    SI_NO = "si_no"
    VARIAS = "varias"
    HORAS = "horas"
    DIA = "dia"
    FECHA = "fecha"
    TEXTO = "texto"
    LISTA = "lista"
    PRODUCTOS = "productos"


def clave_de(ruta: Ruta) -> str:
    """El nombre del campo en el formulario: la ruta del parámetro, como en los errores del
    esquema (``levels.thresholds.COMPRAR_YA.min_real_discount_pct``)."""
    return ".".join(str(parte) for parte in ruta)


@dataclass(frozen=True, slots=True)
class Campo:
    """Un parámetro que se puede cambiar. ``contexto`` dice de qué renglón es ("Comprar ya",
    "Herramientas") para que su nombre se entienda fuera de la tabla."""

    ruta: Ruta
    etiqueta: str
    tipo: Tipo
    ayuda: str = ""
    unidad: str = ""
    minimo: Decimal | None = None
    maximo: Decimal | None = None
    opciones: tuple[tuple[str, str], ...] = ()
    opcional: bool = False
    contexto: str = ""
    ejemplo: str = ""

    @property
    def clave(self) -> str:
        return clave_de(self.ruta)

    @property
    def nombre(self) -> str:
        if not self.contexto:
            return self.etiqueta
        return f"{self.contexto}: {self.etiqueta[0].lower()}{self.etiqueta[1:]}"


#: Una celda de tabla: campos y las palabras que los unen ("15 % hasta $10.00").
Celda = tuple["str | Campo", ...]


@dataclass(frozen=True, slots=True)
class Fila:
    titulo: str
    celdas: tuple[Celda, ...]
    codigo: str = ""


@dataclass(frozen=True, slots=True)
class Tabla:
    """Los mismos valores para varios renglones: niveles, zonas, categorías, pesos."""

    encabezados: tuple[str, ...]
    filas: tuple[Fila, ...]


@dataclass(frozen=True, slots=True)
class Coleccion:
    """Renglones que Jesús agrega y quita (tiendas, impuestos por ubicación). ``campos`` lleva
    rutas relativas al renglón; con ``escalar`` el renglón es un solo valor."""

    ruta: Ruta
    encabezado: str
    ayuda: str
    patron: str
    ejemplo: str
    campos: tuple[Campo, ...]
    claves: tuple[str, ...]
    escalar: bool = False
    nuevas: int = 1
    vacia: str = ""

    def campos_de(self, clave: str) -> tuple[Campo, ...]:
        """Los campos del renglón ``clave``, con su ruta completa."""
        return tuple(
            dataclasses.replace(
                c, ruta=(*self.ruta, clave, *(() if self.escalar else c.ruta)), contexto=clave
            )
            for c in self.campos
        )


@dataclass(frozen=True, slots=True)
class Grupo:
    titulo: str
    texto: str
    piezas: tuple[Campo | Tabla | Coleccion, ...]
    regla: str = ""


#: Los temas que agrupan las secciones en el índice, en su orden.
TEMAS = ("Qué te conviene", "Cuánto te queda", "Viajes y avisos", "Qué se busca")
_CONVIENE, _QUEDA, _VIAJES_Y_AVISOS, _BUSCA = TEMAS


@dataclass(frozen=True, slots=True)
class Seccion:
    """Una pantalla de Configuración. ``destacados`` son los valores de su tarjeta en el índice
    (``(rótulo, ruta)``) y ``tema``, el grupo de tarjetas donde sale; ``afecta`` dice qué usa sus
    valores: ``evaluacion``, ``avisos``, ``viajes``, ``busqueda`` o ``clientes``. Con ``regresa`` en
    falso, volver a otra versión no toca sus valores."""

    slug: str
    titulo: str
    resumen: str
    icono: str
    tema: str
    afecta: str
    grupos: tuple[Grupo, ...]
    destacados: tuple[tuple[str, str], ...]
    regresa: bool = True

    def campos(self) -> Iterator[Campo]:
        """Todos los campos de la sección, en orden, también los de sus tablas y renglones."""
        for grupo in self.grupos:
            for pieza in grupo.piezas:
                if isinstance(pieza, Campo):
                    yield pieza
                elif isinstance(pieza, Tabla):
                    for fila in pieza.filas:
                        for celda in fila.celdas:
                            yield from (p for p in celda if isinstance(p, Campo))
                else:
                    for clave in pieza.claves:
                        yield from pieza.campos_de(clave)

    def colecciones(self) -> Iterator[Coleccion]:
        for grupo in self.grupos:
            yield from (p for p in grupo.piezas if isinstance(p, Coleccion))


@dataclass(frozen=True, slots=True)
class Protegido:
    """Un valor que se ve y no se cambia aquí, con el porqué."""

    etiqueta: str
    valor: str


def valor_en(datos: Any, ruta: Ruta) -> Any:
    """El valor de ``ruta`` en el mapa de secciones; ``None`` si no está."""
    for parte in ruta:
        if isinstance(datos, Mapping):
            datos = datos.get(parte)
        elif isinstance(datos, list | tuple) and isinstance(parte, int) and parte < len(datos):
            datos = datos[parte]
        else:
            return None
    return datos


# --- Atajos para escribir el catálogo --------------------------------------------------------


def _ruta(texto: str) -> Ruta:
    return tuple(texto.split("."))


def _pct(ruta: str, etiqueta: str, ayuda: str = "", **extra: Any) -> Campo:
    limites = {"minimo": Decimal(0), "maximo": Decimal(100), **extra}
    return Campo(_ruta(ruta), etiqueta, Tipo.PORCENTAJE, ayuda, "%", **limites)


def _monto(ruta: str, etiqueta: str, ayuda: str = "", maximo: int = 100_000, **extra: Any) -> Campo:
    return Campo(
        _ruta(ruta),
        etiqueta,
        Tipo.MONTO,
        ayuda,
        minimo=Decimal(0),
        maximo=Decimal(maximo),
        **extra,
    )


def _entero(
    ruta: str, etiqueta: str, unidad: str, ayuda: str = "", *, de: int = 1, a: int = 365
) -> Campo:
    return Campo(
        _ruta(ruta), etiqueta, Tipo.ENTERO, ayuda, unidad, minimo=Decimal(de), maximo=Decimal(a)
    )


def _decimal(
    ruta: str, etiqueta: str, unidad: str, ayuda: str = "", *, de: str = "0", a: int = 1000
) -> Campo:
    return Campo(
        _ruta(ruta), etiqueta, Tipo.DECIMAL, ayuda, unidad, minimo=Decimal(de), maximo=Decimal(a)
    )


def _si_no(ruta: str, etiqueta: str, ayuda: str = "") -> Campo:
    return Campo(_ruta(ruta), etiqueta, Tipo.SI_NO, ayuda)


def _opcion(ruta: str, etiqueta: str, opciones: tuple[tuple[str, str], ...], ayuda: str) -> Campo:
    return Campo(_ruta(ruta), etiqueta, Tipo.OPCION, ayuda, opciones=opciones)


def _varias(ruta: str, etiqueta: str, opciones: tuple[tuple[str, str], ...], ayuda: str) -> Campo:
    return Campo(_ruta(ruta), etiqueta, Tipo.VARIAS, ayuda, opciones=opciones)


def _lista(ruta: str, etiqueta: str, ayuda: str, tipo: Tipo = Tipo.LISTA) -> Campo:
    ejemplo = "012345678905\nMarca | Modelo" if tipo is Tipo.PRODUCTOS else "Ninguna por ahora"
    return Campo(_ruta(ruta), etiqueta, tipo, ayuda, ejemplo=ejemplo)


def _en(contexto: str, campo: Campo) -> Campo:
    return dataclasses.replace(campo, contexto=contexto)


def _de_enum(enum: type[StrEnum]) -> tuple[tuple[str, str], ...]:
    return tuple((m.value, textos.etiqueta(m)) for m in enum)


_AVISOS = (
    (TipoAviso.IMMEDIATE.value, "Al momento"),
    (TipoAviso.DIGEST.value, "En el resumen"),
    (TipoAviso.DASHBOARD.value, "Solo en el tablero"),
)
_DEMANDA = (
    (DemandaLocal.HIGH.value, "Alta"),
    (DemandaLocal.MEDIUM.value, "Media"),
    (DemandaLocal.LOW.value, "Baja"),
)
_CONDICIONES = tuple((c.value, textos.CONDICION.get(c.value, c.value)) for c in Condicion)


# --- 1. Qué comprar --------------------------------------------------------------------------


def _compra(c: Configuracion) -> Seccion:
    niveles = Tabla(
        ("Nivel", "Descuento real mínimo", "Ganancia mínima", "Cómo te avisa"),
        tuple(
            Fila(
                textos.etiqueta(n),
                (
                    (
                        _en(
                            textos.etiqueta(n),
                            _pct(
                                f"levels.thresholds.{n.value}.min_real_discount_pct",
                                "Descuento real mínimo",
                            ),
                        ),
                    ),
                    (
                        _en(
                            textos.etiqueta(n),
                            _pct(
                                f"levels.thresholds.{n.value}.min_adjusted_margin_pct",
                                "Ganancia mínima",
                            ),
                        ),
                    ),
                    (
                        _en(
                            textos.etiqueta(n),
                            _opcion(
                                f"levels.thresholds.{n.value}.alert", "Cómo te avisa", _AVISOS, ""
                            ),
                        ),
                    ),
                ),
                n.value,
            )
            for n in Nivel
        ),
    )
    horas = Tabla(
        ("Dato de existencia", "Alta hasta", "Media hasta", "Baja después de"),
        tuple(
            Fila(
                titulo,
                tuple(
                    (
                        _en(
                            titulo,
                            _decimal(
                                f"levels.confidence.{clave}.{campo}",
                                etiqueta,
                                "h",
                                de="0.5",
                                a=336,
                            ),
                        ),
                    )
                    for campo, etiqueta in (
                        ("exact_high_max_hours", "Confianza alta hasta"),
                        ("no_number_medium_max_hours", "Confianza media hasta"),
                        ("max_age_hours", "Confianza baja después de"),
                    )
                ),
            )
            for clave, titulo in (("normal", "Precio normal"), ("clearance", "En liquidación"))
        ),
    )
    return Seccion(
        "compra",
        "Qué comprar",
        "Cuánto descuento y cuánta ganancia pide cada nivel, y qué niveles te avisan.",
        "meta",
        _CONVIENE,
        "evaluacion",
        (
            Grupo(
                "Niveles",
                "Un artículo recibe el nivel más alto cuyos dos mínimos cumple. La ganancia es el "
                "margen ajustado: lo que queda después de comisiones, envío, impuestos, "
                "devoluciones y posibles bajas de precio, como porcentaje de lo que pagas.",
                (niveles,),
                "RN-009",
            ),
            Grupo(
                "Ganancia mínima por unidad",
                "Se pide la mayor de las dos. Con $10.00 y 10\u00a0%, un artículo de $520 tiene "
                "que dejar al menos $52.",
                (
                    _monto(
                        "levels.min_per_unit.amount",
                        "Ganancia mínima en dólares",
                        "Menos que esto por pieza no vale la pena, aunque el porcentaje sea alto.",
                        1000,
                    ),
                    _pct(
                        "levels.min_per_unit.pct_of_purchase_cost",
                        "Ganancia mínima como parte del costo",
                        "Protege en artículos caros, donde $10.00 es muy poco.",
                    ),
                ),
                "RN-009",
            ),
            Grupo(
                "Competencia y desempate",
                "",
                (
                    _pct(
                        "levels.cheaper_competition_pct",
                        "Competencia más barata",
                        "Si otro comercio lo vende hoy este porcentaje, o más, por debajo del "
                        "precio de Amazon, el nivel en Amazon baja uno.",
                    ),
                    _pct(
                        "levels.channel_tiebreak_pct",
                        "Empate entre Amazon y venta local",
                        "Si la ganancia de los dos canales difiere menos que esto, gana el que "
                        "rinde más al mes.",
                    ),
                ),
                "RN-002, RN-018",
            ),
            Grupo(
                "Confianza en que la tienda lo tenga",
                "Cuenta desde que se leyó la existencia. En tienda física se necesita confianza "
                "alta o media.",
                (
                    horas,
                    _decimal(
                        "levels.confidence.few_units_medium_max_hours",
                        "Cuando quedan pocas unidades, confianza media hasta",
                        "h",
                        "Con pocas piezas el dato envejece más rápido.",
                        de="0.5",
                        a=72,
                    ),
                ),
                "RN-007",
            ),
        ),
        (
            ("Descuento para Comprar ya", "levels.thresholds.COMPRAR_YA.min_real_discount_pct"),
            ("Ganancia para Comprar ya", "levels.thresholds.COMPRAR_YA.min_adjusted_margin_pct"),
            ("Ganancia mínima por pieza", "levels.min_per_unit.amount"),
        ),
    )


# --- 2. Descuentos ---------------------------------------------------------------------------


def _descuentos(c: Configuracion) -> Seccion:
    return Seccion(
        "descuentos",
        "Descuentos y precios",
        "Qué cuenta como un descuento de verdad y cuántos precios hacen falta para saberlo.",
        "porcentaje",
        _CONVIENE,
        "evaluacion",
        (
            Grupo(
                "Descuento real",
                "Es la rebaja contra el precio habitual, no contra el tachado de la tienda.",
                (
                    _pct(
                        "discount_quality.discard_below_pct",
                        "Descartar con menos de",
                        "Por debajo de este descuento el mercado ya está barato y el artículo se "
                        "descarta.",
                    ),
                    _pct(
                        "discount_quality.reference_only_below_pct",
                        "Solo de referencia con menos de",
                        "Entre el corte anterior y este queda en el tablero como referencia, sin "
                        "nivel ni aviso.",
                    ),
                    _decimal(
                        "discount_quality.inflated_factor",
                        "Precio de antes inflado",
                        "veces",
                        "Si el precio tachado pasa de estas veces el precio típico de la tienda, "
                        "se marca como inflado.",
                        de="1",
                        a=10,
                    ),
                ),
                "RN-003",
            ),
            Grupo(
                "Precio habitual",
                "Es el precio de referencia para calcular el descuento real.",
                (
                    _entero(
                        "price_reference.usual_window_days",
                        "Días que cuentan",
                        "días",
                        "Cuántos días hacia atrás se miran.",
                        de=7,
                    ),
                    _entero(
                        "price_reference.sufficient_history_observations",
                        "Precios necesarios",
                        "precios",
                        "Con menos precios guardados, el artículo va a revisión manual.",
                        a=60,
                    ),
                    _entero(
                        "price_reference.sufficient_history_days",
                        "En cuántos días distintos",
                        "días",
                        "Varios precios del mismo día no bastan.",
                        a=60,
                    ),
                    _entero(
                        "price_reference.clearance_episode_max_days",
                        "Liquidación: congelar el precio habitual hasta",
                        "días",
                        "Mientras dura una liquidación, el precio de antes no baja con ella.",
                        a=120,
                    ),
                ),
                "RN-002",
            ),
            Grupo(
                "Precios de comparación",
                "",
                (
                    _entero(
                        "price_reference.market_today_max_age_hours",
                        "Precio de mercado hoy: antigüedad máxima",
                        "h",
                        "Un precio más viejo ya no cuenta como el de hoy.",
                        de=6,
                        a=336,
                    ),
                    _entero(
                        "price_reference.store_typical_window_days",
                        "Precio típico de la tienda: días que cuentan",
                        "días",
                        "Contra este precio se revisa si el tachado está inflado.",
                        de=7,
                    ),
                    _entero(
                        "price_reference.amazon_min_window_days",
                        "Mínimo en Amazon: días que cuentan",
                        "días",
                        "El precio más bajo de esos días sirve para calcular la posible baja.",
                        de=7,
                    ),
                ),
                "RN-002, RN-003",
            ),
            Grupo(
                "Etiquetas de calidad del precio",
                "Dicen qué tan bueno es el precio para cualquier comprador. No cambian el nivel.",
                (
                    _pct(
                        "discount_quality.quality.good_offer_min_discount_pct",
                        "Buena oferta desde",
                        "Descuento real mínimo, estando además entre los más baratos.",
                    ),
                    _pct(
                        "discount_quality.quality.cheapest_tolerance_pct",
                        "Entre los más baratos",
                        "Hasta este porcentaje arriba del más barato de hoy.",
                        maximo=Decimal(50),
                    ),
                    _entero(
                        "discount_quality.quality.exceptional_min_history_days",
                        "Oferta excepcional: historial mínimo",
                        "días",
                        "Además, el precio tiene que ser menor que todos los de ese historial.",
                        de=7,
                    ),
                    _entero(
                        "discount_quality.quality.min_other_retailers",
                        "Comercios para comparar",
                        "comercios",
                        "Cuántos comercios, además del que lo vende, deben tener precio.",
                        a=7,
                    ),
                ),
                "RN-012",
            ),
        ),
        (
            ("Descartar con menos de", "discount_quality.discard_below_pct"),
            ("Días del precio habitual", "price_reference.usual_window_days"),
            ("Buena oferta desde", "discount_quality.quality.good_offer_min_discount_pct"),
        ),
    )


# --- 3. Costos e impuestos -------------------------------------------------------------------


def _costos(c: Configuracion) -> Seccion:
    pesos = Tabla(
        ("Peso del paquete", "Hasta", "Envío", "Empaque"),
        (
            *(
                Fila(
                    f"Rango {i + 1}",
                    (
                        (
                            Campo(
                                ("shipping", "weight_bands", i, "max_kg"),
                                "Peso máximo",
                                Tipo.DECIMAL,
                                unidad="kg",
                                minimo=Decimal("0.1"),
                                maximo=Decimal(70),
                                contexto=f"Rango {i + 1}",
                            ),
                        ),
                        *(
                            (
                                Campo(
                                    ("shipping", "weight_bands", i, campo),
                                    etiqueta,
                                    Tipo.MONTO,
                                    minimo=Decimal(0),
                                    maximo=Decimal(500),
                                    contexto=f"Rango {i + 1}",
                                ),
                            )
                            for campo, etiqueta in (("shipping", "Envío"), ("packaging", "Empaque"))
                        ),
                    ),
                )
                for i in range(len(c.shipping.weight_bands))
            ),
            Fila(
                "Sin peso",
                (
                    ("Estimado",),
                    (
                        _en(
                            "Sin peso", _monto("shipping.unknown_weight.shipping", "Envío", "", 500)
                        ),
                    ),
                    (
                        _en(
                            "Sin peso",
                            _monto("shipping.unknown_weight.packaging", "Empaque", "", 500),
                        ),
                    ),
                ),
            ),
        ),
    )
    ubicaciones = Coleccion(
        _ruta("taxes.locations"),
        "Ubicación",
        "El código de la ubicación en minúsculas, por ejemplo chula_vista.",
        r"[a-z0-9]+([_\-][a-z0-9]+)*",
        "chula_vista",
        (
            Campo(
                ("rate_pct",),
                "Tasa",
                Tipo.PORCENTAJE,
                unidad="%",
                minimo=Decimal(0),
                maximo=Decimal(20),
            ),
            Campo(("source",), "Fuente", Tipo.TEXTO, "De dónde sale la tasa, por ejemplo CDTFA."),
            Campo(("effective_date",), "Vigente desde", Tipo.FECHA),
        ),
        tuple(c.taxes.locations),
        vacia="Sin ubicaciones: todas usan la tasa general.",
    )
    return Seccion(
        "costos",
        "Costos e impuestos",
        "Envío, empaque, impuesto y otros costos que se restan de la ganancia.",
        "recibo",
        _QUEDA,
        "evaluacion",
        (
            Grupo(
                "Envío al cliente",
                "Lo que cuesta mandar una venta de Amazon según el peso. Arriba del último rango, "
                "el envío se cotiza a mano.",
                (pesos,),
                "RN-006",
            ),
            Grupo(
                "Impuesto de compra",
                "",
                (
                    _pct(
                        "taxes.fallback_rate_pct",
                        "Tasa general",
                        "Se usa cuando la tienda no tiene una ubicación cargada.",
                        maximo=Decimal(20),
                    ),
                    _si_no(
                        "taxes.private_sellers_exempt",
                        "Particulares sin impuesto",
                        "Las compras a una persona no pagan impuesto de venta.",
                    ),
                    ubicaciones,
                ),
                "RN-001",
            ),
            Grupo(
                "Otros costos",
                "",
                (
                    _monto(
                        "shipping.shipping_to_me_default",
                        "Envío hacia ti",
                        "Lo que pagas por pieza para que la tienda te lo mande, si la oferta no lo "
                        "dice.",
                        500,
                    ),
                    _monto(
                        "amazon.other_selling_costs",
                        "Otros costos por venta en Amazon",
                        "Cualquier costo fijo por pieza que quieras restar siempre.",
                        500,
                    ),
                ),
                "RN-001",
            ),
        ),
        (
            ("Impuesto general", "taxes.fallback_rate_pct"),
            ("Envío del primer rango", "shipping.weight_bands.0.shipping"),
            ("Envío sin peso", "shipping.unknown_weight.shipping"),
        ),
    )


# --- 4. Por categoría ------------------------------------------------------------------------


def _comision(categoria: str, titulo: str, valor: object) -> Celda:
    base = f"categories.{categoria}.commission"
    if isinstance(valor, ComisionFija):
        return (_en(titulo, _pct(f"{base}.rate_pct", "Comisión de Amazon")),)
    if isinstance(valor, ComisionConUmbral):
        return (
            _en(titulo, _pct(f"{base}.rate_pct_at_or_below", "Comisión hasta el umbral")),
            "hasta",
            _en(titulo, _monto(f"{base}.threshold", "Umbral de la comisión")),
            "y",
            _en(titulo, _pct(f"{base}.rate_pct_above", "Comisión arriba del umbral")),
            "arriba",
        )
    if isinstance(valor, ComisionPorTramos):
        partes: list[str | Campo] = []
        for i, tramo in enumerate(valor.tiers):
            ruta: Ruta = ("categories", categoria, "commission", "tiers", i)
            if i:
                partes.append("y")
            partes.append(
                Campo(
                    (*ruta, "rate_pct"),
                    f"Comisión del tramo {i + 1}",
                    Tipo.PORCENTAJE,
                    unidad="%",
                    minimo=Decimal(0),
                    maximo=Decimal(100),
                    contexto=titulo,
                )
            )
            if tramo.up_to is None:
                partes.append("del resto")
                continue
            partes.append("hasta")
            partes.append(
                Campo(
                    (*ruta, "up_to"),
                    f"Límite del tramo {i + 1}",
                    Tipo.MONTO,
                    minimo=Decimal(0),
                    maximo=Decimal(100_000),
                    contexto=titulo,
                )
            )
        return tuple(partes)
    return ("Sin comisión conocida",)


def _minimo_de_comision(c: Configuracion) -> str:
    """El mínimo que cobra Amazon por pieza, si es el mismo en todas las categorías."""
    minimos = {getattr(v.commission, "min_per_unit", None) for v in c.categories.values()} - {None}
    return f", con un mínimo de ${minimos.pop():,.2f} por pieza" if len(minimos) == 1 else ""


def _devolucion(categoria: str, titulo: str, valor: object) -> Celda:
    if isinstance(valor, TasaPropia):
        return (_en(titulo, _pct(f"categories.{categoria}.return_rate.rate_pct", "Devoluciones")),)
    if isinstance(valor, TasaAsignada):
        return (f"La de {textos.etiqueta(valor.from_category)}",)
    return ("Sin tasa conocida",)


def _categorias(c: Configuracion) -> Seccion:
    costos = Tabla(
        ("Categoría", "Comisión de Amazon", "Devoluciones", "Se pierde por devolución"),
        tuple(
            Fila(
                textos.etiqueta(k),
                (
                    _comision(k.value, textos.etiqueta(k), v.commission),
                    _devolucion(k.value, textos.etiqueta(k), v.return_rate),
                    (
                        _en(
                            textos.etiqueta(k),
                            _pct(f"categories.{k.value}.return_loss_pct", "Pérdida por devolución"),
                        ),
                    ),
                ),
            )
            for k, v in c.categories.items()
        ),
    )
    demanda = Tabla(
        (
            "Categoría",
            "Demanda local",
            "Productos en la categoría de Amazon",
            "Restringida en Amazon",
            "Riesgo de procedencia",
        ),
        tuple(
            Fila(
                textos.etiqueta(k),
                (
                    (
                        _en(
                            textos.etiqueta(k),
                            _opcion(
                                f"categories.{k.value}.initial_local_demand",
                                "Demanda local",
                                _DEMANDA,
                                "",
                            ),
                        ),
                    ),
                    (
                        Campo(
                            ("categories", k.value, "main_category_size"),
                            "Productos en la categoría",
                            Tipo.ENTERO,
                            minimo=Decimal(1),
                            maximo=Decimal(2_000_000_000),
                            opcional=True,
                            contexto=textos.etiqueta(k),
                        ),
                    ),
                    (
                        _en(
                            textos.etiqueta(k),
                            _si_no(f"categories.{k.value}.amazon_restricted", "Restringida"),
                        ),
                    ),
                    (
                        _en(
                            textos.etiqueta(k),
                            _si_no(
                                f"categories.{k.value}.provenance_risk", "Riesgo de procedencia"
                            ),
                        ),
                    ),
                ),
            )
            for k in c.categories
        ),
    )
    primera, suya = next(iter(c.categories.items()))
    en_ella = f"en {textos.etiqueta(primera).lower()}"
    ruta = f"categories.{primera.value}"
    destacados = []
    if isinstance(suya.commission, ComisionFija):
        destacados.append((f"Comisión {en_ella}", f"{ruta}.commission.rate_pct"))
    if isinstance(suya.return_rate, TasaPropia):
        destacados.append((f"Devoluciones {en_ella}", f"{ruta}.return_rate.rate_pct"))
    destacados.append(("Pierdes en cada devolución", f"{ruta}.return_loss_pct"))
    return Seccion(
        "categorias",
        "Por categoría",
        "Comisión de Amazon, devoluciones y demanda local de cada tipo de artículo.",
        "etiqueta",
        _QUEDA,
        "evaluacion",
        (
            Grupo(
                "Comisión y devoluciones",
                f"Amazon cobra la comisión sobre el precio de venta{_minimo_de_comision(c)}. La "
                "pérdida es la parte del costo que no recuperas cuando te devuelven algo.",
                (costos,),
                "RN-005, RN-006",
            ),
            Grupo(
                "Demanda y riesgos",
                "La demanda local es la de arranque; cambia sola con tus ventas reales. Sin el "
                "tamaño de la categoría, la demanda en Amazon queda como desconocida. Lo "
                "restringido no se vende en Amazon. Con riesgo de procedencia, lo comprado a un "
                "particular o a un vendedor externo va a revisión.",
                (demanda,),
                "RN-004, RN-015, RN-017",
            ),
        ),
        tuple(destacados),
    )


# --- 5. Amazon -------------------------------------------------------------------------------


def _amazon(c: Configuracion) -> Seccion:
    dias = Tabla(
        ("Venta", "Ranking en su categoría", "Días para venderlo"),
        (
            Fila(
                "Rápida",
                (
                    (
                        "menor que",
                        _en(
                            "Venta rápida",
                            _entero(
                                "amazon.sale_days_by_rank.fast_below_rank",
                                "Ranking menor que",
                                "",
                                a=10_000_000,
                            ),
                        ),
                    ),
                    (
                        _en(
                            "Venta rápida",
                            _entero("amazon.sale_days_by_rank.fast_days", "Días", "días"),
                        ),
                    ),
                ),
            ),
            Fila(
                "Media",
                (
                    (
                        "hasta",
                        _en(
                            "Venta media",
                            _entero(
                                "amazon.sale_days_by_rank.medium_up_to_rank",
                                "Ranking hasta",
                                "",
                                a=10_000_000,
                            ),
                        ),
                    ),
                    (
                        _en(
                            "Venta media",
                            _entero("amazon.sale_days_by_rank.medium_days", "Días", "días"),
                        ),
                    ),
                ),
            ),
            Fila(
                "Lenta",
                (
                    ("más alto",),
                    (
                        _en(
                            "Venta lenta",
                            _entero("amazon.sale_days_by_rank.slow_days", "Días", "días"),
                        ),
                    ),
                ),
            ),
        ),
    )
    return Seccion(
        "amazon",
        "Amazon",
        "Demanda, días de venta y de pago, posible baja de precio y tope de la primera compra.",
        "carrito",
        _QUEDA,
        "evaluacion",
        (
            Grupo(
                "Tu cuenta",
                "",
                (
                    _opcion(
                        "general.amazon_account",
                        "Tipo de cuenta",
                        (
                            (CuentaAmazon.NEW.value, "Nueva"),
                            (CuentaAmazon.ESTABLISHED.value, "Con historial"),
                        ),
                        "Con una cuenta nueva, Amazon tarda más en pagarte.",
                    ),
                    _entero(
                        "amazon.payment_days.new", "Días de pago con cuenta nueva", "días", de=0
                    ),
                    _entero(
                        "amazon.payment_days.established",
                        "Días de pago con historial",
                        "días",
                        de=0,
                    ),
                ),
                "RN-005",
            ),
            Grupo(
                "Demanda suficiente",
                "Sin demanda suficiente, el canal de Amazon se cierra para ese artículo.",
                (
                    _pct(
                        "amazon.demand.category_rank_pct",
                        "Ranking dentro del",
                        "Un 0.5\u00a0% de una categoría de 33 millones de productos pide un "
                        "ranking de 168,440 o mejor.",
                        maximo=Decimal(20),
                    ),
                    _entero(
                        "amazon.demand.subcategory_max_rank",
                        "Relojes y joyería: ranking de la subcategoría",
                        "",
                        "Se pide estar entre los primeros de su subcategoría.",
                        a=100_000,
                    ),
                    _entero(
                        "amazon.demand.max_new_sellers",
                        "Vendedores como máximo",
                        "vendedores",
                        "Con más vendedores de producto nuevo, la demanda no alcanza.",
                        de=0,
                        a=1000,
                    ),
                    _pct(
                        "amazon.demand.worsening_pct",
                        "Demanda a la baja",
                        "Se marca cuando el ranking empeora este porcentaje, o más, contra el de "
                        "antes.",
                    ),
                    _entero(
                        "amazon.demand.rank_window_days",
                        "Promediar el ranking de",
                        "días",
                        a=60,
                    ),
                    _entero(
                        "amazon.demand.trend_lookback_days",
                        "Comparar contra hace",
                        "días",
                        a=180,
                    ),
                ),
                "RN-004",
            ),
            Grupo(
                "En cuánto se vende",
                "Los días de venta y de pago cuentan para el rendimiento al mes.",
                (dias,),
                "RN-005",
            ),
            Grupo(
                "Posible baja de precio",
                "Se resta de la ganancia por si el precio cae antes de vender.",
                (
                    _pct(
                        "amazon.drop_penalty.drop_weight_pct",
                        "Parte de la baja que se resta",
                        "Sobre la diferencia entre el precio de venta y el mínimo reciente en "
                        "Amazon.",
                    ),
                    _pct(
                        "amazon.drop_penalty.without_minimum_pct",
                        "Sin mínimo conocido, restar",
                        "Del precio de venta, cuando no hay historial de Amazon.",
                    ),
                ),
                "RN-005",
            ),
            Grupo(
                "Primera compra",
                "Cuántas piezas comprar la primera vez de un artículo que nunca has vendido.",
                (
                    _entero("amazon.first_purchase_cap.units", "Tope normal", "piezas", a=100),
                    _entero(
                        "amazon.first_purchase_cap.boosted_units",
                        "Tope en los mejores casos",
                        "piezas",
                        "Aplica con un nivel de la lista y un ranking mejor que el de abajo.",
                        a=100,
                    ),
                    _varias(
                        "amazon.first_purchase_cap.boosted_levels",
                        "Niveles con el tope mayor",
                        _de_enum(Nivel),
                        "",
                    ),
                    _entero(
                        "amazon.first_purchase_cap.boosted_below_rank",
                        "Con un ranking menor que",
                        "",
                        a=10_000_000,
                    ),
                    _entero(
                        "amazon.max_units_without_monthly_sales",
                        "Sin dato de ventas al mes",
                        "piezas",
                        "Tope cuando no se sabe cuántas se venden al mes.",
                        a=100,
                    ),
                ),
                "RN-005",
            ),
        ),
        (
            ("Amazon te paga en", f"amazon.payment_days.{c.general.amazon_account.value}"),
            ("Primera compra, hasta", "amazon.first_purchase_cap.units"),
            ("En los mejores casos", "amazon.first_purchase_cap.boosted_units"),
        ),
    )


# --- 6. Venta local --------------------------------------------------------------------------


def _venta_local(c: Configuracion) -> Seccion:
    ciudades = Tabla(
        ("Ciudad", "Distancia", "Tiempo", "Cuenta como zona de venta"),
        tuple(
            Fila(
                clave.replace("_", " ").title(),
                (
                    (
                        _en(
                            clave.replace("_", " ").title(),
                            _decimal(
                                f"private_sellers.cities.{clave}.pickup_km", "Distancia", "km"
                            ),
                        ),
                    ),
                    (
                        _en(
                            clave.replace("_", " ").title(),
                            _decimal(
                                f"private_sellers.cities.{clave}.pickup_hours", "Tiempo", "h", a=24
                            ),
                        ),
                    ),
                    (
                        _en(
                            clave.replace("_", " ").title(),
                            _si_no(
                                f"private_sellers.cities.{clave}.in_local_sale_zone",
                                "Zona de venta",
                            ),
                        ),
                    ),
                ),
            )
            for clave in c.private_sellers.cities
        ),
    )
    grupos = [
        Grupo(
            "Precio de venta",
            "Si no capturaste un estimado tuyo, el precio local sale del precio de mercado.",
            (
                _pct(
                    "local_sale.market_today_pct",
                    "Vender al",
                    "Del precio de mercado de hoy.",
                ),
                _pct(
                    "local_sale.negotiation_pct",
                    "Regateo",
                    "Lo que baja el precio al cerrar el trato.",
                ),
                _pct(
                    "local_sale.return_rate_pct",
                    "Devoluciones en venta local",
                    "Normalmente 0\u00a0%: el comprador revisa el artículo al recibirlo.",
                ),
                _entero(
                    "local_sale.payment_days",
                    "Días para cobrar",
                    "días",
                    "0 si te pagan al entregar.",
                    de=0,
                ),
            ),
            "RN-016",
        ),
        Grupo(
            "Cuánto tarda en venderse",
            "Depende de la demanda local de la categoría.",
            (
                _entero(
                    "local_sale.demand.days_per_unit_high", "Con demanda alta", "días por pieza"
                ),
                _entero(
                    "local_sale.demand.days_per_unit_medium", "Con demanda media", "días por pieza"
                ),
                _entero(
                    "local_sale.demand.competition_threshold",
                    "Muchas publicaciones iguales",
                    "anuncios",
                    "Con más anuncios que estos, la demanda baja un escalón.",
                    de=0,
                    a=500,
                ),
            ),
            "RN-017",
        ),
        Grupo(
            "Traslado y tu tiempo",
            "Se resta de la ganancia en venta local y en los viajes a tienda.",
            (
                _monto(
                    "local_sale.transport.cost_per_km",
                    "Costo por kilómetro",
                    "Gasolina y desgaste del coche.",
                    20,
                ),
                _monto(
                    "local_sale.transport.hour_value",
                    "Lo que vale tu hora",
                    "También cuenta la espera en la garita.",
                    1000,
                ),
                _monto(
                    "local_sale.transport.fixed_costs",
                    "Costos fijos por viaje",
                    "Estacionamiento o cuotas.",
                    1000,
                ),
                _decimal(
                    "local_sale.transport.default_delivery_km",
                    "Entrega: distancia",
                    "km",
                    "Lo que recorres, ida y vuelta, para entregar una venta.",
                ),
                _decimal(
                    "local_sale.transport.default_delivery_hours", "Entrega: tiempo", "h", a=24
                ),
            ),
            "RN-008",
        ),
        Grupo(
            "Artículos usados",
            "",
            (
                _pct(
                    "local_sale.used_reference_value_pct",
                    "Vender un usado al",
                    "De su valor de referencia.",
                ),
                _entero(
                    "local_sale.used.min_comparables",
                    "Anuncios parecidos necesarios",
                    "anuncios",
                    "Con menos, no hay valor de referencia y va a revisión manual.",
                    a=50,
                ),
                _pct(
                    "local_sale.used.asking_price_factor_pct",
                    "Si solo hay precios pedidos, tomar el",
                    "La gente pide más de lo que al final cobra.",
                ),
            ),
            "RN-014, RN-016",
        ),
        Grupo(
            "Recoger con un particular",
            "Distancia y tiempo desde la garita para ir por la compra a cada ciudad.",
            (ciudades,),
            "RN-008",
        ),
    ]
    if c.records is not None:
        grupos.append(
            Grupo(
                "Aprender de tus ventas",
                "Con suficientes ventas registradas, la demanda de la categoría se recalcula con "
                "tus días reales.",
                (
                    _entero(
                        "records.local_recalibration.min_sales",
                        "Ventas para empezar a recalcular",
                        "ventas",
                        a=100,
                    ),
                    _entero(
                        "records.local_recalibration.high_max_days",
                        "Demanda alta si se vende en",
                        "días o menos",
                    ),
                    _entero(
                        "records.local_recalibration.medium_max_days",
                        "Demanda media si se vende en",
                        "días o menos",
                    ),
                ),
                "RN-017",
            )
        )
    return Seccion(
        "venta-local",
        "Venta local",
        "A cuánto vendes, cuánto tarda y lo que cuestan tu coche y tu tiempo.",
        "trato",
        _QUEDA,
        "evaluacion",
        tuple(grupos),
        (
            ("Vendes al, del precio de hoy", "local_sale.market_today_pct"),
            ("Lo que vale tu hora", "local_sale.transport.hour_value"),
            ("Costo por kilómetro", "local_sale.transport.cost_per_km"),
        ),
    )


# --- 7. Viajes -------------------------------------------------------------------------------


def _viajes(c: Configuracion) -> Seccion:
    zonas = Tabla(
        ("Zona", "Distancia desde la garita", "Ganancia mínima del viaje"),
        (
            Fila(
                "Zona 1",
                (
                    (
                        "hasta",
                        _en("Zona 1", _decimal("trips.zones.zone1_max_km", "Distancia", "km")),
                    ),
                    (_en("Zona 1", _monto("trips.zone_min_profit.ZONA_1", "Ganancia mínima")),),
                ),
            ),
            Fila(
                "Zona 2",
                (
                    (
                        "hasta",
                        _en("Zona 2", _decimal("trips.zones.zone2_max_km", "Distancia", "km")),
                    ),
                    (_en("Zona 2", _monto("trips.zone_min_profit.ZONA_2", "Ganancia mínima")),),
                ),
            ),
            Fila(
                "Lejos",
                (
                    ("más lejos",),
                    (_en("Lejos", _monto("trips.zone_min_profit.LEJOS", "Ganancia mínima")),),
                ),
            ),
        ),
    )
    return Seccion(
        "viajes",
        "Viajes",
        "Cuánto tiene que dejar un viaje para que valga la pena cruzar.",
        "coche",
        _VIAJES_Y_AVISOS,
        "viajes",
        (
            Grupo(
                "Cuándo conviene ir",
                "El viaje se recomienda si la ganancia de todo lo que comprarías, menos el "
                "traslado, llega al mínimo de su zona.",
                (zonas,),
                "RN-008",
            ),
            Grupo(
                "Tiempo del viaje",
                "",
                (
                    _decimal(
                        "trips.border_wait_hours",
                        "Espera en la garita",
                        "h",
                        "Ida y vuelta, en promedio.",
                        a=24,
                    ),
                    _decimal("trips.hours_per_store", "Tiempo dentro de cada tienda", "h", a=24),
                    _decimal(
                        "trips.extra_store_km",
                        "Por cada tienda más: distancia",
                        "km",
                        "Lo que se agrega al viaje por parar en otra tienda.",
                    ),
                    _decimal("trips.extra_store_hours", "Por cada tienda más: tiempo", "h", a=24),
                ),
                "RN-008",
            ),
            Grupo(
                "Límites",
                "",
                (
                    _entero("trips.max_stores", "Tiendas por viaje", "tiendas", a=12),
                    _entero(
                        "trips.max_candidate_stores",
                        "Tiendas para armar el plan",
                        "tiendas",
                        "Con más tiendas el plan se busca entre más combinaciones y tarda más.",
                        a=16,
                    ),
                    _entero(
                        "trips.wait_days.normal",
                        "Esperar a que se junten más compras",
                        "días",
                        "Una tienda que hoy no paga el viaje espera estos días por si aparece algo "
                        "más cerca.",
                        a=30,
                    ),
                    _entero(
                        "trips.wait_days.clearance",
                        "Esperar si está en liquidación",
                        "días",
                        a=30,
                    ),
                ),
                "RN-008",
            ),
            Grupo(
                "Llamar antes de salir",
                "Te pide llamar a la tienda cuando el viaje deja mucho o la existencia no es "
                "segura.",
                (
                    _monto("trips.call.min_profit", "Llamar si el viaje deja", ""),
                    _monto(
                        "trips.call.min_profit_medium",
                        "Con confianza media, llamar si deja",
                        "Con confianza media basta una ganancia menor para que valga la llamada.",
                    ),
                    _decimal(
                        "trips.call_confirmation_hours",
                        "La confirmación vale",
                        "h",
                        "Después de este tiempo hay que volver a llamar.",
                        de="0.5",
                        a=48,
                    ),
                ),
                "RN-007",
            ),
        ),
        (
            ("Mínimo en Zona 1", "trips.zone_min_profit.ZONA_1"),
            ("Mínimo en Zona 2", "trips.zone_min_profit.ZONA_2"),
            ("Mínimo lejos", "trips.zone_min_profit.LEJOS"),
        ),
    )


# --- 8. Tiendas ------------------------------------------------------------------------------


def _tiendas(c: Configuracion) -> Seccion:
    comercios = tuple(
        (codigo, textos.comercio(codigo))
        for codigo, r in c.retailers.items()
        if not r.amazon_listing
    )
    tiendas = Coleccion(
        ("stores",),
        "Tienda",
        "El número de la tienda, tal como sale en las ofertas. Por ejemplo, 1034 es Otay Mesa.",
        r"[a-z0-9]+([_\-][a-z0-9]+)*",
        "1034",
        (
            Campo(("retailer",), "Comercio", Tipo.OPCION, opciones=comercios),
            Campo(
                ("garita_km",),
                "De la garita",
                Tipo.DECIMAL,
                "Kilómetros de la garita a la tienda. Decide la zona.",
                "km",
                Decimal(0),
                Decimal(1000),
                opcional=True,
            ),
            Campo(
                ("trip_km",),
                "Ida y vuelta",
                Tipo.DECIMAL,
                "Kilómetros de todo el viaje, desde tu casa y de regreso.",
                "km",
                Decimal(0),
                Decimal(2000),
                opcional=True,
            ),
            Campo(
                ("trip_drive_hours",),
                "Manejando",
                Tipo.DECIMAL,
                "Horas al volante de todo el viaje, sin la espera en la garita.",
                "h",
                Decimal(0),
                Decimal(48),
                opcional=True,
            ),
            Campo(
                ("max_units_per_customer",),
                "Máximo por cliente",
                Tipo.ENTERO,
                "Piezas que te dejan comprar. Vacío si no hay límite.",
                "piezas",
                Decimal(1),
                Decimal(100),
                opcional=True,
            ),
        ),
        tuple(c.stores),
        nuevas=2,
        vacia="Todavía no hay tiendas. Sin su distancia, los viajes no se pueden calcular.",
    )
    grupos = [
        Grupo(
            "Tus tiendas",
            "Con la distancia de cada tienda el tablero calcula si conviene el viaje. Se necesitan "
            "las tres medidas.",
            (tiendas,),
            "RN-008",
        )
    ]
    if c.records is not None:
        grupos.append(
            Grupo(
                "Lo que aprende de tus visitas",
                "Si una tienda te falla seguido, baja la confianza en lo que dice tener.",
                (
                    _entero(
                        "records.store_history.min_visits",
                        "Visitas para empezar a contar",
                        "visitas",
                        a=50,
                    ),
                    _entero(
                        "records.store_history.last_n",
                        "Mirar las últimas",
                        "visitas",
                        a=50,
                    ),
                    _entero(
                        "records.store_history.failures_to_downgrade",
                        "Bajar la confianza con",
                        "fallas",
                        "Una falla es no encontrar el artículo.",
                        a=50,
                    ),
                    _entero(
                        "records.store_history.hits_to_recover",
                        "Recuperarla con",
                        "aciertos seguidos",
                        a=50,
                    ),
                    _entero(
                        "records.store_history.price_mismatch_to_alert",
                        "Avisar de precios distintos con",
                        "visitas",
                        "Cuando en la tienda el precio no era el anunciado.",
                        a=50,
                    ),
                ),
                "RN-007",
            )
        )
    return Seccion(
        "tiendas",
        "Tiendas",
        "Tus sucursales con su distancia, y cómo aprende de tus visitas.",
        "tiendas",
        _VIAJES_Y_AVISOS,
        "viajes",
        tuple(grupos),
        (
            ("Con su distancia", "stores"),
            ("Visitas que cuentan", "records.store_history.last_n"),
            ("Bajar la confianza con", "records.store_history.failures_to_downgrade"),
        ),
    )


# --- 9. Avisos -------------------------------------------------------------------------------


def _avisos(c: Configuracion) -> Seccion:
    return Seccion(
        "avisos",
        "Avisos",
        "A qué hora llega el resumen y cuándo se repite un aviso en Telegram.",
        "campana",
        _VIAJES_Y_AVISOS,
        "avisos",
        (
            Grupo(
                "Resumen",
                "Junta lo que no te avisa al momento.",
                (
                    Campo(
                        _ruta("alerts.digest_times"),
                        "Horas del resumen",
                        Tipo.HORAS,
                        "Hora de Tijuana. Deja vacía la que no quieras usar.",
                        minimo=Decimal(1),
                        maximo=Decimal(4),
                    ),
                ),
                "RN-009",
            ),
            Grupo(
                "Repetir un aviso",
                "La misma oferta no se avisa dos veces, salvo que suba de nivel o baje de precio.",
                (
                    _decimal(
                        "alerts.no_repeat_hours",
                        "No repetir en",
                        "h",
                        de="1",
                        a=720,
                    ),
                    _pct(
                        "alerts.price_drop_pct",
                        "Volver a avisar si el precio baja",
                        "Esta baja, o más, desde el último aviso.",
                    ),
                ),
                "RN-009",
            ),
            Grupo(
                "Muchos avisos juntos",
                "Si pasan del máximo, los demás llegan en un solo mensaje.",
                (
                    _entero("alerts.grouping.max_per_window", "Avisos al momento", "avisos", a=100),
                    _entero(
                        "alerts.grouping.window_minutes",
                        "En cuánto tiempo",
                        "min",
                        de=5,
                        a=1440,
                    ),
                ),
                "RN-009",
            ),
        ),
        (
            ("Horas del resumen", "alerts.digest_times"),
            ("No repetir en", "alerts.no_repeat_hours"),
            ("Avisar si el precio baja", "alerts.price_drop_pct"),
        ),
    )


# --- Comercios -------------------------------------------------------------------------------


def esta_preparado(c: Configuracion, codigo: str) -> bool:
    """Si OIP ya sabe leer ese comercio por un servicio externo: SerpApi o, para la ficha de
    Amazon, Keepa. Solo uno preparado se puede encender desde el tablero (DEC-367)."""
    if c.acquisition is None:
        return False
    if c.retailers[codigo].amazon_listing:
        return c.acquisition.amazon.source is not None
    return codigo in (c.acquisition.tracking.sources or {})


def _que_gasta(c: Configuracion, a: Adquisicion, codigo: str) -> str:
    if c.retailers[codigo].amazon_listing:
        return "Lee la ficha con Keepa: necesita un plan pagado y su llave en tu PC."
    fuente = (a.tracking.sources or {}).get(codigo)
    if fuente is None:
        return "Todavía no está preparado: si lo apagas, aquí ya no se puede encender."
    return f"Lee los precios con SerpApi: hasta {fuente.daily_cap} consultas al día."


def _comercios(c: Configuracion, a: Adquisicion) -> Seccion:
    visibles = [k for k, r in c.retailers.items() if esta_preparado(c, k) or r.active]
    grupos = [
        Grupo(
            textos.comercio(codigo),
            "",
            (
                Campo(
                    ("retailers", codigo, "active"),
                    "Encendido",
                    Tipo.SI_NO,
                    _que_gasta(c, a, codigo),
                    contexto=textos.comercio(codigo),
                ),
                Campo(
                    ("retailers", codigo, "terms_reviewed_on"),
                    "Fecha en que revisaste sus términos",
                    Tipo.FECHA,
                    "Lee sus términos de uso antes de encenderlo. Sin esta fecha no se enciende.",
                    opcional=True,
                    contexto=textos.comercio(codigo),
                ),
            ),
            "RN-010",
        )
        for codigo in visibles
    ]
    faltan = [textos.comercio(k) for k in c.retailers if k not in visibles]
    if faltan:
        grupos.append(
            Grupo(
                "Todavía no están listos",
                f"{', '.join(faltan)}. Falta conectar de dónde se leen sus precios.",
                (),
                "RN-010",
            )
        )
    return Seccion(
        "comercios",
        "Comercios",
        "En qué comercios busca OIP. Al encender uno empieza a gastar consultas.",
        "buscar",
        _BUSCA,
        "busqueda",
        tuple(grupos),
        tuple((f"{textos.comercio(k)} encendido", f"retailers.{k}.active") for k in visibles[:3]),
        regresa=False,
    )


# --- 10. Búsqueda automática -----------------------------------------------------------------


def _si_esta_apagado(c: Configuracion, codigo: str) -> str:
    return "" if c.retailers[codigo].active else " Se usa cuando el comercio esté encendido."


def _como_se_descubre(c: Configuracion, codigo: str, d: Descubrimiento) -> str:
    quien = (
        "SerpApi busca ofertas una vez al día por categoría"
        if d.source == "serpapi"
        else "La tarea de Chrome lee las páginas de ofertas"
    )
    respaldo = (
        ""
        if d.backup_from_hour is None
        else " Si hoy no leyó una categoría, SerpApi la busca una vez."
    )
    return (
        f"{quien}; aquí decides desde qué descuento y entre qué precios vale la pena seguirlas."
        + respaldo
        + _si_esta_apagado(c, codigo)
    )


def _busqueda(c: Configuracion, a: Adquisicion) -> Seccion:
    grupos: list[Grupo] = []
    categorias = tuple((k, t) for k, t in _de_enum(Categoria) if k in c.categories)
    for codigo, d in a.discovery.items():
        comercio = textos.comercio(codigo)
        grupos.append(
            Grupo(
                f"Descubrir ofertas en {comercio}",
                _como_se_descubre(c, codigo, d),
                (
                    _pct(
                        f"acquisition.discovery.{codigo}.prefilter_min_discount_pct",
                        "Descuento anunciado mínimo",
                        "Un artículo con menos descuento no se muestra, no se sigue ni se evalúa. "
                        "Vale para todas las categorías y aplica en cuanto guardas.",
                        contexto=comercio,
                    ),
                    *(
                        _monto(
                            f"acquisition.discovery.{codigo}.{nombre}",
                            etiqueta,
                            "Precio actual por pieza, en dólares. Fuera del rango, un artículo no "
                            "se muestra ni se sigue. Vacío = sin límite.",
                            opcional=True,
                            contexto=comercio,
                        )
                        for nombre, etiqueta in (
                            ("min_price", "Precio mínimo por pieza"),
                            ("max_price", "Precio máximo por pieza"),
                        )
                    ),
                    *(
                        ()
                        if d.default_category is None
                        else (
                            Campo(
                                ("acquisition", "discovery", codigo, "default_category"),
                                "Si la página no dice la categoría, usar",
                                Tipo.OPCION,
                                "Decide qué comisión y devoluciones se usan al calcular la "
                                "ganancia. No decide si el artículo se sigue.",
                                opciones=categorias,
                                contexto=comercio,
                            ),
                        )
                    ),
                    # Solo SerpApi busca por categoría (DEC-382); Chrome lee páginas fijas.
                    *(
                        ()
                        if d.source == "external" and d.backup_from_hour is None
                        else (
                            Campo(
                                ("acquisition", "discovery", codigo, "categories"),
                                "Categorías que SerpApi busca",
                                Tipo.VARIAS,
                                "Cada una gasta una consulta al día.",
                                opciones=categorias,
                                contexto=comercio,
                            ),
                        )
                    ),
                    *(
                        ()
                        if d.backup_from_hour is None
                        else (
                            Campo(
                                ("acquisition", "discovery", codigo, "backup_from_hour"),
                                "SerpApi busca lo que falte desde las",
                                Tipo.ENTERO,
                                "De 0 a 23. Antes de esa hora se apartan esas consultas y no se "
                                "usan para ratificar precios.",
                                "h",
                                minimo=Decimal(0),
                                maximo=Decimal(23),
                                contexto=comercio,
                            ),
                        )
                    ),
                ),
                "RN-003, RN-010",
            )
        )
    grupos.append(
        Grupo(
            "Ofertas que ya no aparecen",
            "Pasan a histórico: salen de las listas y de la búsqueda de precios, sin borrarse. "
            "Si vuelven a aparecer, regresan solas.",
            (
                Campo(
                    ("acquisition", "offer_expiry_days"),
                    "Pasar a histórico después de",
                    Tipo.ENTERO,
                    "Solo si además su página de ofertas se volvió a leer completa. Vacío = 3. "
                    "Las ofertas del día pasan al día siguiente.",
                    "días",
                    minimo=Decimal(1),
                    maximo=Decimal(14),
                    opcional=True,
                ),
            ),
            "RN-010",
        )
    )
    seguimiento: list[Campo] = [
        _entero(
            "acquisition.tracking.every_hours",
            "Volver a leer cada precio cada",
            "h",
            "Más seguido gasta más consultas del día.",
            de=6,
            a=168,
        ),
        _entero(
            "acquisition.tracking.max_listings",
            "Artículos en seguimiento",
            "artículos",
            "Con más, los de menor descuento esperan.",
            a=2000,
        ),
    ]
    for codigo, fuente in (a.tracking.sources or {}).items():
        comercio = textos.comercio(codigo)
        base = f"acquisition.tracking.sources.{codigo}"
        seguimiento.append(
            _entero(
                f"{base}.daily_cap",
                f"Consultas al día en {comercio}",
                "consultas",
                "Las hace SerpApi. El plan gratis trae 250 al mes: 8 al día. Tu PC toma la suma "
                "de tus comercios encendidos." + _si_esta_apagado(c, codigo),
                a=1000,
            )
        )
        if fuente.client_reserve is not None:
            seguimiento.append(
                _entero(
                    f"{base}.client_reserve",
                    f"Reservadas para tus clientes en {comercio}",
                    "consultas",
                    "El seguimiento no las toca; quedan para las búsquedas que pides.",
                    de=0,
                    a=999,
                )
            )
        seguimiento.append(
            _lista(
                f"{base}.store_codes",
                f"Tiendas de {comercio} para ver la existencia",
                "Números de tienda, uno por renglón."
                + (" 1034 es Otay Mesa." if codigo == "homedepot" else ""),
            )
        )
    grupos.append(
        Grupo("Seguir el precio", "", tuple(seguimiento), "RN-010"),
    )
    amazon = [
        _entero(
            "acquisition.amazon.every_hours",
            "Actualizar el precio de Amazon cada",
            "h",
            "Se usa cuando Amazon esté encendido.",
            de=6,
            a=168,
        )
    ]
    if a.amazon.source is not None and a.amazon.source.history_days is not None:
        amazon.append(
            _entero(
                "acquisition.amazon.source.history_days",
                "Historial de la primera lectura",
                "días",
                "Keepa trae el historial de precios la primera vez que ve un artículo.",
            )
        )
    grupos.append(Grupo("Amazon", "", tuple(amazon), "RN-002, RN-010"))
    grupos.append(
        Grupo(
            "Vigilar tu equipo",
            "",
            (
                _entero(
                    "acquisition.worker_silence_minutes",
                    "Avisar si la PC no responde en",
                    "min",
                    "El Worker saluda cada pocos minutos; si calla, te llega un aviso.",
                    de=5,
                    a=1440,
                ),
            ),
            "RN-010",
        )
    )
    destacados = [
        (
            f"Descuento mínimo en {textos.comercio(k)}",
            f"acquisition.discovery.{k}.prefilter_min_discount_pct",
        )
        for k in a.discovery
    ][:1]
    destacados += [
        ("Consultas al día", f"acquisition.tracking.sources.{k}.daily_cap")
        for k in (a.tracking.sources or {})
    ][:1]
    return Seccion(
        "busqueda",
        "Búsqueda automática",
        "Qué se descubre, qué se sigue y cuántas consultas se gastan al día.",
        "descubiertos",
        _BUSCA,
        "busqueda",
        tuple(grupos),
        (*destacados, ("Volver a leer cada", "acquisition.tracking.every_hours")),
    )


# --- 11. Tu PC -------------------------------------------------------------------------------


def _pc(c: Configuracion, a: Adquisicion) -> Seccion:
    def campo(nombre: str, etiqueta: str, unidad: str, ayuda: str, de: int, hasta: int) -> Campo:
        return dataclasses.replace(
            _entero(f"acquisition.worker.{nombre}", etiqueta, unidad, ayuda, de=de, a=hasta),
            opcional=True,
        )

    encendidos = [
        (textos.comercio(k), f)
        for k, f in (a.tracking.sources or {}).items()
        if c.retailers[k].active
    ]
    reparto = "; ".join(f"{nombre}, {f.daily_cap}" for nombre, f in encendidos)
    total = sum(f.daily_cap for _, f in encendidos)
    de_clientes = sum(f.client_reserve or 0 for _, f in encendidos)
    return Seccion(
        "pc",
        "Tu PC",
        "Cuándo trabaja tu PC y cuántas consultas de SerpApi puede gastar.",
        "robot",
        _BUSCA,
        "busqueda",
        (
            Grupo(
                "Consultas de SerpApi",
                f"Al día, tu PC usa la suma de tus comercios encendidos: {total} ({reparto}), y "
                f"de esas aparta {de_clientes} para tus clientes. Se cambian en Búsqueda "
                "automática."
                if encendidos
                else "Ningún comercio encendido usa SerpApi.",
                (
                    campo(
                        "monthly_cap",
                        "Consultas al mes de tu plan",
                        "consultas",
                        "El plan gratis trae 250. Al llegar a ellas, tu PC se detiene hasta el "
                        "día 1. Si no has guardado otro, ves el que ya tiene tu PC.",
                        1,
                        100_000,
                    ),
                ),
                "RN-010",
            ),
            Grupo(
                "Horario",
                "En estas horas se buscan ofertas y tu PC no se suspende, si está conectada a la "
                "corriente. Si no has guardado otro, ves el que ya tiene tu PC.",
                (
                    campo(
                        "start_hour",
                        "Empieza a las",
                        "h",
                        "De 0 a 23. Tu PC despierta 5 minutos antes.",
                        0,
                        23,
                    ),
                    campo("end_hour", "Termina a las", "h", "De 1 a 24; 24 es medianoche.", 1, 24),
                ),
                "RN-010",
            ),
        ),
        (
            ("Consultas al mes", "acquisition.worker.monthly_cap"),
            ("Empieza a las", "acquisition.worker.start_hour"),
            ("Termina a las", "acquisition.worker.end_hour"),
        ),
    )


# --- 12. Búsquedas de clientes ---------------------------------------------------------------


def _clientes(s: BusquedaCliente) -> Seccion:
    postales = Coleccion(
        _ruta("client_search.tax_by_postal_code"),
        "Código postal",
        "Cinco dígitos.",
        r"[0-9]{5}",
        "92154",
        (
            Campo(
                (),
                "Tasa",
                Tipo.PORCENTAJE,
                unidad="%",
                minimo=Decimal(0),
                maximo=Decimal(20),
            ),
        ),
        tuple(s.tax_by_postal_code),
        escalar=True,
        vacia="Sin códigos postales: se usa la tasa general.",
    )
    return Seccion(
        "clientes",
        "Búsquedas de clientes",
        "Cómo se buscan los artículos que te piden y qué opciones se te proponen.",
        "solicitudes",
        _BUSCA,
        "clientes",
        (
            Grupo(
                "Qué buscar",
                "",
                (
                    _varias(
                        "client_search.default_conditions",
                        "Estados aceptados",
                        _CONDICIONES,
                        "Si la solicitud no dice otra cosa.",
                    ),
                    _varias(
                        "client_search.zones",
                        "Tiendas de",
                        _de_enum(Zona),
                        "Las zonas se definen en Viajes.",
                    ),
                    _entero(
                        "client_search.max_stores_per_retailer",
                        "Tiendas por comercio",
                        "tiendas",
                        a=20,
                    ),
                    _entero(
                        "client_search.max_candidates",
                        "Fichas por modelo",
                        "fichas",
                        "Cuántos resultados parecidos se revisan para encontrar el modelo exacto.",
                        a=10,
                    ),
                ),
                "RN-011",
            ),
            Grupo(
                "Juntar piezas de dos comercios",
                "Cuando un comercio no tiene todas las piezas.",
                (
                    _opcion(
                        "client_search.combine.max_retailers",
                        "Juntar piezas",
                        (("1", "No juntar"), ("2", "Hasta 2 comercios")),
                        "",
                    ),
                    _pct(
                        "client_search.combine.min_savings_pct",
                        "Proponerlo si ahorra",
                        "Contra comprar todo en un solo comercio.",
                    ),
                ),
                "RN-011",
            ),
            Grupo(
                "Tiempo",
                "",
                (
                    _entero(
                        "client_search.max_age_minutes",
                        "Usar un precio leído hace menos de",
                        "min",
                        "Un precio más viejo se vuelve a consultar.",
                        a=1440,
                    ),
                    _entero(
                        "client_search.response_minutes",
                        "Responder en",
                        "min",
                        "Si falta algún comercio al cumplirse, te llega lo que haya y un aviso.",
                        a=1440,
                    ),
                ),
                "RN-011",
            ),
            Grupo(
                "Impuesto",
                "Se muestra en el total; no decide el orden.",
                (
                    _pct(
                        "client_search.default_tax_rate_pct",
                        "Tasa general",
                        maximo=Decimal(20),
                    ),
                    postales,
                ),
                "RN-011",
            ),
        ),
        (
            ("Responder en", "client_search.response_minutes"),
            ("Tiendas por comercio", "client_search.max_stores_per_retailer"),
            ("Impuesto general", "client_search.default_tax_rate_pct"),
        ),
    )


# --- 13. Marcas y productos ------------------------------------------------------------------


def _listas(c: Configuracion) -> Seccion:
    producto = (
        "Un producto por renglón: su código de barras, o la marca y el modelo separados por |."
    )
    marca = "Una marca por renglón."
    return Seccion(
        "listas",
        "Marcas y productos",
        "Lo que nunca compras y lo que necesita cuidado especial.",
        "prohibido",
        _CONVIENE,
        "evaluacion",
        (
            Grupo(
                "No comprar nunca",
                "Retirados del mercado, regulados o de seguridad infantil. Se descartan siempre.",
                (
                    _lista(
                        "lists.avoid_always", "Productos que se evitan", producto, Tipo.PRODUCTOS
                    ),
                ),
                "RN-015",
            ),
            Grupo(
                "Restringidos en Amazon",
                "Amazon no te deja venderlos: se cierra ese canal y queda la venta local.",
                (
                    _lista("lists.amazon_restricted_brands", "Marcas restringidas", marca),
                    _lista(
                        "lists.amazon_restricted_products",
                        "Productos restringidos",
                        producto,
                        Tipo.PRODUCTOS,
                    ),
                ),
                "RN-006",
            ),
            Grupo(
                "Marcas de lujo",
                "Compradas a un particular o a un vendedor externo van a revisión manual.",
                (_lista("lists.luxury_brands", "Marcas de lujo", marca),),
                "RN-015",
            ),
            Grupo(
                "Material peligroso",
                "Perfumes, aerosoles o baterías de litio: no se mandan como un paquete normal.",
                (
                    _lista("lists.hazmat_brands", "Marcas de material peligroso", marca),
                    _lista(
                        "lists.hazmat_products",
                        "Productos de material peligroso",
                        producto,
                        Tipo.PRODUCTOS,
                    ),
                ),
                "RN-006",
            ),
            Grupo(
                "Riesgo de procedencia",
                "Compradas a un particular o a un vendedor externo van a revisión manual. Se suman "
                "a las categorías marcadas en Por categoría.",
                (
                    _lista("lists.provenance_risk_brands", "Marcas con riesgo", marca),
                    _lista(
                        "lists.provenance_risk_products",
                        "Productos con riesgo",
                        producto,
                        Tipo.PRODUCTOS,
                    ),
                ),
                "RN-015",
            ),
            Grupo(
                "Temporada de juguetes",
                "Entre estas fechas, los juguetes cuentan como restringidos en Amazon.",
                (
                    Campo(_ruta("lists.toy_season.start"), "La temporada empieza", Tipo.DIA),
                    Campo(_ruta("lists.toy_season.end"), "La temporada termina", Tipo.DIA),
                ),
                "RN-006",
            ),
        ),
        (
            ("No comprar nunca", "lists.avoid_always"),
            ("Marcas restringidas en Amazon", "lists.amazon_restricted_brands"),
            ("Marcas de lujo", "lists.luxury_brands"),
        ),
    )


# --- Todo junto ------------------------------------------------------------------------------


def secciones(configuracion: Configuracion) -> tuple[Seccion, ...]:
    """Las secciones de esa configuración, en el orden de la pantalla."""
    c = configuracion
    lista = [_compra(c), _descuentos(c), _costos(c), _categorias(c), _amazon(c), _venta_local(c)]
    if c.trips is not None:
        lista += [_viajes(c), _tiendas(c)]
    if c.alerts is not None:
        lista.append(_avisos(c))
    if c.acquisition is not None:
        if any(esta_preparado(c, k) for k in c.retailers):
            lista.append(_comercios(c, c.acquisition))
        lista.append(_busqueda(c, c.acquisition))
        lista.append(_pc(c, c.acquisition))
    if c.client_search is not None:
        lista.append(_clientes(c.client_search))
    lista.append(_listas(c))
    return tuple(lista)


def protegidos(configuracion: Configuracion) -> tuple[Protegido, ...]:
    """Lo que cuida la consulta responsable (RN-010): se ve aquí y solo cambia con un PR que
    aprueba Jesús."""
    a = configuracion.acquisition
    if a is None:
        return ()
    desde, hasta = a.rate.delay_s
    return (
        Protegido("Ritmo", f"{a.rate.per_minute} por minuto, con pausas de {desde} a {hasta} s"),
        Protegido(
            "Si un comercio bloquea",
            f"Pausa de {a.block.steps_hours[0]} h y aviso al llegar a "
            f"{a.block.max_blocked_pct} % de bloqueos",
        ),
        Protegido("Horario", a.phase1.hours.replace("-", " a ")),
        Protegido("Tope diario por comercio", f"{a.phase1.daily_cap} consultas"),
    )
