"""Cliente de Telegram (CMP-52; design.md §9 y §16 "Egress" y "Token"; RNF-1, RNF-5).

Único módulo del Core con red (lo vigila ``scripts/check-egress.sh``): un ``POST`` a
``https://api.telegram.org/bot<token>/sendMessage`` con ``urllib.request`` y el contexto TLS del
sistema, sin redirecciones ni dependencias nuevas. La URL base es fija.

``EmisorTelegram.enviar`` nunca lanza por una falla de red o de Telegram: devuelve un ``Envio``
entregado (``ok: true``) o fallido con un código corto (``TIEMPO``, ``HTTP_429``, ``HTTP_5XX``,
``RED``, ``RESPUESTA``), sin el texto de la respuesta. El token no aparece en ``repr``, en los
mensajes de las excepciones ni en los logs; tampoco se registra el texto del mensaje.

``EmisorFalso`` entrega o falla según un guion, sin red: lo usan todas las pruebas.

La entrega es "al menos una vez": si el tiempo se agota después de que Telegram aceptó el
mensaje, el envío queda como ``TIEMPO`` y el reintento (T59) lo duplica.

El bot (``getUpdates``, T62) no es de esta tarea.
"""

import json
import logging
import re
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol

__all__ = [
    "RUTA_TOKEN",
    "URL_BASE",
    "Boton",
    "CodigoFalla",
    "Emisor",
    "EmisorFalso",
    "EmisorTelegram",
    "Envio",
    "ErrorTelegram",
    "leer_token",
]

URL_BASE = "https://api.telegram.org"
RUTA_TOKEN = Path("/run/secrets/oip_telegram_token")
TIEMPO_LIMITE_S = 10
_LIMITE_RESPUESTA = 1_000_000
_LIMITE_DATO_BOTON = 64
# Formato de los tokens de BotFather: "<id del bot>:<secreto de [A-Za-z0-9_-]>" (hoy el secreto
# trae 35; se aceptan de 30 a 100). Solo ASCII. Validarlo impide que el token cambie la ruta
# de la URL.
_FORMATO_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{30,100}", re.ASCII)

_log = logging.getLogger(__name__)


class ErrorTelegram(Exception):
    """Error de configuración del emisor. Su mensaje nunca lleva el token ni la ruta completa
    del secreto."""


class CodigoFalla(StrEnum):
    """Código corto de un envío fallido (design.md §9): es lo único que se guarda (TAB-17)."""

    TIEMPO = "TIEMPO"
    HTTP_429 = "HTTP_429"
    HTTP_5XX = "HTTP_5XX"
    RED = "RED"
    RESPUESTA = "RESPUESTA"


@dataclass(frozen=True)
class Envio:
    """Resultado de un envío. ``instante`` es el del reloj inyectado al volver; si se entregó,
    es la hora de entrega (S-29). ``id_mensaje`` es el de Telegram, si lo dio."""

    entregado: bool
    instante: datetime
    codigo_error: CodigoFalla | None = None
    id_mensaje: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.instante, datetime) or self.instante.utcoffset() is None:
            raise ValueError("instante: se esperaba un datetime con zona horaria")
        if self.entregado != (self.codigo_error is None):
            raise ValueError("codigo_error: solo y siempre en un envío fallido")
        if self.codigo_error is not None and not isinstance(self.codigo_error, CodigoFalla):
            raise ValueError("codigo_error: se esperaba un CodigoFalla")


@dataclass(frozen=True)
class Boton:
    """Botón en línea (``inline_keyboard``); ``dato`` es el ``callback_data`` que lee el bot."""

    texto: str
    dato: str

    def __post_init__(self) -> None:
        if not isinstance(self.texto, str) or not self.texto.strip():
            raise ValueError("Boton.texto: se esperaba un texto no vacío")
        if not isinstance(self.dato, str) or not self.dato:
            raise ValueError("Boton.dato: se esperaba un texto no vacío")
        if len(self.dato.encode("utf-8")) > _LIMITE_DATO_BOTON:
            raise ValueError(f"Boton.dato: a lo más {_LIMITE_DATO_BOTON} bytes (Telegram)")


Botones = Sequence[Sequence[Boton]]
Reloj = Callable[[], datetime]
Abrir = Callable[..., HTTPResponse]


class Emisor(Protocol):
    def enviar(self, html: str, botones: Botones | None = None) -> Envio: ...


def _reloj_utc() -> datetime:
    return datetime.now(UTC)


def _exigir_reloj(reloj: object) -> None:
    if not callable(reloj):
        raise TypeError("reloj: se esperaba una función que devuelva un datetime")


