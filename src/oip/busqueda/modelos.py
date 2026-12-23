"""Modelos de la búsqueda por artículo (CMP-76; d-busqueda-articulo design.md §2 y §3).

Todo es inmutable y sin reloj ni I/O. Los montos son ``Decimal`` (nunca ``float``); los
porcentajes van en puntos (``11.67`` = 11.67%) y sin redondear: solo se muestran a 1 decimal
con ``oip.dinero.formatear_porcentaje``. Los textos que ve Jesús son fijos (DEC-351 19).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from oip.catalogos import CalidadPrecio, Condicion, Confianza, EstadoDisponibilidad, ModoCompra
from oip.entradas.capturas import Modalidad
from oip.entradas.contrato import Observacion, gtin_valido

__all__ = [
    "AVISO_REPETIR",
    "CostosAparte",
    "DatoBusqueda",
    "EstadoComercio",
    "Grupo",
    "Item",
    "ListaDeOpciones",
    "MarcaOpcion",
    "MotivoOpcion",
    "Opcion",
    "ParDeComercios",
    "Resultado",
    "TipoItem",
    "item_de",
    "normalizar_modelo",
]

#: Aviso de "sin opciones disponibles" (RN-011 v2 §4.3; D2).
AVISO_REPETIR = "repetir la búsqueda más tarde"


class TipoItem(StrEnum):
    """Qué es cada texto de ``items`` (DEC-351 5)."""

    GTIN = "GTIN"
    MODELO = "MODELO"


def normalizar_modelo(texto: str) -> str:
    """Modelo normalizado para comparar (RN-013; DEC-351 5): mayúsculas, sin espacios ni
    guiones (``"dcd 771-c2"`` → ``"DCD771C2"``)."""
    if not isinstance(texto, str):
        raise TypeError("el modelo debe ser texto")
    return "".join(c for c in texto.upper() if not c.isspace() and c not in "-‐‑–—")


@dataclass(frozen=True, slots=True)
class Item:
    """Uno de los 1 a 3 textos de la solicitud: ``texto`` tal como se capturó y ``clave``,
    el GTIN-14 (con ceros a la izquierda) o el modelo normalizado."""

    texto: str
    tipo: TipoItem
    clave: str


def item_de(texto: str) -> Item:
    """El texto es un **GTIN** si tiene 8, 12, 13 o 14 dígitos con dígito verificador válido;
    si no, un **modelo** (DEC-351 5)."""
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("el artículo debe ser un texto no vacío")
    limpio = texto.strip()
    if gtin_valido(limpio):
        return Item(limpio, TipoItem.GTIN, limpio.zfill(14))
    clave = normalizar_modelo(limpio)
    if not clave:
        raise ValueError("el modelo no tiene letras ni dígitos")
    return Item(limpio, TipoItem.MODELO, clave)


class EstadoComercio(StrEnum):
    """Estado de un comercio en la búsqueda (design.md §1 punto 2; DEC-351 19). ``CONSULTADO``
    no tiene texto: un comercio consultado sin opciones sale "sin resultado"."""

    CONSULTADO = "CONSULTADO"
    ERROR_CONSULTA = "ERROR_CONSULTA"
    EN_PAUSA = "EN_PAUSA"
    SIN_ADQUISICION = "SIN_ADQUISICION"
    TOPE_DIARIO = "TOPE_DIARIO"
    #: Consultado y sin respuesta todavía: solo en una lista parcial (D8 b; T73).
    PENDIENTE = "PENDIENTE"

    @property
    def texto(self) -> str:
        return _TEXTO_ESTADO[self]


_TEXTO_ESTADO = MappingProxyType(
    {
        EstadoComercio.CONSULTADO: "sin resultado",
        EstadoComercio.ERROR_CONSULTA: "sin resultado (error de consulta)",
        EstadoComercio.EN_PAUSA: "no consultado (en pausa)",
        EstadoComercio.SIN_ADQUISICION: "no consultado (sin adquisición)",
        EstadoComercio.TOPE_DIARIO: "no consultado (tope diario)",
        EstadoComercio.PENDIENTE: "sin respuesta todavía",
    }
)


class MotivoOpcion(StrEnum):
    """Motivo de una opción de "otras opciones", en el orden en que se asigna el **primero**
    que aplica (design.md §3 paso 3; RN-011 v2 §4.3)."""

    ESTADO_NO_ACEPTADO = "ESTADO_NO_ACEPTADO"
    SOLO_POR_NOMBRE = "SOLO_POR_NOMBRE"
    VENDEDOR_EXTERNO = "VENDEDOR_EXTERNO"
    CUENTA_ESPECIAL = "CUENTA_ESPECIAL"
    MEMBRESIA = "MEMBRESIA"
    NO_DISPONIBLE = "NO_DISPONIBLE"
    CONFIANZA_BAJA = "CONFIANZA_BAJA"
    PIEZAS_INSUFICIENTES = "PIEZAS_INSUFICIENTES"

    def texto(self, piezas: int | None = None) -> str:
        """Texto fijo (DEC-351 19); "solo N piezas" con las ``piezas`` de la opción."""
        if self is MotivoOpcion.PIEZAS_INSUFICIENTES:
            return f"solo {piezas} {'pieza' if piezas == 1 else 'piezas'}"
        return _TEXTO_MOTIVO[self]


_TEXTO_MOTIVO = MappingProxyType(
    {
        MotivoOpcion.ESTADO_NO_ACEPTADO: "estado no aceptado",
        MotivoOpcion.SOLO_POR_NOMBRE: "verificar que sea el mismo modelo",
        MotivoOpcion.VENDEDOR_EXTERNO: "vendedor externo",
        MotivoOpcion.CUENTA_ESPECIAL: "puede requerir cuenta especial",
        MotivoOpcion.MEMBRESIA: "requiere membresía",
        MotivoOpcion.NO_DISPONIBLE: "no disponible",
        MotivoOpcion.CONFIANZA_BAJA: "confianza Baja o sin dato",
    }
)


class MarcaOpcion(StrEnum):
    """Marcas informativas que no cambian el grupo (DEC-351 6 y 12)."""

    CONFIRMAR_PIEZAS = "CONFIRMAR_PIEZAS"
    CONFIRMAR_MODELO = "CONFIRMAR_MODELO"


class Grupo(StrEnum):
    DISPONIBLE = "DISPONIBLE"
    OTRA = "OTRA"


class Resultado(StrEnum):
    """Resultado de la lista (design.md §3, "Estados del resultado")."""

    CON_OPCIONES = "CON_OPCIONES"
    #: Nada coincide con lo escrito, pero el buscador dio artículos: Jesús elige (DEC-366).
    POR_ELEGIR = "POR_ELEGIR"
    SIN_DISPONIBLES = "SIN_DISPONIBLES"
    SIN_RESULTADOS = "SIN_RESULTADOS"

    @property
    def texto(self) -> str | None:
        return _TEXTO_RESULTADO[self]


_TEXTO_RESULTADO = MappingProxyType(
    {
        Resultado.CON_OPCIONES: None,
        Resultado.POR_ELEGIR: "elige el artículo",
        Resultado.SIN_DISPONIBLES: "sin opciones disponibles",
        Resultado.SIN_RESULTADOS: "sin resultados, revisar el modelo",
    }
)


def _exigir_decimal_o_none(valor: object, nombre: str) -> None:
    if valor is not None and (not isinstance(valor, Decimal) or not valor.is_finite()):
        raise TypeError(f"{nombre} debe ser un Decimal finito o None")


@dataclass(frozen=True, slots=True)
class DatoBusqueda:
    """Una observación que entra al motor (de 1 h o menos, la elige el servicio, T73).

    ``referencia`` es el id con que el servicio la guarda (``observation_ids`` de la opción).
    ``producto`` es el producto del catálogo al que la ligó el cargador, si lo hay: separa los
    productos distintos de un mismo modelo (DEC-351 6). ``cuenta_especial`` y ``membresia``
    los marca quien arma los datos (el contrato 3.1 no los trae). ``precio_habitual``,
    ``minimo_registrado`` y ``dias_historial`` son el historial del producto para la calidad
    del precio (RN-012); sin ellos, la calidad no pasa de Precio competitivo (S-22).
    ``pedido`` es el texto de la solicitud con el que la dio el buscador del comercio (``None`` si
    no salió de un ``REQUEST`` de esta búsqueda)."""

    observacion: Observacion
    referencia: str | None = None
    producto: str | None = None
    cuenta_especial: bool = False
    membresia: bool = False
    precio_habitual: Decimal | None = None
    minimo_registrado: Decimal | None = None
    dias_historial: int = 0
    pedido: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.observacion, Observacion):
            raise TypeError("se esperaba una Observacion")
        for nombre in ("cuenta_especial", "membresia"):
            if type(getattr(self, nombre)) is not bool:
                raise TypeError(f"{nombre} debe ser bool")
        _exigir_decimal_o_none(self.precio_habitual, "precio_habitual")
        _exigir_decimal_o_none(self.minimo_registrado, "minimo_registrado")
        if type(self.dias_historial) is not int or self.dias_historial < 0:
            raise TypeError("dias_historial debe ser un entero ≥ 0")


@dataclass(frozen=True, slots=True)
class Opcion:
    """Una opción de la lista (TAB-27 ``client_search_option``; RN-011 v2 §4.3, "Cada opción
    muestra"). ``item`` es el texto capturado al que corresponde (``None`` si solo coincide
    por nombre). ``piezas`` = las que entran al total (las pedidas, o las que hay si no
    alcanzan); ``disponibles`` = ``availability.quantity`` (``None`` sin dato)."""

    grupo: Grupo
    item: str | None
    comercio: str
    cadena: str
    sucursal: str | None
    vendedor: str
    estado: Condicion
    modo_compra: ModoCompra
    precio: Decimal
    envio: Decimal
    piezas: int
    disponibles: int | None
    total: Decimal
    impuesto_estimado: Decimal
    disponibilidad: EstadoDisponibilidad
    confianza: Confianza | None
    calidad: CalidadPrecio | None
    consultada_en: dt.datetime
    url: str
    referencias: tuple[str, ...]
    motivo: MotivoOpcion | None = None
    marcas: tuple[MarcaOpcion, ...] = ()
    recomendada: bool = False

    @property
    def texto_motivo(self) -> str | None:
        return None if self.motivo is None else self.motivo.texto(self.disponibles)


@dataclass(frozen=True, slots=True)
class ParDeComercios:
    """Opción adicional de juntar piezas en 2 comercios (RN-011 v2 §4.4; DEC-351 13): la
    primera parte es la más barata por pieza y se llena primero."""

    partes: tuple[tuple[Opcion, int], tuple[Opcion, int]]
    total: Decimal
    impuesto_estimado: Decimal
    ahorro: Decimal
    ahorro_pct: Decimal


@dataclass(frozen=True, slots=True)
class CostosAparte:
    """Viaje (RN-008, código de C) y entrega local ($9.50, código de B) de "Jesús compra y
    entrega": se muestran aparte y no cambian el orden (DEC-168; DEC-351 17). ``viaje`` es
    ``None`` si la sucursal no tiene distancia en PAR-03; entonces no hay ``suma``."""

    viaje: Decimal | None
    entrega: Decimal

    @property
    def suma(self) -> Decimal | None:
        return None if self.viaje is None else self.viaje + self.entrega


@dataclass(frozen=True, slots=True)
class ListaDeOpciones:
    """La lista que arma el motor (CMP-74). ``recomendada`` = la primera disponible;
    ``ahorro`` = total de la siguiente disponible − total de la recomendada (§4.7).
    ``comercios_sin_opciones``: comercio → por qué no tiene opciones (DEC-351 19)."""

    resultado: Resultado
    disponibles: tuple[Opcion, ...]
    otras: tuple[Opcion, ...]
    par: ParDeComercios | None
    comercios_sin_opciones: Mapping[str, str]
    ahorro: Decimal | None
    modalidad_capturada: Modalidad
    modalidad_sugerida: Modalidad | None
    costos_aparte: CostosAparte | None
    tasa_impuesto_pct: Decimal
    aviso: str | None = None

    @property
    def recomendada(self) -> Opcion | None:
        return self.disponibles[0] if self.disponibles else None
