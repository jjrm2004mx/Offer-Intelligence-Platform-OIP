"""Tipos comunes de la parte A en el Core (design.md §7, TAB-21 y TAB-22)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

__all__ = [
    "CODIGOS_SIN_CONSULTA",
    "MODOS_SIN_TASA",
    "EstadoPagina",
    "EstadoTrabajo",
    "FuenteDescubrimiento",
    "MotivoAlto",
    "Resultado",
    "TipoTrabajo",
    "a_utc",
    "descuento_anunciado",
    "exigir_instante",
    "hubo_consulta",
]


class FuenteDescubrimiento(StrEnum):
    """``discovery_page.source`` (TAB-28; CTR-35 ``fuente``): quién leyó la página."""

    NAVEGADOR = "navegador"  # la tarea de Claude in Chrome de Jesús (fase 1, DEC-355)
    API = "api"  # una API o un servicio de terceros (fase 2)


class EstadoPagina(StrEnum):
    """``discovery_page.state`` (TAB-28; CTR-35 ``pagina.estado``)."""

    OK = "OK"  # con productos
    VACIA = "VACIA"  # abrió sin productos: fin de la lista
    ALTO = "ALTO"  # bloqueo o algo raro: el Worker detiene el descubrimiento del comercio


class MotivoAlto(StrEnum):
    """``discovery_page.reason`` y ``acquisition_notice.reason`` (CTR-35 §3)."""

    CAPTCHA = "CAPTCHA"
    ACCESO_NEGADO = "ACCESO_NEGADO"
    PAGINA_EN_BLANCO = "PAGINA_EN_BLANCO"
    ERROR_DE_PAGINA = "ERROR_DE_PAGINA"
    TIENDA_DISTINTA = "TIENDA_DISTINTA"
    OTRO = "OTRO"


class Resultado(StrEnum):
    """Resultado de una consulta del Worker (``crawl_log.outcome``; S-19)."""

    OK = "OK"
    ERROR = "ERROR"  # error temporal: sin respuesta en el tiempo de espera o 5xx
    BLOQUEADA = "BLOQUEADA"  # verificación, 403/429, acceso negado, demasiadas consultas


class TipoTrabajo(StrEnum):
    """Tipo de trabajo de la cola (``crawl_job.kind``)."""

    DISCOVER = "DISCOVER"  # descubrimiento por comercio y categoría
    TRACK = "TRACK"  # seguimiento de una publicación
    AMAZON = "AMAZON"  # ficha de Amazon de un producto confirmado
    RECHECK = "RECHECK"  # re-consulta antes de salir a una tienda (parte C)
    REQUEST = "REQUEST"  # búsqueda por artículo de un cliente (parte D)


class EstadoTrabajo(StrEnum):
    """Estado de un trabajo (``crawl_job.state``)."""

    PENDIENTE = "PENDIENTE"
    TOMADO = "TOMADO"
    HECHO = "HECHO"
    REINTENTO = "REINTENTO"
    FALLIDO = "FALLIDO"


#: ``errorCode`` del Worker que **no** son una consulta al comercio (CTR-24; precisión de T66
#: para G4): el Worker se detuvo antes de pedir la página (robots.txt la prohíbe, el comercio o
#: el escalón no se permiten, no hay extractor, falta la URL o no es del comercio). Quedan en la
#: bitácora para saber por qué falló el trabajo, pero no cuentan en la tasa de bloqueo ni en el
#: tope diario (``consultas`` del repositorio) y no se reintentan (``siguiente_intento``).
CODIGOS_SIN_CONSULTA = frozenset(
    {
        "ROBOTS_PROHIBE",
        "COMERCIO_DESCONOCIDO",
        "ACCESO_NO_PERMITIDO",
        "SIN_EXTRACTOR",
        "SIN_URL",
        "URL_FUERA_DE_DOMINIO",
        # DEC-355 (T77): el Worker llegó al presupuesto del día o del mes de SerpApi y no llamó.
        # No se reintenta: el planificador vuelve a crear el TRACK otro día (design.md §13.3).
        "PRESUPUESTO_AGOTADO",
        # DEC-376 (T91): al Worker solo le quedan las consultas del día reservadas a clientes. No
        # es ``PRESUPUESTO_AGOTADO``: una búsqueda de cliente todavía se puede hacer hoy.
        "RESERVADO_CLIENTES",
    }
)


#: El Worker ya no tiene consultas de su servicio externo y no llamó (DEC-369).
PRESUPUESTO_AGOTADO = "PRESUPUESTO_AGOTADO"

#: Escalones de la bitácora (TAB-22) que **no** cuentan en la tasa de bloqueo, el tope diario
#: ni el horario de la fase 1 (DEC-355; RN-010 v4 §4.6; T77): ``api`` (SerpApi trae la ficha
#: sin salir de la IP de casa hacia el comercio) y ``navegador`` (el ``ALTO`` de la fuente
#: externa de descubrimiento, que tiene su propio ritmo y se detiene al primer bloqueo).
MODOS_SIN_TASA = frozenset({"api", "navegador"})


def hubo_consulta(codigo_error: str | None) -> bool:
    """``False`` si ``codigo_error`` dice que el Worker no llegó a consultar al comercio."""
    return codigo_error not in CODIGOS_SIN_CONSULTA


def exigir_instante(valor: object, nombre: str) -> datetime:
    """``valor`` si es un ``datetime`` con zona; si no, ``TypeError``."""
    if not isinstance(valor, datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")
    return valor


def a_utc(valor: datetime, nombre: str) -> datetime:
    """El instante en UTC: sumar y restar en UTC no cambia con el horario de verano."""
    return exigir_instante(valor, nombre).astimezone(UTC)


def descuento_anunciado(anterior: Decimal | None, actual: Decimal) -> Decimal:
    """El descuento anunciado de un producto descubierto en puntos, sin redondear (DEC-060;
    T77): ``(anterior - actual) / anterior × 100``; 0 sin precio anterior o si el actual no
    es menor."""
    if anterior is None or anterior <= 0 or actual >= anterior:
        return Decimal(0)
    return (anterior - actual) / anterior * 100
