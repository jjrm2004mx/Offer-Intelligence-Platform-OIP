"""Cliente de Telegram (CMP-52; design.md §9 y §16 "Egress" y "Token"; RNF-1, RNF-5).

Único módulo del Core con red (lo vigila ``scripts/check-egress.sh``): un ``POST`` a
``https://api.telegram.org/bot<token>/sendMessage`` (avisos) o ``/getUpdates`` (bot, T62) con
``urllib.request`` y el contexto TLS del sistema, sin redirecciones ni dependencias nuevas. La
URL base es fija.

``EmisorTelegram.enviar`` nunca lanza por una falla de red o de Telegram: devuelve un ``Envio``
entregado (``ok: true``) o fallido con un código corto (``TIEMPO``, ``HTTP_429``, ``HTTP_5XX``,
``RED``, ``RESPUESTA``), sin el texto de la respuesta. El token no aparece en ``repr``, en los
mensajes de las excepciones ni en los logs; tampoco se registra el texto del mensaje.

``EmisorFalso`` entrega o falla según un guion, sin red: lo usan todas las pruebas.

La entrega es "al menos una vez": si el tiempo se agota después de que Telegram aceptó el
mensaje, el envío queda como ``TIEMPO`` y el reintento (T59) lo duplica.

``EmisorTelegram.recibir(desplazamiento, espera_s)`` (bot, T62; DEC-343) pide las
actualizaciones con sondeo largo (``timeout`` 50 s; solo ``message`` y ``callback_query``) y
devuelve una ``Recepcion`` con cada una ya leída (``Actualizacion``) o el código corto de la
falla, igual que ``enviar``: nunca lanza por la red y no registra el texto, el
``callback_data`` ni el ``chat_id``. Una actualización sin ``update_id`` entero se descarta.

``EmisorTelegram.responder_boton(id_callback, texto)`` (bot, T63) contesta un botón con
``answerCallbackQuery`` (quita el reloj de espera del botón y muestra un texto corto): devuelve
``True`` o ``False`` y nunca lanza por la red.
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

from oip.avisos.bot import ESPERA_S, Actualizacion, Recepcion, TipoActualizacion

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
#: ``getUpdates``: a lo más 10 actualizaciones por llamada (cada una cabe de sobra en 200 kB: un
#: texto de 4096 caracteres y el mensaje al que responde) y hasta 4 MB de respuesta, para que una
#: ráfaga de mensajes largos de otro chat no deje al bot sin poder avanzar (revisión de T62).
LIMITE_ACTUALIZACIONES = 10
_LIMITE_RESPUESTA_BOT = 4_000_000
#: ``update_id`` cabe en el ``bigint`` de TAB-20.
_MAX_UPDATE_ID = 2**63 - 1
_LIMITE_DATO_BOTON = 64
#: Telegram admite hasta 200 caracteres en el texto de ``answerCallbackQuery``.
_LIMITE_RESPUESTA_BOTON = 200
#: Lo único que el bot pide a ``getUpdates`` (design.md §9; T62).
_ACTUALIZACIONES = ("message", "callback_query")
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

    def responder_boton(self, id_callback: str, texto: str | None = None) -> bool:
        """``answerCallbackQuery`` (bot, T63): ``True`` si Telegram lo aceptó. Nunca lanza por la
        red; una falla se registra solo con su código corto."""
        cuerpo_solicitud = _respuesta_boton(id_callback, texto)
        # URL fija https (URL_BASE): S310 no aplica.
        solicitud = urllib.request.Request(  # noqa: S310
            f"{URL_BASE}/bot{self._token}/answerCallbackQuery",
            data=json.dumps(cuerpo_solicitud, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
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
            codigo = _codigo_http(error.code)  # su ``url`` lleva el token: no se usa
            error.close()
        except Exception as error:  # noqa: BLE001 - toda falla es un código corto, sin texto
            codigo = CodigoFalla.TIEMPO if _es_tiempo(error) else _codigo_red(error)
        if codigo is None and (not isinstance(cuerpo, dict) or cuerpo.get("ok") is not True):
            codigo = CodigoFalla.RESPUESTA
        if codigo is not None:
            _log.warning("answerCallbackQuery fallido: %s", codigo.value)
            return False
        return True

    def recibir(
        self,
        desplazamiento: int | None,
        espera_s: int = ESPERA_S,
        limite: int = LIMITE_ACTUALIZACIONES,
    ) -> Recepcion:
        """Un ``getUpdates`` con sondeo largo (bot, T62). ``desplazamiento`` es el ``offset``
        (confirma todo lo anterior); ``espera_s``, el ``timeout`` del sondeo (0 a 50);
        ``limite``, cuántas actualizaciones a lo más (1 a 100). El tiempo límite de la conexión
        es ``espera_s`` + ``tiempo_limite``. Nunca lanza por la red."""
        _exigir_desplazamiento(desplazamiento, espera_s, limite)
        cuerpo_solicitud: dict[str, object] = {
            "timeout": espera_s,
            "limit": limite,
            "allowed_updates": list(_ACTUALIZACIONES),
        }
        if desplazamiento is not None:
            cuerpo_solicitud["offset"] = desplazamiento
        # URL fija https (URL_BASE): S310 no aplica.
        solicitud = urllib.request.Request(  # noqa: S310
            f"{URL_BASE}/bot{self._token}/getUpdates",
            data=json.dumps(cuerpo_solicitud).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        codigo: CodigoFalla | None = None
        cuerpo: object = None
        try:
            with self._abrir(solicitud, timeout=espera_s + self._tiempo_limite) as respuesta:
                estado = getattr(respuesta, "status", None)
                if estado != 200:
                    codigo = (
                        _codigo_http(estado) if isinstance(estado, int) else CodigoFalla.RESPUESTA
                    )
                else:
                    crudo = respuesta.read(_LIMITE_RESPUESTA_BOT + 1)
                    if not isinstance(crudo, bytes) or len(crudo) > _LIMITE_RESPUESTA_BOT:
                        codigo = CodigoFalla.RESPUESTA
                    else:
                        cuerpo = json.loads(crudo)
        except urllib.error.HTTPError as error:
            codigo = _codigo_http(error.code)  # su ``url`` lleva el token: no se usa
            error.close()
        except Exception as error:  # noqa: BLE001 - toda falla es un código corto, sin texto
            codigo = CodigoFalla.TIEMPO if _es_tiempo(error) else _codigo_red(error)
        if codigo is None and (
            not isinstance(cuerpo, dict)
            or cuerpo.get("ok") is not True
            or not isinstance(cuerpo.get("result"), list)
        ):
            codigo = CodigoFalla.RESPUESTA
        if codigo is not None or not isinstance(cuerpo, dict):
            codigo = CodigoFalla.RESPUESTA if codigo is None else codigo
            _log.warning("getUpdates fallido: %s", codigo.value)
            return Recepcion(ok=False, codigo_error=codigo.value)
        leidas = [_actualizacion(u) for u in cuerpo["result"]]
        actualizaciones = tuple(a for a in leidas if a is not None)
        if len(actualizaciones) < len(leidas):
            _log.warning(
                "getUpdates: %d actualizaciones sin update_id", len(leidas) - len(actualizaciones)
            )
        return Recepcion(ok=True, actualizaciones=actualizaciones)


def _respuesta_boton(id_callback: object, texto: object) -> dict[str, object]:
    if not isinstance(id_callback, str) or not id_callback or len(id_callback) > 64:
        raise ValueError("id_callback: se esperaba el id del botón (callback_query.id)")
    cuerpo: dict[str, object] = {"callback_query_id": id_callback}
    if texto is not None:
        if not isinstance(texto, str) or not texto.strip():
            raise ValueError("texto: se esperaba un texto no vacío o None")
        cuerpo["text"] = texto[:_LIMITE_RESPUESTA_BOTON]
    return cuerpo


def _exigir_desplazamiento(
    desplazamiento: object, espera_s: object, limite: object = LIMITE_ACTUALIZACIONES
) -> None:
    if desplazamiento is not None and (
        not isinstance(desplazamiento, int) or isinstance(desplazamiento, bool)
    ):
        raise ValueError("desplazamiento: se esperaba un entero (offset) o None")
    if isinstance(espera_s, bool) or not isinstance(espera_s, int) or not 0 <= espera_s <= 50:
        raise ValueError("espera_s: se esperaban segundos enteros entre 0 y 50")
    if isinstance(limite, bool) or not isinstance(limite, int) or not 1 <= limite <= 100:
        raise ValueError("limite: se esperaba un entero entre 1 y 100")


def _entero(valor: object) -> int | None:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else None


def _texto(valor: object) -> str | None:
    return valor if isinstance(valor, str) else None


def _id_de(objeto: object, clave: str) -> int | None:
    """``objeto[clave]["id"]`` si es un entero (el chat o el usuario)."""
    dentro = objeto.get(clave) if isinstance(objeto, dict) else None
    return _entero(dentro.get("id")) if isinstance(dentro, dict) else None


def _actualizacion(crudo: object) -> Actualizacion | None:
    """Lee solo lo que usa el bot. Sin ``update_id`` entero ≥ 0, ``None`` (se descarta)."""
    if not isinstance(crudo, dict):
        return None
    ident = _entero(crudo.get("update_id"))
    if ident is None or not 0 <= ident <= _MAX_UPDATE_ID:
        return None
    mensaje = crudo.get("message")
    if isinstance(mensaje, dict):
        return Actualizacion(
            id=ident,
            tipo=TipoActualizacion.MENSAJE,
            chat_id=_id_de(mensaje, "chat"),
            desde=_id_de(mensaje, "from"),
            texto=_texto(mensaje.get("text")),
        )
    boton = crudo.get("callback_query")
    if isinstance(boton, dict):
        del_boton = boton.get("message")
        return Actualizacion(
            id=ident,
            tipo=TipoActualizacion.BOTON,
            chat_id=_id_de(del_boton, "chat"),
            desde=_id_de(boton, "from"),
            id_callback=_texto(boton.get("id")),
            dato=_texto(boton.get("data")),
            id_mensaje=_entero(del_boton.get("message_id"))
            if isinstance(del_boton, dict)
            else None,
        )
    return Actualizacion(id=ident, tipo=TipoActualizacion.OTRO)


def _codigo_red(error: BaseException) -> CodigoFalla:
    if isinstance(error, (ValueError, RecursionError)):  # JSON mal formado o muy anidado
        return CodigoFalla.RESPUESTA
    return CodigoFalla.RED


class EmisorFalso:
    """Emisor de pruebas: cada intento toma el siguiente paso del guion, ``True`` (entregado)
    o un ``CodigoFalla`` (fallido). Guarda lo que se le pidió enviar en ``enviados``. Sin red.

    ``recepciones`` (bot, T62) es el guion de ``recibir``: en cada llamada, un ``CodigoFalla``
    (falla) o las ``Actualizacion`` que llegan en ese momento. Como Telegram, guarda las que no
    se han confirmado y entrega todas las de ``update_id`` ≥ ``offset`` (las menores quedan
    confirmadas y se olvidan), así una falla no pierde nada. ``pedidos`` guarda cada
    ``(offset, espera_s)``."""

    def __init__(
        self,
        guion: Iterable[bool | CodigoFalla | str] = (),
        *,
        reloj: Reloj = _reloj_utc,
        recepciones: Iterable[Iterable[Actualizacion] | CodigoFalla | str] = (),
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
        self._recepciones: list[tuple[Actualizacion, ...] | CodigoFalla] = []
        for paso in recepciones:
            if isinstance(paso, str):
                try:
                    self._recepciones.append(CodigoFalla(paso))
                except ValueError:
                    raise ValueError(f"recepciones: paso desconocido {paso!r}") from None
                continue
            llegan = tuple(paso)
            if not all(isinstance(a, Actualizacion) for a in llegan):
                raise ValueError("recepciones: cada paso es un CodigoFalla o Actualizacion")
            self._recepciones.append(llegan)
        self._sin_confirmar: dict[int, Actualizacion] = {}
        self.pedidos: list[tuple[int | None, int]] = []
        #: Cada ``responder_boton`` (bot, T63): ``(id_callback, texto)``.
        self.respuestas: list[tuple[str, str | None]] = []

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

    def responder_boton(self, id_callback: str, texto: str | None = None) -> bool:
        cuerpo = _respuesta_boton(id_callback, texto)
        self.respuestas.append((id_callback, cuerpo.get("text")))  # type: ignore[arg-type]
        return True

    def recibir(
        self,
        desplazamiento: int | None,
        espera_s: int = ESPERA_S,
        limite: int = LIMITE_ACTUALIZACIONES,
    ) -> Recepcion:
        _exigir_desplazamiento(desplazamiento, espera_s, limite)
        if len(self.pedidos) >= len(self._recepciones):
            raise AssertionError("EmisorFalso: el guion de recepciones no tiene más pasos")
        paso = self._recepciones[len(self.pedidos)]
        self.pedidos.append((desplazamiento, espera_s))
        if desplazamiento is not None:
            for ident in [i for i in self._sin_confirmar if i < desplazamiento]:
                del self._sin_confirmar[ident]
        if isinstance(paso, CodigoFalla):
            return Recepcion(ok=False, codigo_error=paso.value)
        for actualizacion in paso:
            if desplazamiento is None or actualizacion.id >= desplazamiento:
                self._sin_confirmar.setdefault(actualizacion.id, actualizacion)
        entregadas = tuple(self._sin_confirmar[i] for i in sorted(self._sin_confirmar))[:limite]
        return Recepcion(ok=True, actualizaciones=entregadas)
