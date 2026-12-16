"""Datos firmados de los botones del bot (CMP-57; DEC-343; guía de estilo §10.2).

Cada botón en línea lleva en su ``callback_data`` la acción y la evaluación del aviso, con una
firma HMAC-SHA256 truncada, para que un dato alterado o fabricado no se acepte (design.md §16
"Bot"). La clave se deriva del token del bot con HMAC-SHA256 (algoritmos aprobados por FIPS
140-3; sin scrypt ni MD5): quien no tiene el token no puede firmar. El token nunca se guarda ni
aparece en ``repr``.

Formato (39 bytes, Telegram admite 64): ``<acción, 1 carácter><id de la evaluación, 22 en
base64url><firma, 16 en base64url>``. La tienda no viaja en el dato: el bot la lee de la
evaluación (su ``store_code``).

Puro: sin reloj, sin I/O y sin red.
"""

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

__all__ = ["LARGO_DATO", "AccionBoton", "Boton", "DatoBoton", "FirmaBotones"]

_CONTEXTO = b"oip-bot/callback_data/v1"
_LARGO_ID = 22  # 16 bytes en base64url sin relleno
_BYTES_FIRMA = 12  # 96 bits
_LARGO_FIRMA = 16  # 12 bytes en base64url
LARGO_DATO = 1 + _LARGO_ID + _LARGO_FIRMA
#: Telegram admite hasta 64 bytes de ``callback_data``.
_LIMITE_DATO_BOTON = 64


@dataclass(frozen=True)
class Boton:
    """Botón en línea (``inline_keyboard``); ``dato`` es el ``callback_data`` que lee el bot.
    Vive aquí (T63) para que el bot lo use sin importar el cliente de Telegram, que lo
    reexporta (``oip.avisos.telegram.Boton``)."""

    texto: str
    dato: str

    def __post_init__(self) -> None:
        if not isinstance(self.texto, str) or not self.texto.strip():
            raise ValueError("Boton.texto: se esperaba un texto no vacío")
        if not isinstance(self.dato, str) or not self.dato:
            raise ValueError("Boton.dato: se esperaba un texto no vacío")
        if len(self.dato.encode("utf-8")) > _LIMITE_DATO_BOTON:
            raise ValueError(f"Boton.dato: a lo más {_LIMITE_DATO_BOTON} bytes (Telegram)")


class AccionBoton(StrEnum):
    """Acción de un botón. Las cuatro de visita son los ``result`` de ``store_visit``."""

    RECONSULTAR = "R"
    REGISTRAR_VISITA = "V"
    FOUND = "F"
    NOT_FOUND = "N"
    DIFFERENT_PRICE = "D"
    CONFIRMED_BY_CALL = "C"


@dataclass(frozen=True)
class DatoBoton:
    """Lo que lleva un botón: la acción y la evaluación del aviso."""

    accion: AccionBoton
    evaluacion: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.accion, AccionBoton):
            raise TypeError("accion: se esperaba un AccionBoton")
        if not isinstance(self.evaluacion, UUID):
            raise TypeError("evaluacion: se esperaba un UUID")


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).decode("ascii").rstrip("=")


def _de_b64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


class FirmaBotones:
    """Firma y lee el ``callback_data`` con una clave derivada del token del bot."""

    __slots__ = ("_clave",)

    def __init__(self, token: str) -> None:
        if not isinstance(token, str) or not token.strip():
            raise ValueError("token: se esperaba el token del bot")
        self._clave = hmac.new(token.encode("utf-8"), _CONTEXTO, hashlib.sha256).digest()

    def __repr__(self) -> str:
        return "FirmaBotones(<clave oculta>)"

    __str__ = __repr__

    def __reduce__(self) -> object:
        raise TypeError("FirmaBotones no se serializa (lleva la clave)")

    def _firma(self, accion: AccionBoton, evaluacion: UUID) -> bytes:
        mensaje = accion.value.encode("ascii") + evaluacion.bytes
        return hmac.new(self._clave, mensaje, hashlib.sha256).digest()[:_BYTES_FIRMA]

    def firmar(self, dato: DatoBoton) -> str:
        if not isinstance(dato, DatoBoton):
            raise TypeError("dato: se esperaba un DatoBoton")
        firma = self._firma(dato.accion, dato.evaluacion)
        return dato.accion.value + _b64(dato.evaluacion.bytes) + _b64(firma)

    def leer(self, texto: object) -> DatoBoton | None:
        """El dato de un ``callback_data``, o ``None`` si no es uno firmado con esta clave
        (alterado, fabricado, de otro token o con otro formato). Nunca levanta."""
        if not isinstance(texto, str) or len(texto) != LARGO_DATO or not texto.isascii():
            return None
        try:
            accion = AccionBoton(texto[0])
            crudo = _de_b64(texto[1 : 1 + _LARGO_ID])
            firma = _de_b64(texto[1 + _LARGO_ID :])
        except (ValueError, binascii.Error):
            return None
        if len(crudo) != 16 or len(firma) != _BYTES_FIRMA:
            return None
        # Solo la forma canónica: otra codificación de los mismos bytes no se acepta.
        if _b64(crudo) != texto[1 : 1 + _LARGO_ID] or _b64(firma) != texto[1 + _LARGO_ID :]:
            return None
        evaluacion = UUID(bytes=crudo)
        if not hmac.compare_digest(firma, self._firma(accion, evaluacion)):
            return None
        return DatoBoton(accion, evaluacion)
