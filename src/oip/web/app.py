"""Aplicación FastAPI del tablero (CMP-36; design.md §16).

``crear_app`` arma el servicio sin ``/docs``, ``/redoc`` ni ``/openapi.json``, con las cabeceras
de seguridad en toda respuesta y los errores en ``application/problem+json`` sin eco del valor
ni traza. Las rutas de datos de ``/api/v1`` están en ``oip.web.api`` (T42) y las pantallas, en
``oip.web.vistas`` (T43). El acceso (T41) se exige en todo router salvo
``/entrar`` y ``/estaticos`` con una dependencia global; ``acceso`` queda en ``app.state``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as ErrorHttp
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from oip.configurable.servicio import Configurador
from oip.lectura.filtros import FiltroInvalido
from oip.lectura.puerto import DemasiadasFilas
from oip.persistencia.adquisicion.reanudar import RepositorioReanudar
from oip.persistencia.busqueda.alta import RepositorioAltas
from oip.persistencia.compras import RepositorioCompras
from oip.persistencia.locales import RepositorioLocales
from oip.web.acceso import exigir_acceso, montar_rutas_de_acceso
from oip.web.ajustes import AjustesWeb
from oip.web.api import ErrorApi, detalle_de_filtro, router
from oip.web.navegador import montar_ruta_del_tema, quiere_html
from oip.web.vistas import router as router_vistas
from oip.web.vistas._comun import pagina_de_error

__all__ = ["crear_app"]

DIRECTORIO_ESTATICOS = Path(__file__).parent / "estaticos"

_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'"
)
_CABECERAS = {
    "content-security-policy": _CSP,
    "x-content-type-options": "nosniff",
    # same-origin y no no-referrer: con no-referrer el navegador manda `Origin: null` en el POST
    # de /entrar y /salir y origen_permitido lo rechaza (403). Hacia los comercios no sale nada
    # igual: same-origin no manda Referer fuera del servicio (los enlaces llevan noreferrer).
    "referrer-policy": "same-origin",
    "x-frame-options": "DENY",
    "x-robots-tag": "noindex",
}
_PREFIJO_ESTATICOS = "/estaticos"
_PREFIJO_API = "/api/"
_TITULOS = {
    400: "Solicitud no válida",
    401: "No autenticado",
    403: "Prohibido",
    404: "No encontrado",
    405: "Método no permitido",
    429: "Demasiados intentos",
}
# Lo que dice la pantalla de error a quien entró desde el navegador (DEC-360).
_DETALLES = {
    403: "El navegador la mandó desde otro sitio. Abre la pantalla de nuevo e intenta otra vez.",
    404: "Esa dirección no existe. Revisa el enlace o empieza desde el menú.",
    405: "Esa dirección no se puede abrir así. Entra desde el menú.",
    500: "Vuelve a intentar. Si sigue igual, revisa el registro de oip-web.",
}


def _es_estatico(ruta: str) -> bool:
    return ruta == _PREFIJO_ESTATICOS or ruta.startswith(_PREFIJO_ESTATICOS + "/")


def _cabeceras_de(ruta: str) -> dict[str, str]:
    cabeceras = dict(_CABECERAS)
    if not _es_estatico(ruta):
        cabeceras["cache-control"] = "no-store"  # respuestas con datos
    return cabeceras


class _CabecerasDeSeguridad:
    """Middleware ASGI: pone las cabeceras de seguridad a toda respuesta."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        nuevas = _cabeceras_de(scope["path"])

        async def enviar(mensaje: Message) -> None:
            if mensaje["type"] == "http.response.start":
                existentes = {k.lower() for k, _ in mensaje["headers"]}
                mensaje["headers"] = [
                    *mensaje["headers"],
                    *(
                        (k.encode(), v.encode())
                        for k, v in nuevas.items()
                        if k.encode() not in existentes
                    ),
                ]
            await send(mensaje)

        await self.app(scope, receive, enviar)


def _problema(estado: int, titulo: str, detalle: str, ruta: str) -> JSONResponse:
    return JSONResponse(
        {"type": "about:blank", "title": titulo, "status": estado, "detail": detalle},
        status_code=estado,
        media_type="application/problem+json",
        headers=_cabeceras_de(ruta),
    )


def _pantalla_de_error(solicitud: Request, estado: int) -> Response | None:
    """``error.html`` para un navegador con sesión; ``None`` para la API, los estáticos y quien no
    ha entrado, que reciben el problema en JSON."""
    ruta = solicitud.url.path
    if ruta.startswith(_PREFIJO_API) or _es_estatico(ruta) or not quiere_html(solicitud):
        return None
    usuario_de = getattr(solicitud.app.state.acceso, "usuario_de", None)
    if usuario_de is None or usuario_de(solicitud) is None:
        return None
    detalle = _DETALLES.get(estado, "No se pudo abrir la pantalla.")
    respuesta = pagina_de_error(solicitud, estado, detalle)
    respuesta.headers.update(_cabeceras_de(ruta))
    return respuesta


