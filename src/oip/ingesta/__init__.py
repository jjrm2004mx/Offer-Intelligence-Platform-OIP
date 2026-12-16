"""``oip-ingesta``: el servicio del Core que atiende al Worker (CMP-65; CTR-24; T66).

- ``recepcion``: qué se hace con cada llamada (sin HTTP).
- ``app``: la aplicación FastAPI (token, códigos HTTP y la vuelta del planificador).

Solo recibe: ningún módulo de aquí abre conexiones de red (DEC-173; gate de egress).
"""

from __future__ import annotations

import re
from pathlib import Path

__all__ = ["ErrorToken", "LARGO_MINIMO_TOKEN", "leer_token"]

#: Largo mínimo del token del secreto ``oip_ingesta_token`` (32 = 192 bits en base64).
LARGO_MINIMO_TOKEN = 32
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]+")


class ErrorToken(Exception):
    """El secreto del token no sirve. El mensaje lleva el nombre del archivo, nunca su contenido."""


def leer_token(ruta: Path) -> str:
    """El token del archivo ``ruta`` (el ``podman secret`` montado): una sola línea de al menos
    ``LARGO_MINIMO_TOKEN`` caracteres sin espacios (sin el salto de línea final)."""
    try:
        texto = Path(ruta).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise ErrorToken(f"no se pudo leer el secreto {Path(ruta).name}") from None
    token = texto.removesuffix("\n").removesuffix("\r")
    if len(token) < LARGO_MINIMO_TOKEN or not _TOKEN.fullmatch(token):
        raise ErrorToken(
            f"el secreto {Path(ruta).name} no es un token válido (una línea de al menos "
            f"{LARGO_MINIMO_TOKEN} caracteres sin espacios)"
        )
    return token
