"""Bot de Telegram: recepción por sondeo largo y filtro de chat (CMP-57; DEC-343; T62).

El bot **no abre puertos**: pide las actualizaciones a Telegram con ``getUpdates`` y sondeo
largo (``recibir`` de CMP-52, ``timeout`` 50 s) y nunca usa webhook (DEC-178; design.md §16
"Bot"). Solo atiende el ``chat_id`` permitido (``alerts.telegram.chat_id``): lo de cualquier
otro chat se ignora y queda en la bitácora TAB-20 (``bot_event``) con ``allowed = False``, sin
texto, sin ``callback_data`` y sin el ``chat_id`` ajeno.

- ``Bot.procesar(actualizaciones, instante)`` es **puro sobre el repositorio**: registra cada
  actualización en TAB-20 y devuelve el ``offset`` siguiente (el mayor ``update_id`` + 1). El
  ``offset`` avanza aunque la actualización se ignore: así Telegram no la vuelve a entregar.
- ``Bot.correr(reloj)`` llama a ``recibir`` en bucle. Una falla de red o de Telegram no avanza
  el ``offset``: espera (5 s, 10 s, 20 s… hasta 60 s) y vuelve a pedir lo mismo, así no se pierde
  ninguna actualización (Telegram las guarda hasta que se confirman con el ``offset``).
- Al arrancar pide sin ``offset``: Telegram entrega lo que no se ha confirmado. Lo que ya estaba
  en la bitácora (un reinicio a media vuelta) no se registra ni se atiende dos veces
  (``update_id`` es único en TAB-20). No se arranca desde el mayor ``update_id`` guardado porque
  Telegram puede reiniciar la numeración tras una semana sin actualizaciones (revisión de T62).
- **Quién:** cuenta como del chat permitido solo si el chat es ``alerts.telegram.chat_id`` y,
  cuando ese chat es privado (``chat_id`` > 0), además el remitente (``from.id``) es el mismo:
  en un chat privado siempre coinciden. Con un grupo (``chat_id`` < 0) basta el chat.
- Lo de otros chats se registra fila por fila, pero el log lleva un solo resumen por vuelta
  (una ráfaga no llena el journal).
- Las acciones de los botones son de T63: ``_atender_boton`` es su punto de extensión; aquí
  solo registra el botón con ``kind = BOTON`` y sin acción.

Este módulo no tiene red ni reloj propios (el reloj y la espera se inyectan) y no importa el
cliente de Telegram: recibe un ``Receptor``.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from oip.configuracion import Configuracion

__all__ = [
    "ESPERA_S",
    "AccionBot",
    "Actualizacion",
    "Bot",
    "BitacoraBot",
    "EventoBot",
    "Receptor",
    "Recepcion",
    "TipoActualizacion",
]

#: Segundos del sondeo largo (design.md §9: ``timeout`` 50).
ESPERA_S = 50
#: Esperas tras una falla de ``recibir``: 5 s, el doble cada vez, hasta 60 s.
_ESPERA_FALLA_S = 5.0
_ESPERA_FALLA_MAX_S = 60.0

_log = logging.getLogger(__name__)


class TipoActualizacion(StrEnum):
    """``kind`` de TAB-20: qué llegó (``allowed_updates`` pide solo mensajes y botones)."""

    MENSAJE = "MENSAJE"
    BOTON = "BOTON"
    OTRO = "OTRO"


class AccionBot(StrEnum):
    """``action`` de TAB-20: lo que el bot hizo con un botón del chat permitido (T63). Nula en
    un mensaje, en lo ignorado y mientras T63 no atiende los botones."""

    RECONSULTAR = "RECONSULTAR"
    REGISTRAR_VISITA = "REGISTRAR_VISITA"
    VISITA_FOUND = "VISITA_FOUND"
    VISITA_NOT_FOUND = "VISITA_NOT_FOUND"
    VISITA_DIFFERENT_PRICE = "VISITA_DIFFERENT_PRICE"
    VISITA_CONFIRMED_BY_CALL = "VISITA_CONFIRMED_BY_CALL"
    DATO_INVALIDO = "DATO_INVALIDO"


def _entero(valor: object) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


@dataclass(frozen=True)
class Actualizacion:
    """Una actualización de ``getUpdates`` ya leída por ``recibir`` (solo lo que el bot usa).

    ``chat_id`` es el del mensaje (o, en un botón, el del mensaje que lo lleva) y ``desde`` el
    del remitente (``from.id``, quien escribió o tocó el botón); ``texto`` solo
    en un mensaje; ``id_callback``, ``dato`` (``callback_data``) e ``id_mensaje`` solo en un
    botón. Nada de esto se registra si el chat no es el permitido."""

    id: int
    tipo: TipoActualizacion
    chat_id: int | None = None
    desde: int | None = None
    texto: str | None = None
    id_callback: str | None = None
    dato: str | None = None
    id_mensaje: int | None = None

    def __post_init__(self) -> None:
        if not _entero(self.id) or self.id < 0:
            raise ValueError("Actualizacion.id: se esperaba el update_id (entero ≥ 0)")
        if not isinstance(self.tipo, TipoActualizacion):
            raise ValueError("Actualizacion.tipo: se esperaba un TipoActualizacion")
        for nombre in ("chat_id", "desde"):
            valor = getattr(self, nombre)
            if valor is not None and not _entero(valor):
                raise ValueError(f"Actualizacion.{nombre}: se esperaba un entero")
        if self.id_mensaje is not None and not _entero(self.id_mensaje):
            raise ValueError("Actualizacion.id_mensaje: se esperaba un entero")
        for nombre in ("texto", "id_callback", "dato"):
            valor = getattr(self, nombre)
            if valor is not None and not isinstance(valor, str):
                raise ValueError(f"Actualizacion.{nombre}: se esperaba un texto")
        if self.tipo is not TipoActualizacion.BOTON and (
            self.id_callback is not None or self.dato is not None
        ):
            raise ValueError("Actualizacion: id_callback y dato solo en un botón")
        if self.tipo is not TipoActualizacion.MENSAJE and self.texto is not None:
            raise ValueError("Actualizacion: texto solo en un mensaje")

    def __repr__(self) -> str:
        # Sin el texto ni el callback_data (podrían ser de un chat ajeno).
        return f"Actualizacion(id={self.id}, tipo={self.tipo.value})"


@dataclass(frozen=True)
class Recepcion:
    """Resultado de un ``recibir``: las actualizaciones (``ok``) o el código corto de la falla
    (``TIEMPO``, ``HTTP_429``, ``HTTP_5XX``, ``RED``, ``RESPUESTA``), sin el texto."""

    ok: bool
    actualizaciones: tuple[Actualizacion, ...] = ()
    codigo_error: str | None = None

    def __post_init__(self) -> None:
        if self.ok != (self.codigo_error is None):
            raise ValueError("Recepcion.codigo_error: solo y siempre en una falla")
        if not self.ok and self.actualizaciones:
            raise ValueError("Recepcion: una falla no trae actualizaciones")
        if not all(isinstance(a, Actualizacion) for a in self.actualizaciones):
            raise ValueError("Recepcion.actualizaciones: se esperaban Actualizacion")


@dataclass(frozen=True)
class EventoBot:
    """Una fila de TAB-20 (``bot_event``). ``tienda`` y ``evaluacion`` solo en una acción de
    botón (T63). Nunca lleva texto, ``callback_data`` ni ``chat_id``."""

    id_actualizacion: int
    recibido_en: dt.datetime
    permitido: bool
    tipo: TipoActualizacion
    accion: AccionBot | None = None
    tienda: str | None = None
    evaluacion: UUID | None = None

    def __post_init__(self) -> None:
        if not _entero(self.id_actualizacion) or self.id_actualizacion < 0:
            raise ValueError("EventoBot.id_actualizacion: se esperaba el update_id (entero ≥ 0)")
        if not isinstance(self.recibido_en, dt.datetime) or self.recibido_en.utcoffset() is None:
            raise ValueError("EventoBot.recibido_en: se esperaba un datetime con zona")
        if not isinstance(self.permitido, bool):
            raise ValueError("EventoBot.permitido: se esperaba un bool")
        if not isinstance(self.tipo, TipoActualizacion):
            raise ValueError("EventoBot.tipo: se esperaba un TipoActualizacion")
        if self.accion is not None and not isinstance(self.accion, AccionBot):
            raise ValueError("EventoBot.accion: se esperaba una AccionBot")
        if not self.permitido and (
            self.accion is not None or self.tienda is not None or self.evaluacion is not None
        ):
            raise ValueError("EventoBot: lo de otro chat no lleva acción, tienda ni evaluación")


@runtime_checkable
class Receptor(Protocol):
    """Lo que el bot pide al cliente de Telegram (CMP-52): ``EmisorTelegram`` y
    ``EmisorFalso``."""

    def recibir(
        self, desplazamiento: int | None, espera_s: int = ESPERA_S, limite: int = 10
    ) -> Recepcion: ...


@runtime_checkable
class BitacoraBot(Protocol):
    """Lo que el bot pide a la base (TAB-20): ``RepositorioAvisos`` lo cumple."""

    def registrar_evento_bot(self, evento: EventoBot) -> bool: ...

    def ultima_actualizacion_bot(self) -> int | None: ...


Reloj = Callable[[], dt.datetime]


def _exigir_instante(valor: object, nombre: str) -> dt.datetime:
    if not isinstance(valor, dt.datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre}: se esperaba un datetime con zona")
    return valor


class Bot:
    """Recepción del bot (CMP-57). ``emisor`` es el cliente de Telegram (``recibir``),
    ``repositorio`` la bitácora (TAB-20) y ``configuracion`` trae el ``chat_id`` permitido."""

    def __init__(
        self,
        emisor: Receptor,
        repositorio: BitacoraBot,
        configuracion: Configuracion,
        *,
        espera_s: int = ESPERA_S,
    ) -> None:
        if not callable(getattr(emisor, "recibir", None)):
            raise TypeError("emisor: se esperaba un cliente con recibir (CMP-52)")
        if not isinstance(repositorio, BitacoraBot):
            raise TypeError("repositorio: se esperaba la bitácora del bot (TAB-20)")
        if not isinstance(configuracion, Configuracion):
            raise TypeError("configuracion: se esperaba una Configuracion")
        alertas = configuracion.alerts
        if alertas is None or alertas.telegram.chat_id == 0:
            raise ValueError("alerts.telegram.chat_id: falta el chat permitido")
        if not _entero(espera_s) or not 0 <= espera_s <= 50:
            raise ValueError("espera_s: se esperaban segundos entre 0 y 50")
        self._emisor = emisor
        self._repositorio = repositorio
        self._configuracion = configuracion
        self._chat_id = alertas.telegram.chat_id
        self._espera_s = espera_s

    def __repr__(self) -> str:
        return "Bot()"  # sin el chat_id

    @property
    def repositorio(self) -> BitacoraBot:
        return self._repositorio

    @property
    def configuracion(self) -> Configuracion:
        return self._configuracion

    def permitido(self, actualizacion: Actualizacion) -> bool:
        """``True`` solo si viene del ``chat_id`` permitido (un botón, por el chat del mensaje
        que lo lleva) y, si ese chat es privado, de esa misma persona (``from.id``)."""
        if actualizacion.chat_id is None or actualizacion.chat_id != self._chat_id:
            return False
        return self._chat_id < 0 or actualizacion.desde == self._chat_id

    def procesar(
        self,
        actualizaciones: Iterable[Actualizacion],
        instante: dt.datetime,
        desplazamiento: int | None = None,
    ) -> int | None:
        """Registra cada actualización en TAB-20 (en orden de ``update_id``) y devuelve el
        ``offset`` siguiente: el mayor ``update_id`` + 1, o ``desplazamiento`` si no llegó
        nada. Lo ignorado también avanza el ``offset``. Una actualización ya registrada (un
        reinicio a media vuelta) no se vuelve a registrar ni a atender. Si el repositorio
        falla, el error sube sin avanzar: ``correr`` sale y, al volver, Telegram entrega de
        nuevo lo no confirmado."""
        _exigir_instante(instante, "instante")
        recibidas = list(actualizaciones)
        if not all(isinstance(a, Actualizacion) for a in recibidas):
            raise TypeError("actualizaciones: se esperaban Actualizacion")
        lista = sorted(recibidas, key=lambda a: a.id)
        siguiente = desplazamiento
        ajenas = 0
        try:
            for actualizacion in lista:
                if desplazamiento is not None and actualizacion.id < desplazamiento:
                    continue  # ya confirmada: Telegram no debería volver a darla
                if self._atender(actualizacion, instante):
                    ajenas += 1
                siguiente = actualizacion.id + 1
        finally:
            if ajenas:
                _log.warning("bot: %d actualizaciones de otro chat ignoradas", ajenas)
        return siguiente

    def _atender(self, actualizacion: Actualizacion, instante: dt.datetime) -> bool:
        """Registra (y, si es un botón permitido, atiende) una actualización; ``True`` si era
        de otro chat y se registró ahora."""
        if not self.permitido(actualizacion):
            # Solo el update_id, la hora y el tipo: sin texto, dato ni chat_id ajeno.
            evento = EventoBot(
                id_actualizacion=actualizacion.id,
                recibido_en=instante,
                permitido=False,
                tipo=actualizacion.tipo,
            )
            return self._repositorio.registrar_evento_bot(evento)
        evento = EventoBot(
            id_actualizacion=actualizacion.id,
            recibido_en=instante,
            permitido=True,
            tipo=actualizacion.tipo,
        )
        if actualizacion.tipo is TipoActualizacion.BOTON:
            self._atender_boton(actualizacion, evento, instante)
            return False
        if self._repositorio.registrar_evento_bot(evento):
            _log.info("bot: %s del chat permitido registrado", evento.tipo.value)
        return False

    def _atender_boton(
        self, actualizacion: Actualizacion, evento: EventoBot, instante: dt.datetime
    ) -> bool:
        """Punto de extensión de T63 (acciones de los botones). Registra él el evento, para que
        T63 lo guarde en la misma transacción que la captura; devuelve ``False`` si ese
        ``update_id`` ya estaba. En T62 solo registra el botón, sin acción."""
        return self._repositorio.registrar_evento_bot(evento)

    def correr(
        self,
        reloj: Reloj,
        *,
        dormir: Callable[[float], None] = time.sleep,
        vueltas: int | None = None,
    ) -> None:
        """Sondeo largo en bucle (``vueltas`` lo acota en las pruebas). Una falla de
        ``recibir`` no avanza el ``offset``: espera y vuelve a pedir lo mismo."""
        if not callable(reloj):
            raise TypeError("reloj: se esperaba una función que devuelva un datetime")
        if vueltas is not None and (not _entero(vueltas) or vueltas < 0):
            raise ValueError("vueltas: se esperaba un entero ≥ 0")
        desplazamiento: int | None = None
        espera_falla = _ESPERA_FALLA_S
        hechas = 0
        while vueltas is None or hechas < vueltas:
            hechas += 1
            recepcion = self._emisor.recibir(desplazamiento, self._espera_s)
            if not isinstance(recepcion, Recepcion):
                raise TypeError("recibir: se esperaba una Recepcion")
            if not recepcion.ok:
                _log.warning(
                    "bot: getUpdates fallido (%s); se reintenta en %.0f s",
                    recepcion.codigo_error,
                    espera_falla,
                )
                dormir(espera_falla)
                espera_falla = min(espera_falla * 2, _ESPERA_FALLA_MAX_S)
                continue
            espera_falla = _ESPERA_FALLA_S
            desplazamiento = self.procesar(
                recepcion.actualizaciones, _exigir_instante(reloj(), "reloj"), desplazamiento
            )
