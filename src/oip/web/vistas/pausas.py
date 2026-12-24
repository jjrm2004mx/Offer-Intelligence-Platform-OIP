"""Pantalla de comercios en pausa (CMP-110; DEC-375): por qué se pausó cada uno, qué pasa al
reanudarlo y el botón para hacerlo.

La pausa es la de RN-010 §4.3: OIP deja de consultar un comercio que bloqueó demasiadas consultas.
Reanudar la autoriza, igual que ``oip adquisicion autorizar``; no consulta nada desde aquí, no
enciende un comercio apagado y no quita el tope del día. Pide la sesión de Jesús: un token lee.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from oip.lectura import textos
from oip.lectura.modelos import Hoy
from oip.web.api import ErrorApi
from oip.web.vistas._comun import (
    _consultas,
    _Formulario,
    _pantalla,
    _responder,
    _url,
    con_formulario,
)

router = APIRouter()

_RUTA = "/pausas"
_DE_LA_API = "Reanudar un comercio exige entrar con tu usuario; un token solo puede leer."
_SIN_PERMISO = "El tablero no tiene permiso de reanudar comercios."
_INCOMPLETO = "El formulario no está completo. Abre la pantalla de nuevo."


def _puede_guardar(solicitud: Request) -> bool:
    reanudar = solicitud.app.state.reanudar
    return reanudar is not None and reanudar.puede_guardar


def _listo(hoy: Hoy, codigo: str | None) -> dict[str, Any] | None:
    """El mensaje de después de reanudar ``codigo``: ``otra`` si mientras tanto empezó una pausa
    nueva y ``cuando``, qué falta para que se vuelva a consultar (``None``: no se consulta por un
    servicio externo o está apagado). Un código que no es de un comercio no dice nada."""
    if codigo is None or textos.comercio(codigo) == codigo:
        return None
    consultas = next((c for c in hoy.consultas if c.comercio.codigo == codigo), None)
    if consultas is None:
        cuando = None
    elif consultas.agotadas or consultas.usadas >= consultas.tope:
        cuando = "Hoy ya no le quedan consultas: sigue mañana."
    elif not hoy.worker_activo:
        cuando = "Se vuelve a consultar cuando tu PC esté encendida y el Worker abierto."
    else:
        cuando = "OIP lo vuelve a consultar en su siguiente vuelta."
    return {
        "comercio": textos.comercio(codigo),
        "otra": any(p.comercio.codigo == codigo for p in hoy.pausas),
        "cuando": cuando,
    }


@router.get(_RUTA)
@_pantalla
def lista(solicitud: Request) -> Response:
    p = _Formulario(solicitud, frozenset({"reanudado"}))
    hoy = _consultas(solicitud).hoy(solicitud.app.state.reloj())
    return _responder(
        solicitud,
        "pausas.html",
        activa="inicio",
        pausas=hoy.pausas,
        listo=_listo(hoy, p.uno("reanudado")),
        puede_guardar=_puede_guardar(solicitud),
    )


def _inicio(texto: str) -> datetime:
    try:
        inicio = datetime.fromisoformat(texto)
    except ValueError:
        raise ErrorApi(400, _INCOMPLETO) from None
    if inicio.tzinfo is None:
        raise ErrorApi(400, _INCOMPLETO)
    return inicio


@_pantalla
def _reanudar(solicitud: Request, campos: dict[str, list[str]]) -> Response:
    usuario = solicitud.app.state.acceso.usuario_de(solicitud)
    if usuario is None:
        raise ErrorApi(403, _DE_LA_API)
    if not _puede_guardar(solicitud):
        raise ErrorApi(403, _SIN_PERMISO)
    comercio = (campos.get("comercio") or [""])[-1]
    inicio = _inicio((campos.get("inicio") or [""])[-1])
    # Si ya no estaba vigente (enviado dos veces, o terminó sola), la lista dice cómo quedó.
    solicitud.app.state.reanudar.reanudar(comercio, inicio, usuario, solicitud.app.state.reloj())
    return RedirectResponse(_url(_RUTA, {"reanudado": [comercio]}), status_code=303)


@router.post(f"{_RUTA}/reanudar")
async def enviar_reanudar(solicitud: Request) -> Response:
    return await con_formulario(solicitud, _reanudar)
