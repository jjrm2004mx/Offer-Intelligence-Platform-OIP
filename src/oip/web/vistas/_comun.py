"""Lo que comparten las pantallas del tablero: respuestas, parámetros, insignias y la tabla.

Sin lógica de negocio: los textos y las cifras salen ya formateados de los modelos de lectura; aquí
no se calcula ningún monto. Las plantillas escapan todo (``autoescape``), no llevan ``script``,
``style`` ni color literal.

Un error de la solicitud responde ``error.html`` con el mismo estado y un detalle que nunca repite
el valor recibido.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader
from starlette.datastructures import QueryParams

from oip.catalogos import CalidadPrecio, Confianza, Motivo, Nivel, Resultado
from oip.lectura import textos
from oip.lectura.columnas import Columna
from oip.lectura.columnas import textos as textos_de_fila
from oip.lectura.filtros import FiltroInvalido, Orden
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.web.api import ErrorApi, _Parametros, detalle_de_filtro

_PLANTILLAS = Path(__file__).parent.parent / "plantillas"
_ENTORNO = Environment(
    loader=FileSystemLoader(_PLANTILLAS),
    autoescape=True,
    auto_reload=False,
    trim_blocks=True,
    lstrip_blocks=True,
)

_SOLO_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TITULOS_ERROR = {400: "Solicitud no válida", 404: "No encontrado"}
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

_BASE = "ins "
_NEUTRA, _EXITO, _AVISO, _PELIGRO, _INFO = (
    _BASE + "ins-neutra",
    _BASE + "ins-exito",
    _BASE + "ins-aviso",
    _BASE + "ins-peligro",
    _BASE + "ins-info",
)
# Código -> clases de su insignia (guía §7). Un código que no está aquí se pinta como texto.
_CLASES: dict[str, str] = {
    Nivel.COMPRAR_YA.value: _BASE + "nivel-1",
    Nivel.MUY_RECOMENDABLE.value: _BASE + "nivel-2",
    Nivel.RECOMENDABLE.value: _BASE + "nivel-3",
    Nivel.VIGILAR.value: _BASE + "nivel-4",
    CalidadPrecio.OFERTA_EXCEPCIONAL.value: _EXITO + " ins-estrella",
    CalidadPrecio.BUENA_OFERTA.value: _EXITO,
    CalidadPrecio.PRECIO_COMPETITIVO.value: _NEUTRA,
    CalidadPrecio.PRECIO_NORMAL.value: _NEUTRA,
    CalidadPrecio.DESCUENTO_CUESTIONABLE.value: _AVISO + " ins-alerta",
    Confianza.ALTA.value: _EXITO,
    Confianza.MEDIA.value: _AVISO,
    Confianza.BAJA.value: _PELIGRO,
    Resultado.DESCARTADA.value: _PELIGRO + " atenuado",
    Resultado.SOLO_REFERENCIA.value: _NEUTRA,
    Resultado.SIN_NIVEL.value: _NEUTRA,
    Resultado.REVISION_MANUAL.value: _AVISO,
    Resultado.RECHAZADA_VALIDACION.value: _PELIGRO,
    "POR_REVISAR": _AVISO,
    # Disponibilidad (guía §7.3; T48): confirmada y en existencia, limitada, no confirmada,
    # agotado y publicado (particular).
    "in_stock_confirmed": _EXITO,
    "in_stock": _EXITO,
    "limited_stock": _AVISO,
    "unconfirmed": _NEUTRA,
    "out_of_stock": _PELIGRO,
    "listed": _NEUTRA,
    Motivo.VENDEDOR_EXTERNO.value: _AVISO,
    Motivo.COINCIDENCIA_NO_CONFIRMADA.value: _AVISO,
    # Viaje, aviso y aviso de tienda (T60; CTR-19). Siempre con texto (guía E-3).
    "IR": _EXITO,
    "EN_ESPERA": _AVISO,
    "NO_IR": _NEUTRA,
    "NO_ENTREGADO": _PELIGRO,
    "ENTREGADO": _EXITO,
    "PENDIENTE": _NEUTRA,
    "ACUMULADO": _NEUTRA,
    "PRECIOS_DISTINTOS": _AVISO,
    "SIN_DISTANCIA": _AVISO,
}


# --- Respuestas ------------------------------------------------------------------------------


def _contexto_base(solicitud: Request) -> dict[str, Any]:
    aviso = {
        "muestra": textos.AVISO_MUESTRA,
        "desarrollo": textos.AVISO_DESARROLLO,
    }.get(solicitud.app.state.ajustes.aviso)
    return {"aviso": aviso, "titulos": textos.TITULOS}


def _responder(
    solicitud: Request, plantilla: str, estado: int = 200, **contexto: Any
) -> HTMLResponse:
    html = _ENTORNO.get_template(plantilla).render(**_contexto_base(solicitud), **contexto)
    return HTMLResponse(html, status_code=estado)


def _error(solicitud: Request, estado: int, detalle: str) -> HTMLResponse:
    titulo = _TITULOS_ERROR.get(estado, "Error")
    return _responder(
        solicitud, "error.html", estado, titulo=titulo, detalle=detalle, activa="oportunidades"
    )


def _pantalla[**P](vista: Callable[P, Response]) -> Callable[P, Response]:
    """Convierte los errores de la solicitud en ``error.html``, nunca con el valor recibido."""

    @functools.wraps(vista)
    def envuelta(*args: P.args, **kwargs: P.kwargs) -> Response:
        solicitud = args[0] if args else kwargs["solicitud"]
        try:
            return vista(*args, **kwargs)
        except ErrorApi as error:
            return _error(solicitud, error.estado, error.detalle)  # type: ignore[arg-type]
        except FiltroInvalido as error:
            return _error(solicitud, 400, detalle_de_filtro(error))  # type: ignore[arg-type]

    return envuelta


# --- Parámetros ------------------------------------------------------------------------------


class _Formulario(_Parametros):
    """Los parámetros de una pantalla: un campo vacío del formulario es un campo sin usar."""

    def __init__(self, solicitud: Request, permitidos: frozenset[str]) -> None:
        super().__init__(solicitud, permitidos)
        self._pares = QueryParams(
            [(k, v) for k, v in solicitud.query_params.multi_items() if v != ""]
        )

    def instante(self, nombre: str, zona: str | None, *, fin: bool) -> datetime | None:
        """ISO con desfase o solo una fecha, que es el inicio (o el fin) de ese día en ``zona``."""
        valor = self.uno(nombre)
        if valor is None:
            return None
        if not _SOLO_FECHA.fullmatch(valor):
            return self.fecha(nombre)
        if zona is None:
            raise FiltroInvalido(nombre, "no admite una fecha sola sin zona horaria configurada")
        try:
            dia = date.fromisoformat(valor)
            return datetime.combine(dia, time.max if fin else time.min, tzinfo=ZoneInfo(zona))
        except (ValueError, ZoneInfoNotFoundError):
            raise FiltroInvalido(nombre, "debe ser una fecha válida") from None


def _consultas(solicitud: Request) -> Any:
    return solicitud.app.state.consultas


def _url(ruta: str, pares: dict[str, list[str]], **extra: str) -> str:
    return f"{ruta}?{urlencode({**pares, **{k: [v] for k, v in extra.items()}}, doseq=True)}"


def _fecha_de_formulario(pares: dict[str, list[str]], nombre: str) -> str:
    """Lo que muestra un campo de fecha: solo una fecha sola; un ISO con desfase no cabe."""
    crudo = pares.get(nombre, [""])[0]
    return crudo if _SOLO_FECHA.fullmatch(crudo) else ""


def _grupo_de_chips(
    parametro: str, titulo: str, opciones: Any, marcados: frozenset[str]
) -> dict[str, Any]:
    """Un grupo de chips (casillas) del formulario: ``opciones`` es ``(valor, texto)``."""
    return {
        "parametro": parametro,
        "titulo": titulo,
        "opciones": [
            {"valor": valor, "texto": texto, "marcada": valor in marcados}
            for valor, texto in opciones
        ],
    }


def _de_enum(enum: Any) -> list[tuple[str, str]]:
    return [(m.value, textos.etiqueta(m)) for m in enum]


def _es_fragmento(solicitud: Request) -> bool:
    """HTMX pide la URL con HX-Request al volver atrás sin caché y pone la respuesta en el
    ``<body>``: ahí hace falta la página completa."""
    return (
        solicitud.headers.get("hx-request") == "true"
        and solicitud.headers.get("hx-history-restore-request") != "true"
    )


# --- Celdas y encabezados de la tabla --------------------------------------------------------


def clase_de(codigo: object) -> str:
    """Clases de la insignia de un ``Codigo``, o ``""`` si se pinta como texto."""
    if not isinstance(codigo, Codigo):
        return ""
    if codigo.codigo.startswith("ESTIMADO"):
        return _INFO
    return _CLASES.get(codigo.codigo, "")


def enlace_seguro(enlace: str | None) -> str | None:
    """El enlace a un comercio solo si es ``http`` o ``https``; si no, ``None``."""
    if enlace is not None and enlace.lower().startswith(("http://", "https://")):
        return enlace
    return None


def dominio_amazon(consultas: Any) -> str | None:
    """El dominio de la ficha de Amazon de la configuración (DEC-357); ``None`` si el puerto
    no lo da."""
    leer = getattr(consultas, "dominio_ficha_amazon", None)
    return None if leer is None else leer()


def texto_de(valor: Any) -> str:
    """El texto de pantalla de un valor del modelo de lectura; ``—`` si falta."""
    if valor is None:
        return textos.AUSENTE
    if isinstance(valor, Monto | Porcentaje | Codigo | Momento):
        return valor.texto
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, date):
        return f"{valor.day} {_MESES[valor.month - 1]} {valor.year}"
    if isinstance(valor, tuple | list):
        return ", ".join(texto_de(v) for v in valor) or textos.AUSENTE
    return str(valor)


@dataclass(frozen=True)
class _Parte:
    texto: str
    clase: str = ""
    href: str | None = None
    relativo: str | None = None


@dataclass(frozen=True)
class _Celda:
    encabezado: str
    clase: str
    partes: tuple[_Parte, ...]
    grupo: bool


@dataclass(frozen=True)
class _Titulo:
    clave: str
    encabezado: str
    subs: tuple[str, ...]
    aria_sort: str | None


@dataclass(frozen=True)
class _Tabla:
    titulos: tuple[_Titulo, ...]
    filas: tuple[tuple[_Celda, ...], ...]
    siguiente: str | None
    vacio: str
    # Solo en pantalla: el enlace seguro de cada fila; `None` si la tabla no lleva la columna.
    comercio: tuple[str | None, ...] | None = None
    # DEC-357, solo en pantalla: los enlaces externos de cada fila (texto, dirección), que van
    # debajo del nombre en la primera columna; `None` si la tabla no los lleva.
    externos: tuple[tuple[tuple[str, str], ...], ...] | None = None


def _titulos(
    columnas: tuple[Columna, ...], orden: Orden | None, columna_de_orden: dict[str, str]
) -> tuple[_Titulo, ...]:
    clave, descendente = orden.claves[0] if orden is not None else ("", False)
    ordenada = columna_de_orden.get(clave)
    sentido = "descending" if descendente else "ascending"
    return tuple(
        _Titulo(
            columna.clave,
            columna.encabezado,
            tuple(h.encabezado.removeprefix(columna.encabezado + " ") for h in columna.subcolumnas),
            sentido if columna.clave == ordenada else None,
        )
        for columna in columnas
    )


def _celda(
    columna: Columna,
    fila: Any,
    numericas: frozenset[str],
    enlace: Callable[[Any], str | None] | None,
    columna_enlace: str,
) -> _Celda:
    partes = []
    for hoja, texto in zip(columna.hojas(), textos_de_fila((columna,), fila), strict=True):
        valor = hoja.extraer(fila)  # type: ignore[misc]
        href = enlace(fila) if enlace is not None and columna.clave == columna_enlace else None
        if href is not None:
            partes.append(_Parte(texto, "producto", href))
        elif isinstance(valor, Momento):
            partes.append(_Parte(texto, relativo=valor.relativo))
        else:
            partes.append(_Parte(texto, clase_de(valor)))
    clase = "num" if columna.clave in numericas else ""
    return _Celda(columna.encabezado, clase, tuple(partes), bool(columna.subcolumnas))


def _tabla(
    columnas: tuple[Columna, ...],
    filas: tuple[Any, ...],
    orden: Orden | None,
    vacio: str,
    siguiente: str | None = None,
    *,
    columna_de_orden: dict[str, str],
    numericas: frozenset[str],
    enlace: Callable[[Any], str | None] | None = None,
    columna_enlace: str = "producto",
    enlace_comercio: Callable[[Any], str | None] | None = None,
    externos: Callable[[Any], tuple[tuple[str, str], ...]] | None = None,
) -> _Tabla:
    """La tabla de una pantalla. ``columna_de_orden`` da la columna de cada clave de orden (la
    que lleva ``aria-sort``), ``numericas`` las claves de columna que se alinean como cifras y
    ``enlace`` el enlace de una fila, que se pone en ``columna_enlace`` (``None``: sin enlace).
    ``enlace_comercio`` agrega la columna de pantalla "Ver en el comercio" (no es de CTR-10) y
    ``externos``, los enlaces de cada fila debajo del nombre (DEC-357)."""
    return _Tabla(
        _titulos(columnas, orden, columna_de_orden),
        tuple(
            tuple(_celda(c, fila, numericas, enlace, columna_enlace) for c in columnas)
            for fila in filas
        ),
        siguiente,
        vacio,
        None if enlace_comercio is None else tuple(enlace_comercio(fila) for fila in filas),
        None if externos is None else tuple(externos(fila) for fila in filas),
    )
