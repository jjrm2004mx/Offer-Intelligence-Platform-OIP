"""Servicio FastAPI ``oip-ingesta`` (CMP-65; CTR-24 v1; T66).

Cinco rutas, todas ``POST`` y todas con ``Authorization: Bearer <token>``:

- ``/v1/latido`` → ``200 {}`` o ``409 {"error": "IDENTIDAD"}`` (A6 b).
- ``/v1/ajustes`` → ``200`` con los topes de SerpApi y el horario de la PC (DEC-378).
- ``/v1/trabajos/tomar`` → ``200`` con el trabajo o ``204`` sin cuerpo.
- ``/v1/resultados`` → ``200 {"accepted", "rejected"}``.
- ``/v1/descubrimientos`` → ``200 {"aceptados", "nuevos", "aTrack", "rejected"}`` (DEC-355,
  CTR-35; T77).

Reglas:

- **Token:** el del secreto ``oip_ingesta_token``. Se compara la huella ``sha256`` del que llega
  con la del esperado con ``hmac.compare_digest`` (tiempo constante, sin revelar el largo;
  FIPS: solo ``hashlib.sha256`` y ``hmac``). Sin token o con uno distinto: ``401`` **sin
  detalle** (cuerpo vacío) antes de leer el cuerpo.
- **Errores:** ``422 {"error": "CUERPO INVÁLIDO", "field": <campo>}`` (CTR-24 no se cumple),
  ``404 {"error": "TRABAJO DESCONOCIDO"}``, ``413`` (cuerpo de más de ``MAX_CUERPO``),
  ``503 {"error": "SIN CONFIGURACIÓN"}`` o ``503 {"error": "BASE NO DISPONIBLE"}`` (el Worker
  reintenta). Nunca el cuerpo, el token, la URL de la base ni valores (RNF-8).
- Sin documentación (``/docs``, ``/openapi.json``): nadie más que el Worker llama aquí.
- **Planificador:** si se da ``tick``, la aplicación corre ``tick(reloj())`` cada ``cada_s``
  segundos mientras vive (design.md §3 punto 1: cada minuto en ``oip-ingesta``). Una vuelta que
  falla se registra (solo su clase) y no detiene el servicio.
- El reloj se lee **aquí** (borde) y se pasa a la recepción.

No abre conexiones de red: solo responde (el gate de egress lo revisa).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import hmac
import logging
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from oip.ingesta.recepcion import (
    MAX_CUERPO,
    CuerpoInvalido,
    RecepcionIngesta,
    SinConfiguracion,
    TrabajoDesconocido,
)
from oip.persistencia.repositorios import ErrorRepositorio

__all__ = ["crear_app"]

_log = logging.getLogger("oip.ingesta")

Reloj = Callable[[], dt.datetime]


def _huella(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class _CuerpoGrande(Exception):
    pass


async def _cuerpo(request: Request) -> bytes:
    """El cuerpo, sin pasar de ``MAX_CUERPO`` (no se lee de más aunque mienta el largo)."""
    largo = request.headers.get("content-length")
    if largo is not None and (not largo.isdigit() or int(largo) > MAX_CUERPO):
        raise _CuerpoGrande
    partes: list[bytes] = []
    total = 0
    async for parte in request.stream():
        total += len(parte)
        if total > MAX_CUERPO:
            raise _CuerpoGrande
        partes.append(parte)
    return b"".join(partes)


def _json(estado: int, datos: Any) -> JSONResponse:
    return JSONResponse(datos, status_code=estado)


def crear_app(
    recepcion: RecepcionIngesta,
    token: str,
    reloj: Reloj,
    *,
    tick: Callable[[dt.datetime], object] | None = None,
    cada_s: float = 60.0,
) -> FastAPI:
    """La aplicación de ``oip-ingesta``. ``token`` es el del secreto (no vacío)."""
    if not isinstance(token, str) or not token.strip():
        raise ValueError("token: el del secreto oip_ingesta_token, no vacío")
    esperado = _huella(token)
    del token

    @contextlib.asynccontextmanager
    async def _vida(_: FastAPI) -> AsyncIterator[None]:
        # Un hilo (no una tarea de asyncio: el gate de egress no deja importarlo en el Core)
        # que da una vuelta, espera ``cada_s`` y repite hasta que la aplicación se apaga.
        alto = threading.Event()
        hilo: threading.Thread | None = None
        if tick is not None:
            vuelta = tick

            def _planificar() -> None:
                while not alto.is_set():
                    try:
                        vuelta(reloj())
                    except Exception as error:  # noqa: BLE001 - una vuelta no tira el servicio
                        _log.warning(
                            "oip-ingesta: la vuelta del planificador falló (%s)",
                            type(error).__name__,
                        )
                    alto.wait(cada_s)

            hilo = threading.Thread(target=_planificar, name="oip-ingesta-tick", daemon=True)
            hilo.start()
        try:
            yield
        finally:
            alto.set()
            if hilo is not None:
                hilo.join(timeout=30)

    app = FastAPI(
        title="oip-ingesta",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_vida,
    )

    def _autorizado(request: Request) -> bool:
        valor = request.headers.get("authorization") or ""
        esquema, _, presentado = valor.partition(" ")
        if esquema.lower() != "bearer" or not presentado.strip():
            return False
        return hmac.compare_digest(_huella(presentado.strip()), esperado)

    async def _atender(
        request: Request, accion: Callable[[bytes, dt.datetime], Any]
    ) -> tuple[Any, Response | None]:
        if not _autorizado(request):
            return None, Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        try:
            cuerpo = await _cuerpo(request)
            return await run_in_threadpool(accion, cuerpo, reloj()), None
        except _CuerpoGrande:
            return None, _json(413, {"error": "CUERPO DEMASIADO GRANDE"})
        except CuerpoInvalido as error:
            return None, _json(422, {"error": "CUERPO INVÁLIDO", "field": error.campo})
        except TrabajoDesconocido:
            return None, _json(404, {"error": "TRABAJO DESCONOCIDO"})
        except SinConfiguracion:
            return None, _json(503, {"error": "SIN CONFIGURACIÓN"})
        except ErrorRepositorio as error:
            _log.warning("oip-ingesta: la base no respondió (%s)", type(error).__name__)
            return None, _json(503, {"error": "BASE NO DISPONIBLE"})

    @app.post("/v1/latido")
    async def latido(request: Request) -> Response:
        aceptado, error = await _atender(request, recepcion.latido)
        if error is not None:
            return error
        if not aceptado:
            return _json(409, {"error": "IDENTIDAD"})
        return _json(200, {})

    @app.post("/v1/ajustes")
    async def ajustes(request: Request) -> Response:
        respuesta, error = await _atender(request, recepcion.ajustes)
        if error is not None:
            return error
        return _json(200, respuesta)

    @app.post("/v1/trabajos/tomar")
    async def tomar(request: Request) -> Response:
        trabajo, error = await _atender(request, recepcion.tomar)
        if error is not None:
            return error
        if trabajo is None:
            return Response(status_code=204)
        return _json(200, trabajo)

    @app.post("/v1/resultados")
    async def resultados(request: Request) -> Response:
        respuesta, error = await _atender(request, recepcion.resultados)
        if error is not None:
            return error
        return _json(200, respuesta)

    @app.post("/v1/descubrimientos")
    async def descubrimientos(request: Request) -> Response:
        respuesta, error = await _atender(request, recepcion.descubrimientos)
        if error is not None:
            return error
        return _json(200, respuesta)

    return app
