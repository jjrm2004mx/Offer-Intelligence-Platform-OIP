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
- Las acciones de los botones (T63) las hace ``AtencionBotones``: con ella, ``_atender_boton``
  lee el ``callback_data`` firmado (``oip.avisos.botones``) y guarda una captura
  ``store_visit`` (origen telegram) o pide la re-consulta; sin ella, solo registra el botón con
  ``kind = BOTON`` y sin acción.

Este módulo no tiene red ni reloj propios (el reloj y la espera se inyectan) y no importa el
cliente de Telegram: recibe un ``Receptor`` y, para los botones, un ``Contestador``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID, uuid4

from oip.avisos.botones import AccionBoton, Boton, DatoBoton, FirmaBotones
from oip.avisos.mensajes import (
    FilaTeclado,
    mensaje_boton_invalido,
    mensaje_pedir_visita,
    mensaje_reconsulta,
    mensaje_visita_registrada,
    teclado_visita,
)
from oip.catalogos import ModoCompra, TipoRegistro
from oip.configuracion import Configuracion

if TYPE_CHECKING:
    from oip.persistencia.repositorios import CapturaNueva, Carga

__all__ = [
    "ESPERA_S",
    "ORIGEN_TELEGRAM",
    "AtencionBotones",
    "Contestador",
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
        botones: AtencionBotones | None = None,
    ) -> None:
        if botones is not None and not isinstance(botones, AtencionBotones):
            raise TypeError("botones: se esperaba una AtencionBotones (T63)")
        self._botones = botones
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
        ``update_id`` ya estaba. Sin ``botones``, solo registra el botón, sin acción."""
        if self._botones is not None:
            return self._botones.atender(actualizacion, evento, instante)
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


# --- Acciones de los botones (T63; DEC-343; guía §10.2) -----------------------------------

#: ``load_run.file_name`` de las visitas registradas con un botón: el origen de la captura.
ORIGEN_TELEGRAM = "telegram"
_CON_TIENDA = frozenset({ModoCompra.TIENDA, ModoCompra.RECOLECCION})
_ACCION_BOT = {
    AccionBoton.RECONSULTAR: AccionBot.RECONSULTAR,
    AccionBoton.REGISTRAR_VISITA: AccionBot.REGISTRAR_VISITA,
    AccionBoton.FOUND: AccionBot.VISITA_FOUND,
    AccionBoton.NOT_FOUND: AccionBot.VISITA_NOT_FOUND,
    AccionBoton.DIFFERENT_PRICE: AccionBot.VISITA_DIFFERENT_PRICE,
    AccionBoton.CONFIRMED_BY_CALL: AccionBot.VISITA_CONFIRMED_BY_CALL,
}
#: ``store_visit.result`` de cada respuesta de "Registrar visita".
_RESULTADO = {
    AccionBoton.FOUND: "found",
    AccionBoton.NOT_FOUND: "not_found",
    AccionBoton.DIFFERENT_PRICE: "different_price",
    AccionBoton.CONFIRMED_BY_CALL: "confirmed_by_call",
}


@runtime_checkable
class Contestador(Protocol):
    """Lo que las acciones piden al cliente de Telegram (CMP-52): ``EmisorTelegram`` y
    ``EmisorFalso``."""

    def enviar(self, html: str, botones: object = None) -> object: ...

    def responder_boton(self, id_callback: str, texto: str | None = None) -> bool: ...


ReConsultar = Callable[[str, dt.datetime], Sequence[object]]


class AtencionBotones:
    """Acciones de los botones del aviso (CMP-57, T63).

    - ``firma`` lee el ``callback_data`` (HMAC, ``oip.avisos.botones``): un dato alterado, de
      otro token o de una evaluación que no es de tienda física ni recoger en tienda se ignora
      y queda en TAB-20 como ``DATO_INVALIDO`` (sin tienda ni evaluación).
    - "Registrar visita" manda las cuatro respuestas; cada respuesta guarda una captura
      ``store_visit`` con la tienda (``store_code`` de la evaluación), la evaluación, el
      resultado y ``visitedAt`` = el instante del reloj truncado al minuto, leída con el mismo
      validador que una captura por archivo (``leer_captura``) y con su carga ``load_run`` de
      origen ``telegram``. Dos toques en el mismo minuto dan la misma huella: el segundo es un
      duplicado, como en un archivo.
    - "Re-consultar tienda" llama a ``reconsultar(tienda, instante)`` (``Servicio.reconsultar``,
      C8) y responde en el chat; sin parte A, "No se pudo confirmar la disponibilidad".

    ``repositorio`` es el ``RepositorioAvisos`` (TAB-20 y la visita) con su ``base`` de la
    parte B (lee la evaluación y la versión de configuración activa). Cada acción se hace una
    sola vez por ``update_id``: el evento se registra antes de responder (o en la misma
    transacción que la visita)."""

    def __init__(
        self,
        firma: FirmaBotones,
        emisor: Contestador,
        repositorio: object,
        reconsultar: ReConsultar,
        *,
        desarrollo: bool = False,
        nuevo_id: Callable[[], UUID] = uuid4,
    ) -> None:
        if not isinstance(firma, FirmaBotones):
            raise TypeError("firma: se esperaba un FirmaBotones")
        if not isinstance(emisor, Contestador):
            raise TypeError("emisor: se esperaba un cliente con enviar y responder_boton")
        for nombre in ("registrar_evento_bot", "guardar_visita_del_bot", "base"):
            if not hasattr(repositorio, nombre):
                raise TypeError("repositorio: se esperaba el RepositorioAvisos (con su base)")
        if not callable(reconsultar):
            raise TypeError("reconsultar: se esperaba Servicio.reconsultar")
        if not isinstance(desarrollo, bool):
            raise TypeError("desarrollo: se esperaba un bool")
        self._firma = firma
        self._emisor = emisor
        self._repo = repositorio
        self._reconsultar = reconsultar
        self._desarrollo = desarrollo
        self._nuevo_id = nuevo_id

    def __repr__(self) -> str:
        return "AtencionBotones()"

    def atender(
        self, actualizacion: Actualizacion, evento: EventoBot, instante: dt.datetime
    ) -> bool:
        """Atiende un botón del chat permitido. ``False`` si ese ``update_id`` ya estaba."""
        _exigir_instante(instante, "instante")
        dato = self._firma.leer(actualizacion.dato)
        tienda = self._tienda(dato) if dato is not None else None
        if dato is None or tienda is None:
            return self._invalido(actualizacion, evento)
        evento = dataclasses.replace(
            evento, accion=_ACCION_BOT[dato.accion], tienda=tienda, evaluacion=dato.evaluacion
        )
        if dato.accion is AccionBoton.RECONSULTAR:
            return self._reconsulta(actualizacion, evento, tienda, instante)
        if dato.accion is AccionBoton.REGISTRAR_VISITA:
            if not self._repo.registrar_evento_bot(evento):  # type: ignore[attr-defined]
                return False
            self._contestar(actualizacion, None)
            self._mandar(
                mensaje_pedir_visita(tienda, desarrollo=self._desarrollo),
                teclado_visita(dato.evaluacion, self._firma),
            )
            _log.info("bot: registrar visita pedida")
            return True
        return self._visita(actualizacion, evento, dato, tienda, instante)

    # --- Internos ---------------------------------------------------------------------

    def _tienda(self, dato: DatoBoton) -> str | None:
        """La tienda de la evaluación, si es de tienda física o recoger en tienda."""
        from oip.evaluacion.contexto import RegistroEvaluacion

        registro = self._repo.base.leer_evaluacion(dato.evaluacion)  # type: ignore[attr-defined]
        if not isinstance(registro, RegistroEvaluacion):
            return None
        observacion = registro.entrada.oferta.observacion
        if observacion.purchase_mode not in _CON_TIENDA or not observacion.store_code:
            return None
        return observacion.store_code

    def _invalido(self, actualizacion: Actualizacion, evento: EventoBot) -> bool:
        evento = dataclasses.replace(evento, accion=AccionBot.DATO_INVALIDO)
        if not self._repo.registrar_evento_bot(evento):  # type: ignore[attr-defined]
            return False
        _log.warning("bot: botón con un dato no reconocido, ignorado")
        self._contestar(actualizacion, mensaje_boton_invalido())
        return True

    def _reconsulta(
        self, actualizacion: Actualizacion, evento: EventoBot, tienda: str, instante: dt.datetime
    ) -> bool:
        if not self._repo.registrar_evento_bot(evento):  # type: ignore[attr-defined]
            return False
        self._contestar(actualizacion, "Re-consultando…")
        try:
            guardadas = tuple(self._reconsultar(tienda, instante))
        except Exception as error:  # noqa: BLE001 - el evento ya está: se avisa y se sigue
            # La acción ya quedó en TAB-20 (a lo más una vez): no se reintenta sola; el chat
            # dice que no se pudo confirmar y Jesús puede volver a tocar el botón.
            _log.error("bot: la re-consulta falló (%s)", type(error).__name__)
            self._mandar(mensaje_reconsulta(tienda, 0, 1, desarrollo=self._desarrollo))
            return True
        confirmadas = sum(1 for g in guardadas if getattr(g, "ok", False))
        self._mandar(
            mensaje_reconsulta(
                tienda, confirmadas, len(guardadas) - confirmadas, desarrollo=self._desarrollo
            )
        )
        _log.info("bot: re-consulta pedida (%d publicaciones)", len(guardadas))
        return True

    def _visita(
        self,
        actualizacion: Actualizacion,
        evento: EventoBot,
        dato: DatoBoton,
        tienda: str,
        instante: dt.datetime,
    ) -> bool:
        from oip.entradas._comun import RegistroInvalido

        try:
            carga, visita = self._captura(dato, tienda, instante)
        except (RegistroInvalido, ValueError, TypeError) as error:
            # Sin versión de configuración activa o una captura que no pasa el validador: no
            # es pasajero, así que el update_id se consume como dato inválido (si no, el bot
            # reintentaría el mismo botón sin fin tras cada reinicio).
            _log.error("bot: no se pudo armar la visita (%s)", type(error).__name__)
            return self._invalido(actualizacion, evento)
        if not self._repo.guardar_visita_del_bot(evento, carga, visita):  # type: ignore[attr-defined]
            return False
        self._contestar(actualizacion, "Visita registrada")
        self._mandar(mensaje_visita_registrada(tienda, dato.accion, desarrollo=self._desarrollo))
        _log.info("bot: visita registrada")
        return True

    def _captura(
        self, dato: DatoBoton, tienda: str, instante: dt.datetime
    ) -> tuple[Carga, CapturaNueva]:
        """La captura ``store_visit`` y su carga, con el mismo validador y la misma huella que
        una captura por archivo (CMP-06, cargador §5)."""
        from oip.entradas.capturas import leer_captura, motivo_de_rechazo
        from oip.entradas.cargador import dia_de_carga, huella_captura
        from oip.persistencia.repositorios import CapturaNueva, Carga

        version = self._repo.base.version_configuracion_activa(instante)  # type: ignore[attr-defined]
        if version is None:
            raise ValueError("no hay una versión de configuración activa")
        configuracion = version.configuracion.contenido
        visitada = instante.replace(second=0, microsecond=0)
        captura = leer_captura(
            TipoRegistro.STORE_VISIT,
            {
                "storeCode": tienda,
                "evaluationId": str(dato.evaluacion),
                "result": _RESULTADO[dato.accion],
                "visitedAt": visitada.isoformat(),
            },
            zona=configuracion.general.timezone,
            dia_de_carga=dia_de_carga(instante, configuracion),
        )
        if motivo_de_rechazo(captura) is not None:  # pragma: no cover - la visita no tiene precio
            raise ValueError("visita rechazada")
        huella = huella_captura(TipoRegistro.STORE_VISIT, captura)
        carga = Carga(
            id=self._nuevo_id(),
            archivo=ORIGEN_TELEGRAM,
            sha256_archivo=huella,
            formato="jsonl",
            iniciada_en=instante,
            id_version_configuracion=version.id,
        )
        visita = CapturaNueva(
            id=self._nuevo_id(),
            captura=captura,
            huella=huella,
            id_carga=carga.id,
            capturada_en=instante,
        )
        return carga, visita

    def _contestar(self, actualizacion: Actualizacion, texto: str | None) -> None:
        """``answerCallbackQuery``; nunca detiene la acción (ya quedó registrada)."""
        if not actualizacion.id_callback:
            return
        try:
            self._emisor.responder_boton(actualizacion.id_callback, texto)
        except Exception as error:  # noqa: BLE001 - p. ej. un id_callback fuera de formato
            _log.warning("bot: no se pudo contestar el botón (%s)", type(error).__name__)

    def _mandar(self, html: str, teclado: Sequence[FilaTeclado] | None = None) -> None:
        botones = (
            None
            if not teclado
            else tuple(tuple(Boton(texto, dato) for texto, dato in fila) for fila in teclado)
        )
        try:
            envio = self._emisor.enviar(html, botones)
        except Exception as error:  # noqa: BLE001 - la acción ya quedó registrada
            _log.warning("bot: no se pudo mandar la respuesta (%s)", type(error).__name__)
            return
        if not getattr(envio, "entregado", False):
            _log.warning(
                "bot: la respuesta no se entregó (%s)", getattr(envio, "codigo_error", None)
            )
