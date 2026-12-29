"""Filtros, orden y página de la lectura (CMP-27; design.md CTR-09 y §3).

Cada código se valida contra su catálogo de ``oip.catalogos`` (comparación exacta, con los
espacios y acentos del código) y el comercio contra los de PAR-02 más ``particular``. Un valor
inválido levanta ``FiltroInvalido`` con un mensaje en español que **no repite el valor
recibido**. El orden solo acepta claves de una lista permitida: nada de texto libre que llegue
a una consulta. No construye SQL.
"""

import base64
import binascii
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Categoria,
    Confianza,
    Motivo,
    Nivel,
    Resultado,
)
from oip.configuracion import ConfiguracionVersionada

__all__ = [
    "CLAVES_ARTICULOS",
    "CLAVES_EVALUACIONES",
    "CLAVES_REVISION",
    "COMERCIO_PARTICULAR",
    "ESTADOS_BUSQUEDA",
    "ORDEN_ARTICULOS",
    "ORDEN_EVALUACIONES",
    "ORDEN_REVISION",
    "ORIGENES_ARTICULO",
    "FiltroArticulos",
    "FiltroCargas",
    "FiltroEvaluaciones",
    "FiltroInvalido",
    "FiltroRevision",
    "FiltroSolicitudes",
    "Orden",
    "Pagina",
    "codificar_cursor",
    "comercios_validos",
    "leer_cursor",
    "lista_de_comercios",
    "validar_serie",
]

COMERCIO_PARTICULAR = "particular"
#: De dónde salió un artículo (DEC-382): de las ofertas o solo de la búsqueda de un cliente.
ORIGENES_ARTICULO = ("ofertas", "clientes")
# Formatos de carga (``load_run.format``); la lectura no importa ``oip.persistencia``.
_FORMATOS_ARCHIVO = frozenset({"jsonl", "csv"})

#: Claves de orden permitidas por lista (CTR-09); ``-`` delante pide el orden descendente.
CLAVES_EVALUACIONES = (
    "nivel",
    "rendimiento",
    "ganancia",
    "margen_pct",
    "descuento",
    "observada",
    "evaluada",
)
CLAVES_REVISION = ("nivel_calculado", "desde", "evaluada")
CLAVES_ARTICULOS = ("visto", "nombre", "descuento")
_MAXIMO_TEXTO = 100


class FiltroInvalido(ValueError):
    """Un parámetro de consulta no es válido. Dice cuál (``parametro``), nunca su valor."""

    def __init__(self, parametro: str, motivo: str = "tiene un valor que no es válido") -> None:
        self.parametro = parametro
        super().__init__(f"El parámetro «{parametro}» {motivo}.")


def _codigos(
    parametro: str, valores: Iterable[Any], catalogo: type[StrEnum] | frozenset[str]
) -> frozenset[str]:
    if isinstance(valores, str | bytes) or not isinstance(valores, Iterable):
        raise FiltroInvalido(parametro, "debe ser una lista de códigos")
    validos = catalogo if isinstance(catalogo, frozenset) else {m.value for m in catalogo}
    codigos = set()
    for valor in valores:
        codigo = valor.value if isinstance(valor, StrEnum) else valor
        if not isinstance(codigo, str) or codigo not in validos:
            raise FiltroInvalido(parametro, "tiene un código fuera del catálogo")
        codigos.add(codigo)
    return frozenset(codigos)