def _leer_reloj(reloj: Reloj) -> datetime:
    instante = reloj()
    if not isinstance(instante, datetime) or instante.utcoffset() is None:
        raise ValueError("reloj: se esperaba un datetime con zona horaria")
    return instante


def _exigir_html(html: object) -> None:
    if not isinstance(html, str) or not html.strip():
        raise ValueError("html: se esperaba el texto del mensaje")


def _teclado(botones: Botones | None) -> dict[str, object] | None:
    if botones is None:
        return None
    if isinstance(botones, (str, bytes)) or not isinstance(botones, Sequence):
        raise ValueError("botones: se esperaba una lista de filas de Boton")
    filas: list[list[dict[str, str]]] = []
    for fila in botones:
        if isinstance(fila, (str, bytes)) or not isinstance(fila, Sequence) or not fila:
            raise ValueError("botones: cada fila es una lista no vacía de Boton")
        if not all(isinstance(b, Boton) for b in fila):
            raise ValueError("botones: cada fila es una lista no vacía de Boton")
        filas.append([{"text": b.texto, "callback_data": b.dato} for b in fila])
    if not filas:
        raise ValueError("botones: sin filas, pasa None")
    return {"inline_keyboard": filas}


def _exigir_token(token: object) -> str:
    if not isinstance(token, str) or _FORMATO_TOKEN.fullmatch(token) is None:
        raise ErrorTelegram("el token de Telegram no tiene el formato esperado")
    return token


