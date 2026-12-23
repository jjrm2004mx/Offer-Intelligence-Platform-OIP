"""Lo que las pantallas leen de una solicitud del navegador: el formulario, el tema y a dónde
volver (CMP-36; DEC-188, DEC-360).

- El formulario se lee con la biblioteca estándar (DEC-338 deja fuera ``python-multipart``) y con
  un tope que corta al pasarlo.
- El tema vive en la cookie ``oip_tema``: es de la pantalla, no del negocio ni de la sesión.
  ``base.html`` y ``entrar.html`` lo ponen en ``<html data-tema="…">``; sin cookie manda el
  sistema.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from starlette.exceptions import HTTPException as ErrorHttp

__all__ = [
    "COOKIE_TEMA",
    "MAX_FORMULARIO",
    "campos_de",
    "montar_ruta_del_tema",
    "quiere_html",
    "tema_de",
    "volver_a",
]

MAX_FORMULARIO = 8192
COOKIE_TEMA = "oip_tema"
_FORMULARIO = "application/x-www-form-urlencoded"
_TEMAS = ("claro", "oscuro")
_SISTEMA = "sistema"
_UN_ANIO = 365 * 24 * 3600


def quiere_html(solicitud: Request) -> bool:
    """El navegador pide una pantalla (``Accept: text/html``); la API y las pruebas, no."""
    return "text/html" in solicitud.headers.get("accept", "")


async def campos_de(solicitud: Request, maximo: int = MAX_FORMULARIO) -> dict[str, list[str]]:
    """Los campos del formulario, también los vacíos; ``400`` si es de otro tipo o pasa de
    ``maximo`` bytes."""
    tipo = solicitud.headers.get("content-type", "").split(";")[0].strip().lower()
    if tipo != _FORMULARIO:
        raise ErrorHttp(400)
    cuerpo = b""
    async for trozo in solicitud.stream():
        cuerpo += trozo
        if len(cuerpo) > maximo:
            raise ErrorHttp(400)
    return parse_qs(cuerpo.decode("utf-8", errors="replace"), keep_blank_values=True)


def tema_de(solicitud: Request) -> str | None:
    """``claro`` u ``oscuro`` si se eligió uno; ``None``: como el sistema."""
    elegido = solicitud.cookies.get(COOKIE_TEMA)
    return elegido if elegido in _TEMAS else None


def volver_a(solicitud: Request, omision: str = "/") -> str:
    """La pantalla desde la que se mandó el formulario (``Referer`` de este mismo servicio), como
    ruta local; ``omision`` si no viene o es de otro sitio."""
    partes = urlsplit(solicitud.headers.get("referer", ""))
    host = solicitud.headers.get("host", "")
    if not host or partes.netloc != host:
        return omision
    ruta = "/" + partes.path.lstrip("/")
    return f"{ruta}?{partes.query}" if partes.query else ruta


def montar_ruta_del_tema(app: FastAPI) -> None:

    @app.post("/tema", include_in_schema=False)
    async def elegir_tema(solicitud: Request) -> Response:
        if not solicitud.app.state.acceso.origen_permitido(solicitud):
            raise ErrorHttp(403)
        tema = (await campos_de(solicitud)).get("tema", [""])[0]
        if tema not in (*_TEMAS, _SISTEMA):
            raise ErrorHttp(400)
        respuesta = RedirectResponse(volver_a(solicitud), status_code=303)
        if tema == _SISTEMA:
            respuesta.delete_cookie(COOKIE_TEMA, path="/")
        else:
            respuesta.set_cookie(
                COOKIE_TEMA,
                tema,
                max_age=_UN_ANIO,
                path="/",
                httponly=True,
                samesite="strict",
                secure=False,  # HTTP dentro de la VPN (DEC-339)
            )
        return respuesta