def _instante(parametro: str, valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    if not isinstance(valor, datetime) or valor.utcoffset() is None:
        raise FiltroInvalido(parametro, "debe ser una fecha y hora con desfase")
    return valor


def _rango(desde: datetime | None, hasta: datetime | None) -> None:
    desde = _instante("desde", desde)
    hasta = _instante("hasta", hasta)
    if desde is not None and hasta is not None and desde > hasta:
        raise FiltroInvalido("hasta", "no puede ser anterior a «desde»")


def _fijar(filtro: object, **valores: Any) -> None:
    for nombre, valor in valores.items():
        object.__setattr__(filtro, nombre, valor)


def comercios_validos(configuracion: ConfiguracionVersionada) -> frozenset[str]:
    """Los comercios que acepta un filtro: los de PAR-02 de la configuración y ``particular``."""
    return frozenset(configuracion.contenido.retailers) | {COMERCIO_PARTICULAR}


def lista_de_comercios(configuracion: ConfiguracionVersionada) -> tuple[str, ...]:
    """Los códigos de ``comercios_validos`` en orden: los de PAR-02 alfabéticos y
    ``particular`` al final."""
    return (*sorted(configuracion.contenido.retailers), COMERCIO_PARTICULAR)


def _comercios_en(
    parametro: str, comercios: frozenset[str], configuracion: ConfiguracionVersionada
) -> None:
    validos = comercios_validos(configuracion)
    if not comercios <= validos:
        raise FiltroInvalido(parametro, "tiene un comercio que no está en la configuración")


def _texto_de_comercios(parametro: str, valores: Iterable[Any]) -> frozenset[str]:
    if isinstance(valores, str | bytes) or not isinstance(valores, Iterable):
        raise FiltroInvalido(parametro, "debe ser una lista de comercios")
    comercios = frozenset(valores)
    if not all(isinstance(c, str) and c for c in comercios):
        raise FiltroInvalido(parametro, "tiene un comercio que no es válido")
    return comercios


@dataclass(frozen=True, slots=True)
class FiltroEvaluaciones:
    """Filtros de la lista de evaluaciones (CTR-09). Un conjunto vacío no filtra.

    ``vista="vigentes"`` mira la evaluación vigente de cada publicación a ``al``;
    ``"historial"``, todas las de ``[desde, hasta]``. ``motivos``: la evaluación tiene alguno
    de esos códigos en sus motivos. La pantalla Oportunidades usa ``oportunidades()``.
    """

    vista: Literal["vigentes", "historial"] = "vigentes"
    resultados: frozenset[str] = frozenset()
    niveles: frozenset[str] = frozenset()
    canales: frozenset[str] = frozenset()
    comercios: frozenset[str] = frozenset()
    categorias: frozenset[str] = frozenset()
    calidades: frozenset[str] = frozenset()
    confianzas: frozenset[str] = frozenset()
    motivos: frozenset[str] = frozenset()
    desde: datetime | None = None
    hasta: datetime | None = None
    ya_no_recomendada: bool | None = None

    def __post_init__(self) -> None:
        if self.vista not in ("vigentes", "historial"):
            raise FiltroInvalido("vista")
        if self.ya_no_recomendada is not None and not isinstance(self.ya_no_recomendada, bool):
            raise FiltroInvalido("ya_no_recomendada")
        _rango(self.desde, self.hasta)
        _fijar(
            self,
            resultados=_codigos("resultados", self.resultados, Resultado),
            niveles=_codigos("niveles", self.niveles, Nivel),
            canales=_codigos("canales", self.canales, Canal),
            comercios=_texto_de_comercios("comercios", self.comercios),
            categorias=_codigos("categorias", self.categorias, Categoria),
            calidades=_codigos("calidades", self.calidades, CalidadPrecio),
            confianzas=_codigos("confianzas", self.confianzas, Confianza),
            motivos=_codigos("motivos", self.motivos, Motivo),
        )

    @classmethod
    def oportunidades(cls) -> "FiltroEvaluaciones":
        """El filtro por omisión de la pantalla Oportunidades."""
        return cls(vista="vigentes", resultados=frozenset({Resultado.NIVEL_ASIGNADO.value}))

    @classmethod
    def no_convienen(cls) -> "FiltroEvaluaciones":
        """Las vigentes que ya se decidieron en contra (DEC-360). Lo que espera revisión manual
        no entra: todavía puede convenir."""
        en_contra = (Resultado.DESCARTADA, Resultado.SOLO_REFERENCIA, Resultado.SIN_NIVEL)
        return cls(vista="vigentes", resultados=frozenset(r.value for r in en_contra))

    def validar_comercios(self, configuracion: ConfiguracionVersionada) -> None:
        _comercios_en("comercios", self.comercios, configuracion)


@dataclass(frozen=True, slots=True)
class FiltroRevision:
    """Filtros de la cola de revisión manual: motivo, comercio, categoría y canal por
    revisar (un canal cuyo estado es ``POR_REVISAR``)."""

    motivos: frozenset[str] = frozenset()
    comercios: frozenset[str] = frozenset()
    categorias: frozenset[str] = frozenset()
    canales_por_revisar: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _fijar(
            self,
            motivos=_codigos("motivos", self.motivos, Motivo),
            comercios=_texto_de_comercios("comercios", self.comercios),
            categorias=_codigos("categorias", self.categorias, Categoria),
            canales_por_revisar=_codigos("canales_por_revisar", self.canales_por_revisar, Canal),
        )

    def validar_comercios(self, configuracion: ConfiguracionVersionada) -> None:
        _comercios_en("comercios", self.comercios, configuracion)


@dataclass(frozen=True, slots=True)
class FiltroCargas:
    """Filtros de la lista de cargas: fechas de inicio, "con rechazos" y formato del archivo."""

    desde: datetime | None = None
    hasta: datetime | None = None
    con_rechazos: bool | None = None
    formatos: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _rango(self.desde, self.hasta)
        if self.con_rechazos is not None and not isinstance(self.con_rechazos, bool):
            raise FiltroInvalido("con_rechazos")
        _fijar(self, formatos=_codigos("formatos", self.formatos, _FORMATOS_ARCHIVO))


#: Estados de una búsqueda (TAB-30 ``client_search.state``; parte D). Escritos aquí para no
#: importar la persistencia desde la lectura; ``tests/test_t74_solicitudes.py`` comprueba que
#: coinciden con ``EstadoBusqueda``.
ESTADOS_BUSQUEDA = frozenset({"BUSCANDO", "PARCIAL", "LISTA"})


@dataclass(frozen=True, slots=True)
class FiltroSolicitudes:
    """Filtros de la lista de Solicitudes (T74; CTR-34): fechas de inicio de la búsqueda y
    estado (``BUSCANDO``, ``PARCIAL``, ``LISTA``)."""

    desde: datetime | None = None
    hasta: datetime | None = None
    estados: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _rango(self.desde, self.hasta)
        _fijar(self, estados=_codigos("estados", self.estados, ESTADOS_BUSQUEDA))


@dataclass(frozen=True, slots=True)
class FiltroArticulos:
    """Filtros de la lista de Artículos. ``texto``: aparece (sin distinguir mayúsculas) en la
    marca, el modelo o algún identificador. ``comercios``: el artículo tiene una publicación
    de alguno. ``con_oportunidad`` y ``en_revision``: alguna publicación del artículo tiene su
    evaluación vigente con ese resultado (``True``) o ninguna (``False``). ``origen``
    (DEC-382): ``clientes``, los que solo trajo la búsqueda de un cliente; ``ofertas``, los
    demás; ``None``, todos."""

    texto: str | None = None
    categorias: frozenset[str] = frozenset()
    comercios: frozenset[str] = frozenset()
    con_oportunidad: bool | None = None
    en_revision: bool | None = None
    origen: str | None = None

    def __post_init__(self) -> None:
        if self.origen is not None and self.origen not in ORIGENES_ARTICULO:
            raise FiltroInvalido("origen", "debe ser ofertas o clientes")
        texto = self.texto
        if texto is not None:
            if not isinstance(texto, str) or len(texto.strip()) > _MAXIMO_TEXTO:
                raise FiltroInvalido("texto", "no es un texto válido")
            texto = texto.strip() or None
        for nombre in ("con_oportunidad", "en_revision"):
            valor = getattr(self, nombre)
            if valor is not None and not isinstance(valor, bool):
                raise FiltroInvalido(nombre)
        _fijar(
            self,
            texto=texto,
            categorias=_codigos("categorias", self.categorias, Categoria),
            comercios=_texto_de_comercios("comercios", self.comercios),
        )

    def validar_comercios(self, configuracion: ConfiguracionVersionada) -> None:
        _comercios_en("comercios", self.comercios, configuracion)


def validar_serie(
    desde: datetime | None,
    hasta: datetime | None,
    comercio: str | None,
    configuracion: ConfiguracionVersionada,
) -> None:
    """Valida el rango y el comercio de una serie (precios, disponibilidad, Amazon); levanta
    ``FiltroInvalido`` sin repetir el valor."""
    _rango(desde, hasta)
    if comercio is not None and (
        not isinstance(comercio, str) or comercio not in comercios_validos(configuracion)
    ):
        raise FiltroInvalido("comercio", "no es un comercio de la configuración")


@dataclass(frozen=True, slots=True)
class Orden:
    """Claves de orden con su sentido: ``(clave, descendente)``. Las claves de las listas de
    evaluaciones son ``CLAVES_EVALUACIONES`` y las de la revisión manual, ``CLAVES_REVISION``;
    los nulos van al final en los dos sentidos."""

    claves: tuple[tuple[str, bool], ...]

    def __post_init__(self) -> None:
        if not self.claves:
            raise FiltroInvalido("orden", "no puede estar vacío")
        vistas = set()
        for clave, descendente in self.claves:
            if (
                clave not in (*CLAVES_EVALUACIONES, *CLAVES_REVISION, *CLAVES_ARTICULOS)
                or clave in vistas
                or not isinstance(descendente, bool)
            ):
                raise FiltroInvalido("orden", "tiene una clave que no se puede ordenar")
            vistas.add(clave)

    @classmethod
    def desde_texto(cls, texto: str, permitidas: tuple[str, ...] = CLAVES_EVALUACIONES) -> "Orden":
        """``"nivel,-rendimiento"`` → ``Orden``; una clave fuera de ``permitidas`` levanta
        ``FiltroInvalido``."""
        if not isinstance(texto, str) or not texto.strip():
            raise FiltroInvalido("orden", "no puede estar vacío")
        claves = []
        for parte in texto.split(","):
            clave = parte.strip()
            descendente = clave.startswith("-")
            claves.append((clave.removeprefix("-"), descendente))
        orden = cls(tuple(claves))
        orden.validar(permitidas)
        return orden

    def validar(self, permitidas: tuple[str, ...]) -> None:
        if any(clave not in permitidas for clave, _ in self.claves):
            raise FiltroInvalido("orden", "tiene una clave que esta lista no permite")

    @property
    def texto(self) -> str:
        return ",".join(("-" if d else "") + c for c, d in self.claves)


#: Orden por omisión de las evaluaciones (design.md §4): nivel del aviso y, dentro de cada
#: nivel, el mayor rendimiento mensual del canal del nivel.
ORDEN_EVALUACIONES = Orden((("nivel", False), ("rendimiento", True)))
#: Orden por omisión de la revisión manual (mapa §5): el nivel calculado más alto y, luego,
#: lo más viejo.
ORDEN_REVISION = Orden((("nivel_calculado", False), ("desde", False)))
#: Orden por omisión de Artículos: lo visto más recientemente primero.
ORDEN_ARTICULOS = Orden((("visto", True),))


@dataclass(frozen=True, slots=True)
class Pagina:
    """Pedido de página: ``limite`` filas después del cursor ``despues_de`` (``None``: la
    primera)."""

    limite: int
    despues_de: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.limite, int) or isinstance(self.limite, bool) or self.limite < 1:
            raise FiltroInvalido("limite", "debe ser un entero positivo")
        if self.despues_de is not None and (
            not isinstance(self.despues_de, str) or not self.despues_de
        ):
            raise FiltroInvalido("despues_de")


