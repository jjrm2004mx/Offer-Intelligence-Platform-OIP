"""Lo que comparten las pantallas del tablero: respuestas, parámetros, filtros, insignias, iconos
y encabezados de tabla.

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
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams
from starlette.exceptions import HTTPException as ErrorHttp

from oip.catalogos import CalidadPrecio, Categoria, Confianza, Motivo, Nivel, Resultado
from oip.lectura import textos
from oip.lectura.filtros import FiltroInvalido, Orden
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.web.api import ErrorApi, _Parametros, detalle_de_filtro
from oip.web.ayuda import ayuda_de
from oip.web.navegador import MAX_FORMULARIO, campos_de, tema_de

_PLANTILLAS = Path(__file__).parent.parent / "plantillas"
_ENTORNO = Environment(
    loader=FileSystemLoader(_PLANTILLAS),
    autoescape=True,
    auto_reload=False,
    trim_blocks=True,
    lstrip_blocks=True,
)

_SOLO_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TITULOS_ERROR = {
    400: "Solicitud no válida",
    403: "Solicitud rechazada",
    404: "No encontrado",
    405: "No se puede abrir así",
    500: "Algo falló",
    503: "Todavía no está listo",
}
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_MESES_LARGOS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
_DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
# Primer tramo de la ruta -> pantalla del menú que queda marcada en un error.
_PANTALLA_DE = {
    "pausas": "inicio",
    "oportunidades": "oportunidades",
    "evaluaciones": "oportunidades",
    "articulos": "articulos",
    "viajes": "viajes",
    "tiendas": "tiendas",
    "descubiertos": "descubiertos",
    "solicitudes": "solicitudes",
    "compras": "compras",
    "revision-manual": "revision_manual",
    "cargas": "cargas",
    "configuracion": "configuracion",
}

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
    # Búsqueda por artículo (T74): estado de la búsqueda y resultado de la lista.
    "BUSCANDO": _NEUTRA,
    "PARCIAL": _AVISO,
    "LISTA": _EXITO,
    "CON_OPCIONES": _EXITO,
    "POR_ELEGIR": _AVISO,
    "SIN_DISPONIBLES": _AVISO,
    "SIN_RESULTADOS": _PELIGRO,
    # Seguimiento de un descubierto (T77; DEC-360): en qué va antes de poder evaluarse.
    "CON_OBSERVACION": _EXITO,
    "EN_SEGUIMIENTO": _INFO,
    "PASA_FILTRO": _BASE + "nivel-3",
    "NO_PASA": _NEUTRA,
    "SIN_CATEGORIA": _NEUTRA,
    # Compras (T85): cuánto falta por vender.
    "POR_VENDER": _AVISO,
    "VENDIDA": _EXITO,
}

# Categoría de OIP -> icono de la ficha del producto (``iconos.svg``; DEC-360). Las fotos del
# comercio no se usan: cargarlas sería consultarlo desde el tablero (DEC-173).
_ICONO_DE_CATEGORIA = {
    Categoria.TOOLS.value: "herramientas",
    Categoria.HOME_LIGHTING.value: "lampara",
    Categoria.HOME_KITCHEN.value: "cocina",
    Categoria.ELECTRONICS.value: "electronica",
    Categoria.VIDEO_GAME_CONSOLES.value: "consola",
    Categoria.VIDEO_GAMES.value: "disco",
    Categoria.TOYS.value: "juguete",
    Categoria.WATCHES.value: "reloj-pulsera",
    Categoria.JEWELRY.value: "joya",
    Categoria.BEAUTY.value: "belleza",
}


# --- Respuestas ------------------------------------------------------------------------------


def _contexto_base(solicitud: Request) -> dict[str, Any]:
    aviso = {
        "muestra": textos.AVISO_MUESTRA,
        "desarrollo": textos.AVISO_DESARROLLO,
    }.get(solicitud.app.state.ajustes.aviso)
    return {"aviso": aviso, "titulos": textos.TITULOS, "tema": tema_de(solicitud)}


def _responder(
    solicitud: Request, plantilla: str, estado: int = 200, **contexto: Any
) -> HTMLResponse:
    contexto.setdefault("ayuda", ayuda_de(contexto.get("activa", "")))
    html = _ENTORNO.get_template(plantilla).render(**_contexto_base(solicitud), **contexto)
    return HTMLResponse(html, status_code=estado)


def pagina_de_error(solicitud: Request, estado: int, detalle: str) -> HTMLResponse:
    """``error.html`` con el menú: un error nunca deja a la persona sin salida."""
    tramo = solicitud.url.path.strip("/").partition("/")[0]
    return _responder(
        solicitud,
        "error.html",
        estado,
        estado_http=estado,
        titulo=_TITULOS_ERROR.get(estado, "Error"),
        detalle=detalle,
        activa=_PANTALLA_DE.get(tramo, ""),
    )


def _pantalla[**P](vista: Callable[P, Response]) -> Callable[P, Response]:
    """Convierte los errores de la solicitud en ``error.html``, nunca con el valor recibido."""

    @functools.wraps(vista)
    def envuelta(*args: P.args, **kwargs: P.kwargs) -> Response:
        solicitud = args[0] if args else kwargs["solicitud"]
        try:
            return vista(*args, **kwargs)
        except ErrorApi as error:
            return pagina_de_error(solicitud, error.estado, error.detalle)  # type: ignore[arg-type]
        except FiltroInvalido as error:
            return pagina_de_error(solicitud, 400, detalle_de_filtro(error))  # type: ignore[arg-type]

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


async def con_formulario(
    solicitud: Request,
    vista: Callable[..., Response],
    *extra: str,
    maximo: int = MAX_FORMULARIO,
) -> Response:
    """Lee el formulario de un ``POST`` del mismo sitio y de un usuario con sesión, y corre
    ``vista`` fuera del ciclo de eventos (consulta la base)."""
    acceso = solicitud.app.state.acceso
    if not acceso.origen_permitido(solicitud) or acceso.usuario_de(solicitud) is None:
        raise ErrorHttp(403)
    campos = await campos_de(solicitud, maximo)
    return await run_in_threadpool(vista, solicitud, campos, *extra)


def _consultas(solicitud: Request) -> Any:
    return solicitud.app.state.consultas


def _url(ruta: str, pares: dict[str, list[str]], **extra: str) -> str:
    consulta = urlencode({**pares, **{k: [v] for k, v in extra.items()}}, doseq=True)
    return f"{ruta}?{consulta}" if consulta else ruta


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


@dataclass(frozen=True)
class Elegido:
    """Un filtro en uso: su texto y la URL de la misma pantalla sin él."""

    texto: str
    href: str


def _sin(pares: dict[str, list[str]], nombre: str, valor: str) -> dict[str, list[str]]:
    resto = [v for v in pares.get(nombre, []) if v != valor]
    return {k: (resto if k == nombre else v) for k, v in pares.items() if k != nombre or resto}


def _elegidos(
    ruta: str,
    pares: dict[str, list[str]],
    grupos: list[dict[str, Any]],
    sueltos: tuple[tuple[str, str], ...] = (),
    **extra: str,
) -> list[Elegido]:
    """Los filtros en uso, cada uno con su enlace para quitarlo: las casillas marcadas de
    ``grupos`` y los ``sueltos`` (``(parámetro, rótulo)``) que vengan en ``pares``."""
    lista = [
        Elegido(o["texto"], _url(ruta, _sin(pares, g["parametro"], o["valor"]), **extra))
        for g in grupos
        for o in g["opciones"]
        if o["marcada"] and o["valor"] in pares.get(g["parametro"], [])
    ]
    for nombre, rotulo in sueltos:
        for valor in pares.get(nombre, []):
            texto = rotulo.format(valor)
            lista.append(Elegido(texto, _url(ruta, _sin(pares, nombre, valor), **extra)))
    return lista


def _titulos_de(
    columnas: tuple[tuple[str, str, bool], ...],
    orden: Orden | None,
    columna_de_orden: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Los encabezados de una tabla de pantalla. ``columnas`` es ``(clave, encabezado, cifra)``;
    ``columna_de_orden`` da la columna de una clave de orden que se llama distinto."""
    clave, descendente = orden.claves[0] if orden is not None else ("", False)
    ordenada = (columna_de_orden or {}).get(clave, clave)
    sentido = "descending" if descendente else "ascending"
    return [
        {
            "clave": c,
            "encabezado": encabezado,
            "num": num,
            "aria_sort": sentido if c == ordenada else None,
        }
        for c, encabezado, num in columnas
    ]


