"""API de solo lectura del tablero (CMP-31 y CMP-37; design.md CTR-08, CTR-10, CTR-11, CTR-14).

Las rutas ``GET`` de ``/api/v1`` que dan lo mismo que las pantallas, con los mismos filtros y en
JSON o, en toda lista, en CSV (``formato=csv``). Sin lógica de negocio: lee los parámetros,
llama al puerto ``ConsultasLectura`` (``app.state.consultas``) y da forma a la respuesta.

Los parámetros se leen a mano de ``request.query_params`` (no con ``Query`` tipado) para que un
valor malo dé ``400`` y no ``422``. Un error nombra el parámetro, nunca su valor. Toda lista y la
cadena llevan un instante ``al`` (el que se pide o el reloj inyectado) y lo devuelven.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Categoria,
    Confianza,
    Motivo,
    MotivoRechazo,
    Nivel,
    Resultado,
)
from oip.lectura.columnas import (
    COLUMNAS_ARTICULOS,
    COLUMNAS_CARGAS,
    COLUMNAS_COMPRAS,
    COLUMNAS_EVALUACIONES,
    COLUMNAS_RECHAZOS,
    COLUMNAS_REVISION,
    COLUMNAS_SOLICITUDES_OPCIONES,
    Columna,
    iso_utc,
)
from oip.lectura.csv import TIPO_CSV, a_csv
from oip.lectura.desglose import desglose
from oip.lectura.filtros import (
    CLAVES_ARTICULOS,
    CLAVES_EVALUACIONES,
    CLAVES_REVISION,
    ORDEN_ARTICULOS,
    ORDEN_EVALUACIONES,
    ORDEN_REVISION,
    FiltroArticulos,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroInvalido,
    FiltroRevision,
    FiltroSolicitudes,
    Orden,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import DetalleCarga, DetalleEvaluacion, FilaRechazo, Pagina
from oip.lectura.puerto import DemasiadasFilas

__all__ = ["ErrorApi", "a_json", "router"]

router = APIRouter(prefix="/api/v1")

_MSG_PARAMETRO_AJENO = "Hay un parámetro que esta ruta no acepta."
_MSG_NO_ENCONTRADO = "No existe ese registro."

# Campo del filtro -> nombre del parámetro de la API (singular).
_API_DE_CAMPO = {
    "resultados": "resultado",
    "niveles": "nivel",
    "canales": "canal",
    "comercios": "comercio",
    "categorias": "categoria",
    "calidades": "calidad",
    "confianzas": "confianza",
    "motivos": "motivo",
    "canales_por_revisar": "canal_por_revisar",
    "formatos": "formato_archivo",
    "texto": "q",
    "estados": "estado",
}

_COMUNES_LISTA = {"orden", "limite", "despues_de", "al", "formato"}
_P_EVALUACIONES = frozenset(
    {
        "vista",
        "resultado",
        "nivel",
        "canal",
        "comercio",
        "categoria",
        "calidad",
        "confianza",
        "motivo",
        "desde",
        "hasta",
        "ya_no_recomendada",
    }
    | _COMUNES_LISTA
)
_P_REVISION = frozenset({"motivo", "comercio", "categoria", "canal_por_revisar"} | _COMUNES_LISTA)
_P_CARGAS = frozenset(
    {"desde", "hasta", "con_rechazos", "formato_archivo", "limite", "despues_de", "al", "formato"}
)
_NINGUNO: frozenset[str] = frozenset()
_P_ARTICULOS = frozenset(
    {"q", "categoria", "comercio", "con_oportunidad", "en_revision", "origen"} | _COMUNES_LISTA
)
_P_SERIE_COMERCIO = frozenset({"desde", "hasta", "comercio", "al"})
_P_SERIE_AMAZON = frozenset({"desde", "hasta", "al"})
_SOLO_AL = frozenset({"al"})
_P_SOLICITUDES = frozenset({"desde", "hasta", "estado", "al", "formato"})
_P_SOLICITUD = frozenset({"al", "formato"})

_ENTERO_MAXIMO = 2**31 - 1  # el de un entero de PostgreSQL: más grande no puede existir


class ErrorApi(Exception):
    """Un error de la solicitud con su estado y un mensaje sin el valor recibido."""

    def __init__(self, estado: int, detalle: str) -> None:
        self.estado = estado
        self.detalle = detalle
        super().__init__(detalle)


# --- JSON (CTR-08) ---------------------------------------------------------------------------


def a_json(valor: Any) -> Any:
    """Recorre los modelos de lectura: montos y porcentajes con su valor en texto (nunca como
    número), códigos, momentos, UUID y fechas en texto, tuplas en listas y ausente en ``null``."""
    if valor is None or isinstance(valor, bool | int | str):
        return valor
    if isinstance(valor, Monto | Porcentaje):
        return {"valor": str(valor.valor), "texto": valor.texto}
    if isinstance(valor, Codigo):
        return {"codigo": valor.codigo, "texto": valor.texto}
    if isinstance(valor, Momento):
        return {"utc": iso_utc(valor), "texto": valor.texto, "relativo": valor.relativo}
    if isinstance(valor, UUID):
        return str(valor)
    if isinstance(valor, datetime):
        return valor.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, Pagina):
        return {
            "al": a_json(valor.al),
            "filas": [a_json(f) for f in valor.filas],
            "siguiente": valor.siguiente,
        }
    if isinstance(valor, tuple | list):
        return [a_json(v) for v in valor]
    if dataclasses.is_dataclass(valor) and not isinstance(valor, type):
        return {c.name: _campo_json(valor, c.name) for c in dataclasses.fields(valor)}
    raise TypeError(f"no se puede dar forma JSON a {type(valor).__name__}")


def _campo_json(modelo: Any, nombre: str) -> Any:
    valor = getattr(modelo, nombre)
    if isinstance(modelo, DetalleEvaluacion) and nombre == "versiones_rn":
        return {regla: version for regla, version in valor}
    if isinstance(modelo, DetalleCarga) and nombre == "rechazados_por_motivo":
        return [{"motivo": a_json(m), "cantidad": n} for m, n in valor]
    return a_json(valor)


def _json(contenido: Any) -> JSONResponse:
    return JSONResponse(contenido)


# --- Parámetros ------------------------------------------------------------------------------


class _Parametros:
    """Los parámetros de consulta de una ruta. Uno que la ruta no acepta es ``400`` sin
    nombrarlo."""

    def __init__(self, solicitud: Request, permitidos: frozenset[str]) -> None:
        self._pares = solicitud.query_params
        if not set(self._pares.keys()) <= permitidos:
            raise ErrorApi(400, _MSG_PARAMETRO_AJENO)

    def varios(self, nombre: str) -> frozenset[str]:
        return frozenset(self._pares.getlist(nombre))

    def uno(self, nombre: str) -> str | None:
        valores = self._pares.getlist(nombre)
        if not valores:
            return None
        if len(valores) > 1 or not valores[0]:
            raise FiltroInvalido(nombre)
        return valores[0]

    def booleano(self, nombre: str) -> bool | None:
        valor = self.uno(nombre)
        if valor is None:
            return None
        if valor not in ("true", "false"):
            raise FiltroInvalido(nombre, "debe ser true o false")
        return valor == "true"

    def fecha(self, nombre: str) -> datetime | None:
        valor = self.uno(nombre)
        if valor is None:
            return None
        try:
            fecha = datetime.fromisoformat(valor)
            if fecha.utcoffset() is None:
                raise ValueError
            fecha.astimezone(UTC)
        except (ValueError, OverflowError):
            raise FiltroInvalido(nombre, "debe ser una fecha y hora con desfase") from None
        return fecha

    def formato(self) -> str:
        valor = self.uno("formato")
        if valor not in (None, "json", "csv"):
            raise FiltroInvalido("formato", "debe ser json o csv")
        return valor or "json"

    def limite(self, solicitud: Request) -> int:
        ajustes = solicitud.app.state.ajustes
        valor = self.uno("limite")
        if valor is None:
            return int(ajustes.limite)
        if not (valor.isascii() and valor.isdigit()) or not 1 <= int(valor) <= ajustes.limite_max:
            raise FiltroInvalido("limite", "debe ser un entero entre 1 y el máximo permitido")
        return int(valor)

    def al(self, solicitud: Request) -> datetime:
        return self.fecha("al") or solicitud.app.state.reloj()

    def orden(self, por_omision: Orden, permitidas: tuple[str, ...]) -> Orden:
        valor = self.uno("orden")
        return por_omision if valor is None else Orden.desde_texto(valor, permitidas)

    def pagina(self, solicitud: Request) -> PedidoDePagina:
        return PedidoDePagina(self.limite(solicitud), self.uno("despues_de"))


def _consultas(solicitud: Request) -> Any:
    return solicitud.app.state.consultas


def _uuid(texto: str) -> UUID:
    try:
        return UUID(texto)
    except ValueError:
        raise ErrorApi(404, _MSG_NO_ENCONTRADO) from None


def _entero(texto: str) -> int:
    if not (texto.isascii() and texto.isdigit()) or int(texto) > _ENTERO_MAXIMO:
        raise ErrorApi(404, _MSG_NO_ENCONTRADO)
    return int(texto)


def _existe[T](valor: T | None) -> T:
    if valor is None:
        raise ErrorApi(404, _MSG_NO_ENCONTRADO)
    return valor


def detalle_de_filtro(error: FiltroInvalido) -> str:
    """El mensaje del error con el nombre del parámetro de la API, no el del campo."""
    api = _API_DE_CAMPO.get(error.parametro, error.parametro)
    return str(error).replace(f"«{error.parametro}»", f"«{api}»")


def _csv(
    nombre: str, columnas: tuple[Columna, ...], filas: Any, al: datetime, maximo: int
) -> Response:
    if len(filas) > maximo:
        raise DemasiadasFilas
    archivo = f"{nombre}-{al.astimezone(UTC):%Y%m%dT%H%M%SZ}.csv"
    return Response(
        a_csv(columnas, filas),
        media_type=TIPO_CSV,
        headers={"Content-Disposition": f'attachment; filename="{archivo}"'},
    )


# --- Rutas -----------------------------------------------------------------------------------


@router.get("/resumen")
def resumen(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, frozenset({"al"}))
    al = parametros.al(solicitud)
    dato = _consultas(solicitud).resumen(al)
    return _json({"al": a_json(al), **a_json(dato)})


@router.get("/evaluaciones")
def evaluaciones(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _P_EVALUACIONES)
    formato = parametros.formato()
    filtro = FiltroEvaluaciones(
        vista=parametros.uno("vista") or "vigentes",  # type: ignore[arg-type]
        resultados=parametros.varios("resultado"),
        niveles=parametros.varios("nivel"),
        canales=parametros.varios("canal"),
        comercios=parametros.varios("comercio"),
        categorias=parametros.varios("categoria"),
        calidades=parametros.varios("calidad"),
        confianzas=parametros.varios("confianza"),
        motivos=parametros.varios("motivo"),
        desde=parametros.fecha("desde"),
        hasta=parametros.fecha("hasta"),
        ya_no_recomendada=parametros.booleano("ya_no_recomendada"),
    )
    orden = parametros.orden(ORDEN_EVALUACIONES, CLAVES_EVALUACIONES)
    pagina = parametros.pagina(solicitud)
    al = parametros.al(solicitud)
    consultas = _consultas(solicitud)
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        filas = consultas.evaluaciones_todas(filtro, orden, al, maximo)
        return _csv("evaluaciones", COLUMNAS_EVALUACIONES, filas, al, maximo)
    return _json(a_json(consultas.evaluaciones(filtro, orden, pagina, al)))


@router.get("/evaluaciones/{id_texto}")
def evaluacion(solicitud: Request, id_texto: str) -> Response:
    _Parametros(solicitud, _NINGUNO)
    id_ = _uuid(id_texto)
    consultas = _consultas(solicitud)
    detalle = _existe(consultas.evaluacion(id_))
    cuerpo = a_json(detalle)
    # DEC-340: el desglose va solo en el detalle, fuera de DetalleEvaluacion y del puerto.
    cifras = None
    if detalle.resultado.codigo != Resultado.RECHAZADA_VALIDACION.value:
        cifras = desglose(consultas.entrada(id_), detalle)
    cuerpo["desglose"] = a_json(cifras)
    return _json(cuerpo)


@router.get("/evaluaciones/{id_texto}/entrada")
def entrada(solicitud: Request, id_texto: str) -> Response:
    _Parametros(solicitud, _NINGUNO)
    id_ = _uuid(id_texto)
    snapshot = _existe(_consultas(solicitud).entrada(id_))
    return Response(
        json.dumps(snapshot, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="entrada-{id_}.json"'},
    )


@router.get("/evaluaciones/{id_texto}/cadena")
def cadena(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, frozenset({"al"}))
    al = parametros.al(solicitud)
    consultas = _consultas(solicitud)
    id_ = _uuid(id_texto)
    centro = _existe(consultas.evaluacion(id_, al=al))
    vistos = {centro.id}
    anteriores: list[DetalleEvaluacion] = []
    actual = centro
    while actual.id_anterior is not None and actual.id_anterior not in vistos:
        previo = consultas.evaluacion(actual.id_anterior, al=al)
        if previo is None:
            break
        vistos.add(previo.id)
        anteriores.append(previo)
        actual = previo
    siguientes: list[DetalleEvaluacion] = []
    actual = centro
    while actual.id_siguiente is not None and actual.id_siguiente not in vistos:
        proximo = consultas.evaluacion(actual.id_siguiente, al=al)
        if proximo is None:
            break
        vistos.add(proximo.id)
        siguientes.append(proximo)
        actual = proximo
    filas = [*reversed(anteriores), centro, *siguientes]
    return _json(
        {
            "al": a_json(al),
            "filas": [
                {
                    "id": a_json(d.id),
                    "resultado": a_json(d.resultado),
                    "nivel": a_json(d.nivel),
                    "evaluada": a_json(d.evaluada),
                    "ya_no_recomendada": d.ya_no_recomendada,
                    "referencias_cambiadas": a_json(d.referencias_cambiadas),
                }
                for d in filas
            ],
        }
    )


@router.get("/articulos")
def articulos(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _P_ARTICULOS)
    formato = parametros.formato()
    filtro = FiltroArticulos(
        texto=parametros.uno("q"),
        categorias=parametros.varios("categoria"),
        comercios=parametros.varios("comercio"),
        con_oportunidad=parametros.booleano("con_oportunidad"),
        en_revision=parametros.booleano("en_revision"),
        origen=parametros.uno("origen"),
    )
    orden = parametros.orden(ORDEN_ARTICULOS, CLAVES_ARTICULOS)
    pagina = parametros.pagina(solicitud)
    al = parametros.al(solicitud)
    consultas = _consultas(solicitud)
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        filas = consultas.articulos_todos(filtro, orden, al, maximo)
        return _csv("articulos", COLUMNAS_ARTICULOS, filas, al, maximo)
    return _json(a_json(consultas.articulos(filtro, orden, pagina, al)))


@router.get("/articulos/{id_texto}")
def articulo(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, _SOLO_AL)
    al = parametros.al(solicitud)
    return _json(a_json(_existe(_consultas(solicitud).articulo(_uuid(id_texto), al))))


@router.get("/articulos/{id_texto}/precios")
def precios(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, _P_SERIE_COMERCIO)
    desde, hasta = parametros.fecha("desde"), parametros.fecha("hasta")
    comercio = parametros.uno("comercio")
    al = parametros.al(solicitud)
    series = _consultas(solicitud).precios(_uuid(id_texto), desde, hasta, comercio, al)
    return _json({"al": a_json(al), "series": a_json(_existe(series))})


@router.get("/articulos/{id_texto}/disponibilidad")
def disponibilidad(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, _P_SERIE_COMERCIO)
    desde, hasta = parametros.fecha("desde"), parametros.fecha("hasta")
    comercio = parametros.uno("comercio")
    al = parametros.al(solicitud)
    series = _consultas(solicitud).disponibilidad(_uuid(id_texto), desde, hasta, comercio, al)
    return _json({"al": a_json(al), "series": a_json(_existe(series))})


@router.get("/articulos/{id_texto}/amazon")
def amazon(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, _P_SERIE_AMAZON)
    desde, hasta = parametros.fecha("desde"), parametros.fecha("hasta")
    al = parametros.al(solicitud)
    puntos = _consultas(solicitud).amazon(_uuid(id_texto), desde, hasta, al)
    return _json({"al": a_json(al), "puntos": a_json(_existe(puntos))})


@router.get("/articulos/{id_texto}/capturas")
def capturas(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, _SOLO_AL)
    al = parametros.al(solicitud)
    return _json(a_json(_existe(_consultas(solicitud).capturas(_uuid(id_texto), al))))


@router.get("/revision-manual")
def revision_manual(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _P_REVISION)
    formato = parametros.formato()
    filtro = FiltroRevision(
        motivos=parametros.varios("motivo"),
        comercios=parametros.varios("comercio"),
        categorias=parametros.varios("categoria"),
        canales_por_revisar=parametros.varios("canal_por_revisar"),
    )
    orden = parametros.orden(ORDEN_REVISION, CLAVES_REVISION)
    pagina = parametros.pagina(solicitud)
    al = parametros.al(solicitud)
    consultas = _consultas(solicitud)
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        todas = consultas.revision_manual(filtro, orden, PedidoDePagina(maximo + 1), al)
        return _csv("revision-manual", COLUMNAS_REVISION, todas.filas, al, maximo)
    return _json(a_json(consultas.revision_manual(filtro, orden, pagina, al)))


@router.get("/cargas")
def cargas(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _P_CARGAS)
    formato = parametros.formato()
    filtro = FiltroCargas(
        desde=parametros.fecha("desde"),
        hasta=parametros.fecha("hasta"),
        con_rechazos=parametros.booleano("con_rechazos"),
        formatos=parametros.varios("formato_archivo"),
    )
    pagina = parametros.pagina(solicitud)
    al = parametros.al(solicitud)
    consultas = _consultas(solicitud)
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        todas = consultas.cargas(filtro, PedidoDePagina(maximo + 1), al)
        return _csv("cargas", COLUMNAS_CARGAS, todas.filas, al, maximo)
    return _json(a_json(consultas.cargas(filtro, pagina, al)))


@router.get("/cargas/{id_texto}")
def carga(solicitud: Request, id_texto: str) -> Response:
    _Parametros(solicitud, _NINGUNO)
    return _json(a_json(_existe(_consultas(solicitud).carga(_uuid(id_texto)))))


def _motivo_de_rechazo(parametros: _Parametros) -> str | None:
    """El motivo pedido, validado contra ``MotivoRechazo``. El código guardado puede llevar su
    campo entre paréntesis (``CAMPO OBLIGATORIO FALTANTE (exchangeRate)``): se acepta el código
    base, que da todos, o el completo, que da solo ese campo."""
    motivo = parametros.uno("motivo")
    if motivo is None:
        return None
    base, separador, dato = motivo.partition(" (")
    validos = {m.value for m in MotivoRechazo}
    if base not in validos or (separador and not (dato.endswith(")") and len(dato) > 1)):
        raise FiltroInvalido("motivo", "tiene un código fuera del catálogo")
    return motivo


def _coincide(rechazo: FilaRechazo, motivo: str) -> bool:
    guardado = rechazo.motivo.codigo
    return guardado == motivo if " (" in motivo else guardado.partition(" (")[0] == motivo


@router.get("/cargas/{id_texto}/rechazos")
def rechazos(solicitud: Request, id_texto: str) -> Response:
    parametros = _Parametros(solicitud, frozenset({"motivo", "formato"}))
    formato = parametros.formato()
    motivo = _motivo_de_rechazo(parametros)
    detalle = _existe(_consultas(solicitud).carga(_uuid(id_texto)))
    filas = tuple(r for r in detalle.rechazos if motivo is None or _coincide(r, motivo))
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        return _csv("rechazos", COLUMNAS_RECHAZOS, filas, solicitud.app.state.reloj(), maximo)
    carga_ = detalle.carga
    return _json(
        {
            "carga": {
                "archivo": carga_.archivo,
                "cargados": carga_.cargados,
                "rechazados": carga_.rechazados,
                "duplicados": carga_.duplicados,
            },
            "filas": a_json(filas),
        }
    )


# --- Viajes y avisos (T60; CTR-19) -------------------------------------------------------------

_ESTADOS_DE_AVISO = frozenset({"no_entregado"})


@router.get("/viajes")
def viajes(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _SOLO_AL)
    al = parametros.al(solicitud)
    dato = _consultas(solicitud).viajes(al)
    return _json({"al": a_json(al), **a_json(dato)})


@router.get("/avisos")
def avisos(solicitud: Request) -> Response:
    """Hoy solo ``estado=no_entregado`` (obligatorio): los mensajes que agotaron sus reintentos
    (S-32; C11). Otro estado es ``400``."""
    parametros = _Parametros(solicitud, frozenset({"estado", "al"}))
    estado = parametros.uno("estado")
    if estado not in _ESTADOS_DE_AVISO:
        raise FiltroInvalido("estado", "debe ser no_entregado")
    al = parametros.al(solicitud)
    filas = _consultas(solicitud).avisos_no_entregados(al)
    return _json({"al": a_json(al), "estado": estado, "filas": a_json(filas)})


@router.get("/tiendas/avisos")
def avisos_de_tienda(solicitud: Request) -> Response:
    parametros = _Parametros(solicitud, _SOLO_AL)
    al = parametros.al(solicitud)
    filas = _consultas(solicitud).avisos_de_tienda(al)
    return _json({"al": a_json(al), "filas": a_json(filas)})


# --- Descubiertos (T77; DEC-355) -------------------------------------------------------------


@router.get("/descubiertos")
def descubiertos(solicitud: Request) -> Response:
    """El catálogo de descubiertos (TAB-29): lo último visto por comercio y categoría."""
    parametros = _Parametros(solicitud, _SOLO_AL)
    al = parametros.al(solicitud)
    filas = _consultas(solicitud).descubiertos(al)
    return _json({"al": a_json(al), "filas": a_json(filas)})


# --- Solicitudes (T74; parte D, CTR-34) ------------------------------------------------------

#: Lo que la API y el CSV no llevan de una solicitud (d-busqueda-articulo design.md §9): el
#: alias del cliente y su código postal solo se ven en la pantalla.
_SOLO_EN_PANTALLA = ("alias", "codigo_postal")


def _sin_datos_del_cliente(modelo: Any) -> dict[str, Any]:
    contenido = a_json(modelo)
    for campo in _SOLO_EN_PANTALLA:
        contenido.pop(campo, None)
    return contenido


def filtro_solicitudes(parametros: _Parametros, desde: Any, hasta: Any) -> FiltroSolicitudes:
    return FiltroSolicitudes(desde=desde, hasta=hasta, estados=parametros.varios("estado"))


def filas_csv_solicitudes(detalles: Any) -> list[tuple[Any, Any]]:
    """Una fila por opción (TAB-31), búsqueda por búsqueda."""
    return [(d, o) for d in detalles for o in d.opciones]


@router.get("/solicitudes")
def solicitudes(solicitud: Request) -> Response:
    """Las búsquedas de clientes (TAB-30) con su recomendada; ``formato=csv`` da una fila por
    opción (TAB-31). Sin alias ni código postal."""
    parametros = _Parametros(solicitud, _P_SOLICITUDES)
    filtro = filtro_solicitudes(parametros, parametros.fecha("desde"), parametros.fecha("hasta"))
    al = parametros.al(solicitud)
    if parametros.formato() == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        detalles = _consultas(solicitud).solicitudes_detalle(filtro, al, maximo)
        filas = filas_csv_solicitudes(detalles)
        return _csv("solicitudes", COLUMNAS_SOLICITUDES_OPCIONES, filas, al, maximo)
    filas = _consultas(solicitud).solicitudes(filtro, al)
    return _json({"al": a_json(al), "filas": [_sin_datos_del_cliente(f) for f in filas]})


@router.get("/solicitudes/{numero_texto}")
def solicitud_detalle(solicitud: Request, numero_texto: str) -> Response:
    """Una búsqueda con sus dos grupos, el par, los comercios sin opciones, el ahorro y los
    costos aparte; ``formato=csv`` da sus opciones (TAB-31)."""
    parametros = _Parametros(solicitud, _P_SOLICITUD)
    al = parametros.al(solicitud)
    formato = parametros.formato()
    detalle = _existe(_consultas(solicitud).solicitud(_entero(numero_texto), al))
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        filas = filas_csv_solicitudes((detalle,))
        nombre = f"solicitud-{detalle.numero}"
        return _csv(nombre, COLUMNAS_SOLICITUDES_OPCIONES, filas, al, maximo)
    return _json({"al": a_json(al), **_sin_datos_del_cliente(detalle)})


# --- Compras y ventas (T85; DEC-370) ---------------------------------------------------------


@router.get("/compras")
def compras(solicitud: Request) -> Response:
    """Las compras con sus ventas, comparadas con lo calculado; ``formato=csv`` da una fila por
    venta (o una por compra sin ventas)."""
    parametros = _Parametros(solicitud, frozenset({"al", "formato"}))
    al = parametros.al(solicitud)
    formato = parametros.formato()
    dato = _consultas(solicitud).compras(al)
    if formato == "csv":
        maximo = solicitud.app.state.ajustes.csv_max_filas
        filas = [(c, v) for c in dato.compras for v in (c.ventas or (None,))]
        return _csv("compras", COLUMNAS_COMPRAS, filas, al, maximo)
    return _json({"al": a_json(al), **a_json(dato)})


@router.get("/configuraciones/{id_texto}")
def configuracion(solicitud: Request, id_texto: str) -> Response:
    _Parametros(solicitud, _NINGUNO)
    return _json(a_json(_existe(_consultas(solicitud).configuracion(_entero(id_texto)))))


_CATALOGOS: dict[str, type[StrEnum]] = {
    "resultado": Resultado,
    "nivel": Nivel,
    "canal": Canal,
    "categoria": Categoria,
    "calidad_precio": CalidadPrecio,
    "confianza": Confianza,
    "motivo": Motivo,
    "motivo_rechazo": MotivoRechazo,
}


@router.get("/catalogos")
def catalogos(solicitud: Request) -> Response:
    _Parametros(solicitud, _NINGUNO)
    contenido: dict[str, Any] = {
        nombre: [a_json(Codigo.de(m)) for m in catalogo] for nombre, catalogo in _CATALOGOS.items()
    }
    contenido["comercios"] = [a_json(c) for c in _consultas(solicitud).comercios()]
    return _json(contenido)