async def _http(solicitud: Request, error: Exception) -> Response:
    error = cast(ErrorHttp, error)
    if error.status_code == 303:
        # Redirección al formulario de entrada: sin cuerpo.
        respuesta: Response = Response(status_code=303, headers=_cabeceras_de(solicitud.url.path))
    else:
        titulo = _TITULOS.get(error.status_code, "Error")
        respuesta = _pantalla_de_error(solicitud, error.status_code) or _problema(
            error.status_code, titulo, titulo, solicitud.url.path
        )
    # Conserva las cabeceras que pide la respuesta (WWW-Authenticate, Allow).
    for nombre, valor in (error.headers or {}).items():
        respuesta.headers[nombre] = valor
    return respuesta


async def _validacion(solicitud: Request, error: Exception) -> Response:
    # Sin el detalle de pydantic: traería el valor recibido.
    return _problema(422, "Solicitud no válida", "Un parámetro no es válido.", solicitud.url.path)


async def _error_api(solicitud: Request, error: Exception) -> Response:
    error = cast(ErrorApi, error)
    titulo = _TITULOS.get(error.estado, "Error")
    return _problema(error.estado, titulo, error.detalle, solicitud.url.path)


async def _filtro_invalido(solicitud: Request, error: Exception) -> Response:
    detalle = detalle_de_filtro(cast(FiltroInvalido, error))
    return _problema(400, _TITULOS[400], detalle, solicitud.url.path)


async def _demasiadas_filas(solicitud: Request, error: Exception) -> Response:
    return _problema(400, _TITULOS[400], str(error), solicitud.url.path)


async def _inesperado(solicitud: Request, error: Exception) -> Response:
    # ServerErrorMiddleware va por fuera del middleware de cabeceras: se ponen aquí.
    return _pantalla_de_error(solicitud, 500) or _problema(
        500, "Error interno", "No se pudo atender la solicitud.", solicitud.url.path
    )


def _con_la_configuracion_activa(solicitud: Request) -> None:
    """Dependencia global: las pantallas leen con la versión activa de la base (DEC-361)."""
    al_dia = solicitud.app.state.al_dia
    if al_dia is not None:
        al_dia(solicitud.app.state.reloj())


def crear_app(
    consultas: Any,
    ajustes: AjustesWeb,
    acceso: Any,
    reloj: Callable[[], datetime],
    *,
    zona: str | None = None,
    dominio_amazon: str | None = None,
    configurador: Configurador | None = None,
    al_dia: Callable[[datetime], object] | None = None,
    altas: RepositorioAltas | None = None,
    compras: RepositorioCompras | None = None,
    reanudar: RepositorioReanudar | None = None,
    locales: RepositorioLocales | None = None,
) -> FastAPI:
    """Arma la aplicación. Las dependencias se guardan en ``app.state`` para las rutas.

    ``zona`` es la zona horaria de PAR-01: con ella las pantallas leen una fecha sola como el
    inicio o el fin de ese día. ``dominio_amazon`` es el dominio de la ficha de Amazon de PAR-02
    (el comercio con ``amazon_listing``): con él las pantallas arman "Buscar en Amazon" (DEC-357);
    sin él, esas búsquedas no salen. ``configurador`` es lo que usan las pantallas de Configuración
    (DEC-361) y ``al_dia`` revisa, antes de cada solicitud, si la base tiene otra versión activa
    (``ConfiguracionVigente``). ``altas`` guarda las búsquedas de clientes que se piden en la
    pantalla Solicitudes (DEC-364), ``compras``, las compras y ventas (DEC-370), ``reanudar``, que
    un comercio en pausa se vuelva a consultar (DEC-375), y ``locales``, los precios de venta local
    (DEC-374); sin ellos, solo se ven."""
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,  # la redirección saldría antes del acceso y con el Host del cliente
        dependencies=[Depends(exigir_acceso), Depends(_con_la_configuracion_activa)],
    )
    app.state.consultas = consultas
    app.state.ajustes = ajustes
    app.state.acceso = acceso
    app.state.reloj = reloj
    app.state.zona = zona
    app.state.dominio_amazon = dominio_amazon
    app.state.configurador = configurador
    app.state.al_dia = al_dia
    app.state.altas = altas
    app.state.compras = compras
    app.state.reanudar = reanudar
    app.state.locales = locales
    app.add_middleware(_CabecerasDeSeguridad)
    app.add_exception_handler(ErrorHttp, _http)
    app.add_exception_handler(RequestValidationError, _validacion)
    app.add_exception_handler(ErrorApi, _error_api)
    app.add_exception_handler(FiltroInvalido, _filtro_invalido)
    app.add_exception_handler(DemasiadasFilas, _demasiadas_filas)
    app.add_exception_handler(Exception, _inesperado)
    montar_rutas_de_acceso(app)
    montar_ruta_del_tema(app)
    for ruta in (*router.routes, *router_vistas.routes):
        # Una a una (no ``include_router``): el acceso global llega a cada ruta y la lista de
        # rutas de la app sigue siendo de ``APIRoute``.
        app.add_api_route(ruta.path, ruta.endpoint, methods=sorted(ruta.methods))  # type: ignore[attr-defined]
    app.mount(_PREFIJO_ESTATICOS, StaticFiles(directory=DIRECTORIO_ESTATICOS), name="estaticos")
    return app