def _es_fragmento(solicitud: Request) -> bool:
    """HTMX pide la URL con HX-Request al volver atrás sin caché y pone la respuesta en el
    ``<body>``: ahí hace falta la página completa."""
    return (
        solicitud.headers.get("hx-request") == "true"
        and solicitud.headers.get("hx-history-restore-request") != "true"
    )


# --- Textos y clases ------------------------------------------------------------------------


def clase_de(codigo: object) -> str:
    """Clases de la insignia de un ``Codigo``, o ``""`` si se pinta como texto."""
    if not isinstance(codigo, Codigo):
        return ""
    if codigo.codigo.startswith("ESTIMADO"):
        return _INFO
    return _CLASES.get(codigo.codigo, "")


def icono_de(categoria: object) -> str:
    """El icono de la categoría de un producto; sin categoría, el de cualquier artículo."""
    codigo = categoria.codigo if isinstance(categoria, Codigo) else ""
    return _ICONO_DE_CATEGORIA.get(codigo, "articulos")


def avance(porcentaje: Porcentaje) -> str:
    """El valor de ``<progress max="100">`` de un porcentaje: solo geometría, entre 0 y 100."""
    return format(min(max(porcentaje.valor, Decimal(0)), Decimal(100)), ".2f")


def fecha_larga(instante: datetime, zona: str | None) -> str:
    """``Miércoles 23 de diciembre`` en la zona de PAR-01."""
    local = instante.astimezone(ZoneInfo(zona)) if zona else instante
    return f"{_DIAS[local.weekday()]} {local.day} de {_MESES_LARGOS[local.month - 1]}"