def leer_token(ruta: Path = RUTA_TOKEN) -> str:
    """Lee el token del ``podman secret`` ``oip_telegram_token``. El error nombra solo el
    archivo, nunca la ruta completa ni el contenido."""
    if not isinstance(ruta, Path):
        raise TypeError("ruta: se esperaba un Path")
    error: ErrorTelegram | None = None
    try:
        texto = ruta.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        error = ErrorTelegram(f"no se pudo leer el secreto {ruta.name}")
    if error is not None:
        raise error
    token = texto.strip()
    if not token:
        raise ErrorTelegram(f"el secreto {ruta.name} está vacío")
    try:
        return _exigir_token(token)
    except ErrorTelegram:
        error = ErrorTelegram(f"el secreto {ruta.name} no tiene el formato de un token de Telegram")
    raise error


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    """Una redirección no se sigue (sería otro host): queda como ``HTTPError`` 3xx."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def _abrir_por_defecto(solicitud: urllib.request.Request, timeout: float) -> HTTPResponse:
    abridor = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _SinRedirecciones(),
    )
    return abridor.open(solicitud, timeout=timeout)


def _codigo_http(estado: int) -> CodigoFalla:
    if estado == 429:
        return CodigoFalla.HTTP_429
    if 500 <= estado <= 599:
        return CodigoFalla.HTTP_5XX
    return CodigoFalla.RESPUESTA


def _es_tiempo(error: BaseException) -> bool:
    if isinstance(error, TimeoutError):
        return True
    razon = getattr(error, "reason", None)
    return isinstance(razon, TimeoutError) or (
        isinstance(razon, str) and "timed out" in razon.lower()
    )


def _id_mensaje(cuerpo: object) -> int | None:
    resultado = cuerpo.get("result") if isinstance(cuerpo, dict) else None
    ident = resultado.get("message_id") if isinstance(resultado, dict) else None
    return ident if isinstance(ident, int) and not isinstance(ident, bool) else None


class EmisorTelegram:
    """Envía mensajes HTML al ``chat_id`` permitido (``alerts.telegram.chat_id``; DEC-211).

    ``abrir`` sustituye la apertura de la solicitud en las pruebas (firma de ``urlopen``:
    ``abrir(solicitud, timeout=...)``); por omisión usa ``urllib`` con TLS del sistema y sin
    redirecciones."""

    __slots__ = ("_abrir", "_chat_id", "_reloj", "_tiempo_limite", "_token")

    def __init__(
        self,
        token: str,
        chat_id: int,
        tiempo_limite: float = TIEMPO_LIMITE_S,
        *,
        reloj: Reloj = _reloj_utc,
        abrir: Abrir = _abrir_por_defecto,
    ) -> None:
        self._token = _exigir_token(token)
        if not isinstance(chat_id, int) or isinstance(chat_id, bool):
            raise ValueError("chat_id: se esperaba un entero (alerts.telegram.chat_id)")
        if (
            isinstance(tiempo_limite, bool)
            or not isinstance(tiempo_limite, (int, float))
            or not 0 < tiempo_limite <= 60
        ):
            raise ValueError("tiempo_limite: se esperaban segundos entre 0 y 60")
        _exigir_reloj(reloj)
        if not callable(abrir):
            raise TypeError("abrir: se esperaba una función con la firma de urlopen")
        self._chat_id = chat_id
        self._tiempo_limite = tiempo_limite
        self._reloj = reloj
        self._abrir = abrir

    def __repr__(self) -> str:
        return f"EmisorTelegram(chat_id={self._chat_id}, token=<oculto>)"

    __str__ = __repr__

    def __reduce__(self) -> object:
        raise TypeError("EmisorTelegram no se serializa (lleva el token)")

    def _solicitud(self, html: str, botones: Botones | None) -> urllib.request.Request:
        cuerpo: dict[str, object] = {
            "chat_id": self._chat_id,
            "text": html,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        teclado = _teclado(botones)
        if teclado is not None:
            cuerpo["reply_markup"] = teclado
        # URL fija https (URL_BASE): S310 no aplica.
        return urllib.request.Request(  # noqa: S310
            f"{URL_BASE}/bot{self._token}/sendMessage",
            data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

    def _falla(self, codigo: CodigoFalla) -> Envio:
        _log.warning("envío a Telegram fallido: %s", codigo.value)
        return Envio(entregado=False, instante=_leer_reloj(self._reloj), codigo_error=codigo)

    def enviar(self, html: str, botones: Botones | None = None) -> Envio:
        """Un intento de envío; los reintentos son de la ventana (CMP-50) y del servicio."""
        _exigir_html(html)
        solicitud = self._solicitud(html, botones)
        codigo: CodigoFalla | None = None
        cuerpo: object = None
        try:
            with self._abrir(solicitud, timeout=self._tiempo_limite) as respuesta:
                estado = getattr(respuesta, "status", None)
                if estado != 200:
                    codigo = (
                        _codigo_http(estado) if isinstance(estado, int) else CodigoFalla.RESPUESTA
                    )
                else:
                    crudo = respuesta.read(_LIMITE_RESPUESTA + 1)
                    if not isinstance(crudo, bytes) or len(crudo) > _LIMITE_RESPUESTA:
                        codigo = CodigoFalla.RESPUESTA
                    else:
                        cuerpo = json.loads(crudo)
        except urllib.error.HTTPError as error:
            # HTTPError también es una respuesta abierta (y su ``url`` lleva el token).
            codigo = _codigo_http(error.code)
            error.close()
        except Exception as error:  # noqa: BLE001 - toda falla es un código corto, sin texto
            codigo = CodigoFalla.TIEMPO if _es_tiempo(error) else _codigo_red(error)
        if codigo is not None:
            return self._falla(codigo)
        if not isinstance(cuerpo, dict) or cuerpo.get("ok") is not True:
            return self._falla(CodigoFalla.RESPUESTA)
        envio = Envio(
            entregado=True, instante=_leer_reloj(self._reloj), id_mensaje=_id_mensaje(cuerpo)
        )
        _log.info("aviso entregado a Telegram")
        return envio


def _codigo_red(error: BaseException) -> CodigoFalla:
    if isinstance(error, (ValueError, RecursionError)):  # JSON mal formado o muy anidado
        return CodigoFalla.RESPUESTA
    return CodigoFalla.RED


class EmisorFalso:
    """Emisor de pruebas: cada intento toma el siguiente paso del guion, ``True`` (entregado)
    o un ``CodigoFalla`` (fallido). Guarda lo que se le pidió enviar en ``enviados``. Sin red."""

    def __init__(
        self, guion: Iterable[bool | CodigoFalla | str], *, reloj: Reloj = _reloj_utc
    ) -> None:
        pasos: list[bool | CodigoFalla] = []
        for paso in guion:
            if paso is True:
                pasos.append(True)
            elif isinstance(paso, str) and not isinstance(paso, bool):
                try:
                    pasos.append(CodigoFalla(paso))
                except ValueError:
                    raise ValueError(f"guion: paso desconocido {paso!r}") from None
            else:
                raise ValueError("guion: cada paso es True o un CodigoFalla")
        _exigir_reloj(reloj)
        self._pasos = pasos
        self._reloj = reloj
        self.enviados: list[tuple[str, Botones | None]] = []

    @property
    def pendientes(self) -> int:
        return len(self._pasos) - len(self.enviados)

    def enviar(self, html: str, botones: Botones | None = None) -> Envio:
        _exigir_html(html)
        _teclado(botones)
        if self.pendientes <= 0:
            raise AssertionError("EmisorFalso: el guion no tiene más intentos")
        paso = self._pasos[len(self.enviados)]
        self.enviados.append((html, botones))
        instante = _leer_reloj(self._reloj)
        if paso is True:
            return Envio(entregado=True, instante=instante, id_mensaje=len(self.enviados))
        return Envio(entregado=False, instante=instante, codigo_error=paso)
