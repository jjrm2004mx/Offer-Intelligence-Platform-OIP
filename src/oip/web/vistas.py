"""Pantallas del tablero (CMP-38; design.md §10): Oportunidades y Detalle "cómo se evaluó".

Sin lógica de negocio: lee los parámetros como la API (``oip.web.api``), llama al puerto
``ConsultasLectura`` (``app.state.consultas``) y arma lo que pintan las plantillas. Los textos y
las cifras salen ya formateados de los modelos de lectura; aquí no se calcula ningún monto. Las
plantillas escapan todo (``autoescape``), no llevan ``script``, ``style`` ni color literal.

Un error de la solicitud responde ``error.html`` con el mismo estado y un detalle que nunca
repite el valor recibido.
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

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader
from starlette.datastructures import QueryParams

from oip.catalogos import CalidadPrecio, Canal, Categoria, Confianza, Motivo, Nivel, Resultado
from oip.lectura import textos
from oip.lectura.columnas import COLUMNAS_EVALUACIONES, Columna, iso_utc
from oip.lectura.columnas import textos as textos_de_fila
from oip.lectura.filtros import (
    CLAVES_EVALUACIONES,
    ORDEN_EVALUACIONES,
    FiltroEvaluaciones,
    FiltroInvalido,
    Orden,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import DetalleEvaluacion, FilaEvaluacion
from oip.web.api import (
    _P_EVALUACIONES,
    ErrorApi,
    _existe,
    _Parametros,
    _uuid,
    detalle_de_filtro,
)

__all__ = ["router"]

router = APIRouter()

_PLANTILLAS = Path(__file__).parent / "plantillas"
_ENTORNO = Environment(
    loader=FileSystemLoader(_PLANTILLAS),
    autoescape=True,
    auto_reload=False,
    trim_blocks=True,
    lstrip_blocks=True,
)

_RUTA_OPORTUNIDADES = "/oportunidades"
_RUTA_API_EVALUACIONES = "/api/v1/evaluaciones"
_P_PANTALLA = _P_EVALUACIONES - {"formato"}
_SOLO_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TITULOS_ERROR = {400: "Solicitud no válida", 404: "No encontrado"}
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_VACIO_OTRA_PESTANA = "Sin resultados con estos filtros"
_CON_CANAL_ELEGIDO = frozenset({Resultado.NIVEL_ASIGNADO.value, Resultado.SIN_NIVEL.value})

# Parámetro de la pantalla -> campo del filtro, de los que admiten varios valores.
_MULTIPLES = (
    ("resultado", "resultados"),
    ("nivel", "niveles"),
    ("canal", "canales"),
    ("comercio", "comercios"),
    ("categoria", "categorias"),
    ("calidad", "calidades"),
    ("confianza", "confianzas"),
    ("motivo", "motivos"),
)
_ORDENES = (
    ("nivel,-rendimiento", "Nivel y rendimiento"),
    ("-ganancia", "Ganancia total"),
    ("-margen_pct", "Margen ajustado %"),
    ("-descuento", "Descuento real"),
    ("-evaluada", "Más reciente"),
)
# Clave de orden -> clave de la columna que lleva ``aria-sort``; las demás claves no tienen
# columna propia.
_COLUMNA_DE_ORDEN = {
    "nivel": "nivel",
    "descuento": "descuento_real",
    "observada": "observada",
    "evaluada": "evaluada",
}
_CLAVES_NUMERICAS = frozenset({"precio", "descuento_real"})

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
    "in_stock": _EXITO,
    "listed": _NEUTRA,
    Motivo.VENDEDOR_EXTERNO.value: _AVISO,
    Motivo.COINCIDENCIA_NO_CONFIRMADA.value: _AVISO,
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


@dataclass(frozen=True)
class _Solicitud:
    """Lo que pide la pantalla Oportunidades, ya validado."""

    filtro: FiltroEvaluaciones
    orden: Orden
    pagina: PedidoDePagina
    al: datetime
    pares: dict[str, list[str]]


def _leer_solicitud(solicitud: Request) -> _Solicitud:
    p = _Formulario(solicitud, _P_PANTALLA)
    zona = solicitud.app.state.zona
    vista = p.uno("vista") or "vigentes"
    resultados = p.varios("resultado") or FiltroEvaluaciones.oportunidades().resultados
    desde = p.instante("desde", zona, fin=False)
    hasta = p.instante("hasta", zona, fin=True)
    filtro = FiltroEvaluaciones(
        vista=vista,  # type: ignore[arg-type]
        resultados=resultados,
        niveles=p.varios("nivel"),
        canales=p.varios("canal"),
        comercios=p.varios("comercio"),
        categorias=p.varios("categoria"),
        calidades=p.varios("calidad"),
        confianzas=p.varios("confianza"),
        motivos=p.varios("motivo"),
        desde=desde,
        hasta=hasta,
        ya_no_recomendada=p.booleano("ya_no_recomendada"),
    )
    orden = p.orden(ORDEN_EVALUACIONES, CLAVES_EVALUACIONES)
    pagina = p.pagina(solicitud)
    al = p.al(solicitud)
    pares: dict[str, list[str]] = {"vista": [filtro.vista]}
    for parametro, campo in _MULTIPLES:
        valores = getattr(filtro, campo)
        if valores:
            pares[parametro] = sorted(valores)
    for nombre in ("desde", "hasta", "ya_no_recomendada", "limite"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    pares["orden"] = [orden.texto]
    return _Solicitud(filtro, orden, pagina, al, pares)


def _url(ruta: str, pares: dict[str, list[str]], **extra: str) -> str:
    return f"{ruta}?{urlencode({**pares, **{k: [v] for k, v in extra.items()}}, doseq=True)}"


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


def _titulos(orden: Orden) -> tuple[_Titulo, ...]:
    clave, descendente = orden.claves[0]
    ordenada = _COLUMNA_DE_ORDEN.get(clave)
    sentido = "descending" if descendente else "ascending"
    return tuple(
        _Titulo(
            columna.clave,
            columna.encabezado,
            tuple(h.encabezado.removeprefix(columna.encabezado + " ") for h in columna.subcolumnas),
            sentido if columna.clave == ordenada else None,
        )
        for columna in COLUMNAS_EVALUACIONES
    )


def _celda(columna: Columna, fila: FilaEvaluacion) -> _Celda:
    partes = []
    for hoja, texto in zip(columna.hojas(), textos_de_fila((columna,), fila), strict=True):
        valor = hoja.extraer(fila)  # type: ignore[misc]
        if columna.clave == "producto":
            partes.append(_Parte(texto, "producto", f"/evaluaciones/{fila.id}"))
        elif isinstance(valor, Momento):
            partes.append(_Parte(texto, relativo=valor.relativo))
        else:
            partes.append(_Parte(texto, clase_de(valor)))
    clase = "num" if columna.clave in _CLAVES_NUMERICAS else ""
    return _Celda(columna.encabezado, clase, tuple(partes), bool(columna.subcolumnas))


def _tabla(
    filas: tuple[FilaEvaluacion, ...], orden: Orden, vacio: str, siguiente: str | None = None
) -> _Tabla:
    return _Tabla(
        _titulos(orden),
        tuple(tuple(_celda(c, fila) for c in COLUMNAS_EVALUACIONES) for fila in filas),
        siguiente,
        vacio,
    )


# --- Oportunidades ---------------------------------------------------------------------------


def _opciones(consultas: Any, filtro: FiltroEvaluaciones) -> list[dict[str, Any]]:
    def grupo(parametro: str, titulo: str, opciones: Any, marcados: frozenset[str]) -> dict:
        return {
            "parametro": parametro,
            "titulo": titulo,
            "opciones": [
                {"valor": valor, "texto": texto, "marcada": valor in marcados}
                for valor, texto in opciones
            ],
        }

    def de_enum(enum: Any) -> list[tuple[str, str]]:
        return [(m.value, textos.etiqueta(m)) for m in enum]

    return [
        grupo("resultado", "Resultado", de_enum(Resultado), filtro.resultados),
        grupo("nivel", "Nivel", de_enum(Nivel), filtro.niveles),
        grupo("canal", "Canal elegido", de_enum(Canal), filtro.canales),
        grupo(
            "comercio",
            "Comercio",
            [(c.codigo, c.texto) for c in consultas.comercios()],
            filtro.comercios,
        ),
        grupo("categoria", "Categoría", de_enum(Categoria), filtro.categorias),
        grupo("calidad", "Calidad del precio", de_enum(CalidadPrecio), filtro.calidades),
        grupo("confianza", "Confianza", de_enum(Confianza), filtro.confianzas),
        grupo("motivo", "Motivo", de_enum(Motivo), filtro.motivos),
    ]


def _fecha_de_formulario(pares: dict[str, list[str]], nombre: str) -> str:
    """Lo que muestra un campo de fecha: solo una fecha sola; un ISO con desfase no cabe."""
    crudo = pares.get(nombre, [""])[0]
    return crudo if _SOLO_FECHA.fullmatch(crudo) else ""


@router.get("/", include_in_schema=False)
@router.get(_RUTA_OPORTUNIDADES, include_in_schema=False)
@_pantalla
def oportunidades(solicitud: Request) -> Response:
    pedido = _leer_solicitud(solicitud)
    filtro, orden, pares = pedido.filtro, pedido.orden, pedido.pares
    consultas = _consultas(solicitud)
    pagina = consultas.evaluaciones(filtro, orden, pedido.pagina, pedido.al)
    al = iso_utc(pagina.al)
    es_oportunidades = filtro.resultados == FiltroEvaluaciones.oportunidades().resultados
    es_referencia = filtro.resultados == frozenset({Resultado.SOLO_REFERENCIA.value})
    vacio = textos.ESTADO_VACIO_OPORTUNIDADES if es_oportunidades else _VACIO_OTRA_PESTANA
    siguiente = (
        _url(_RUTA_OPORTUNIDADES, pares, al=al, despues_de=pagina.siguiente)
        if pagina.siguiente
        else None
    )
    principal = _tabla(pagina.filas, orden, vacio, siguiente)
    ya_no = None
    if es_oportunidades and filtro.vista == "vigentes":
        abiertas = consultas.evaluaciones(
            FiltroEvaluaciones(
                vista="vigentes",
                ya_no_recomendada=True,
                comercios=filtro.comercios,
                categorias=filtro.categorias,
            ),
            ORDEN_EVALUACIONES,
            PedidoDePagina(pedido.pagina.limite, None),
            pedido.al,
        )
        if abiertas.filas:
            ya_no = _tabla(abiertas.filas, ORDEN_EVALUACIONES, "")

    def enlace(**cambios: str) -> str:
        return _url(_RUTA_OPORTUNIDADES, {**pares, **{k: [v] for k, v in cambios.items()}}, al=al)

    pestanas = [
        {
            "texto": textos.TITULOS["oportunidades"],
            "href": enlace(resultado=Resultado.NIVEL_ASIGNADO.value),
            "activa": es_oportunidades,
        },
        {
            "texto": "Solo referencia",
            "href": enlace(resultado=Resultado.SOLO_REFERENCIA.value),
            "activa": es_referencia,
        },
    ]
    vistas = [
        {
            "texto": "Vigentes",
            "href": enlace(vista="vigentes"),
            "activa": filtro.vista == "vigentes",
        },
        {
            "texto": "Historial",
            "href": enlace(vista="historial"),
            "activa": filtro.vista == "historial",
        },
    ]
    contexto: dict[str, Any] = {
        "pestanas": pestanas,
        "vistas": vistas,
        "exportar": _url(_RUTA_API_EVALUACIONES, pares, al=al, formato="csv"),
        "principal": principal,
        "ya_no": ya_no,
    }
    # HTMX pide la URL con HX-Request al volver atrás sin caché y pone la respuesta en el <body>:
    # ahí hace falta la página completa.
    es_fragmento = (
        solicitud.headers.get("hx-request") == "true"
        and solicitud.headers.get("hx-history-restore-request") != "true"
    )
    if es_fragmento:
        respuesta = _responder(solicitud, "_resultados.html", **contexto)
    else:
        resumen = consultas.resumen(pedido.al)
        respuesta = _responder(
            solicitud,
            "oportunidades.html",
            activa="oportunidades",
            al=al,
            resumen=resumen,
            vista=filtro.vista,
            grupos=_opciones(consultas, filtro),
            ordenes=[
                {"valor": valor, "texto": texto, "elegida": valor == orden.texto}
                for valor, texto in _ORDENES
            ],
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


# --- Detalle ---------------------------------------------------------------------------------


@router.get("/evaluaciones/{id_texto}", include_in_schema=False)
@_pantalla
def detalle(solicitud: Request, id_texto: str) -> Response:
    parametros = _Formulario(solicitud, frozenset({"al"}))
    al = parametros.fecha("al")
    id_ = _uuid(id_texto)
    consultas = _consultas(solicitud)
    modelo: DetalleEvaluacion = _existe(
        consultas.evaluacion(id_, al=al) if al is not None else consultas.evaluacion(id_)
    )
    mezcla = (
        modelo.canal_del_nivel is not None
        and modelo.canal_elegido is not None
        and modelo.canal_del_nivel.codigo != modelo.canal_elegido.codigo
    )
    # Los enlaces a otras evaluaciones conservan el instante que se pidió.
    sufijo = f"?{urlencode({'al': parametros.uno('al')})}" if al is not None else ""
    return _responder(
        solicitud,
        "detalle.html",
        activa="",
        d=modelo,
        rechazada=modelo.resultado.codigo == Resultado.RECHAZADA_VALIDACION.value,
        elegido_visible=modelo.resultado.codigo in _CON_CANAL_ELEGIDO,
        mezcla=mezcla,
        enlace=enlace_seguro(modelo.enlace_comercio),
        sufijo=sufijo,
    )


# Las plantillas usan estas funciones por nombre.
_ENTORNO.globals.update(t=texto_de, clase=clase_de, ausente=textos.AUSENTE)