def en_horas_y_minutos(minutos: int) -> str:
    """``12 min``, ``3 h`` o ``1 h 5 min``."""
    horas, resto = divmod(minutos, 60)
    partes = ((horas, "h"), (resto, "min"))
    return " ".join(f"{n} {unidad}" for n, unidad in partes if n) or "0 min"


def tiempo_de(horas: Decimal) -> str:
    """Un tiempo guardado en horas, al minuto: ``4.20`` se leería como 4 horas 20."""
    return en_horas_y_minutos(int((horas * 60).to_integral_value(ROUND_HALF_UP)))


def enlace_seguro(enlace: str | None) -> str | None:
    """El enlace a un comercio solo si es ``http`` o ``https``; si no, ``None``."""
    if enlace is not None and enlace.lower().startswith(("http://", "https://")):
        return enlace
    return None


def texto_de(valor: Any) -> str:
    """El texto de pantalla de un valor del modelo de lectura; ``—`` si falta."""
    if valor is None:
        return textos.AUSENTE
    if isinstance(valor, Monto | Porcentaje | Codigo | Momento):
        return valor.texto
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, int):
        return f"{valor:,}"
    if isinstance(valor, date):
        return f"{valor.day} {_MESES[valor.month - 1]} {valor.year}"
    if isinstance(valor, tuple | list):
        return ", ".join(texto_de(v) for v in valor) or textos.AUSENTE
    return str(valor)