def codificar_cursor(al: datetime, desplazamiento: int) -> str:
    """El cursor opaco de la página que sigue: base64 URL de ``{"al", "desplazamiento"}``
    (design.md §3)."""
    if not isinstance(al, datetime) or al.utcoffset() is None:
        raise TypeError("al: se esperaba una fecha y hora con desfase")
    cuerpo = json.dumps({"al": al.astimezone(UTC).isoformat(), "desplazamiento": desplazamiento})
    return base64.urlsafe_b64encode(cuerpo.encode()).decode().rstrip("=")


def leer_cursor(cursor: str, al: datetime) -> int:
    """El desplazamiento de ``cursor``. Si no se puede leer o su ``al`` no es el de la
    consulta, levanta ``FiltroInvalido("despues_de")``."""
    try:
        relleno = "=" * (-len(cursor) % 4)
        datos = json.loads(base64.urlsafe_b64decode((cursor + relleno).encode("ascii")))
        if not isinstance(datos, dict) or set(datos) != {"al", "desplazamiento"}:
            raise ValueError
        desplazamiento = datos["desplazamiento"]
        if not isinstance(desplazamiento, int) or isinstance(desplazamiento, bool):
            raise ValueError
        if desplazamiento < 0 or datetime.fromisoformat(datos["al"]) != al:
            raise ValueError
    except (ValueError, TypeError, binascii.Error, UnicodeError):
        raise FiltroInvalido("despues_de") from None
    return desplazamiento
