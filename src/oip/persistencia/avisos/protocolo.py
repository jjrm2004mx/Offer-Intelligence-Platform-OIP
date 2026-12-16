"""Interfaz ``RepositorioAvisos`` (CTR-18; CMP-53; design.md §10 y §13) y sus tipos.

Lo que el servicio ``oip-avisos`` (CMP-54, T59) y el bot (CMP-57) pueden pedir a la base:
decisiones (TAB-14), avisos e intentos (TAB-13 y TAB-17), estados de viaje y viajes (TAB-15 y
TAB-16), re-consultas (TAB-18), avisos de tienda (TAB-19) y la bitácora del bot (TAB-20,
MIG-0008; T62), más dos lecturas de la parte B (las
oportunidades vigentes y las visitas de una tienda). La implementan
``RepositorioAvisosMemoria`` y ``RepositorioAvisosPostgres`` con el mismo comportamiento: la
batería de ``tests/test_avisos_repositorio.py`` corre sobre las dos.

Reglas comunes (las mismas del repositorio de la parte B, ``repositorios.protocolo``):

- **Transacciones:** cada método que escribe es **una** transacción: o queda todo o nada.
- **Guardar = insertar o reemplazar** por la clave primaria: una decisión ``EN_ESPERA`` que se
  vuelve a decidir, un aviso que se entrega, un estado de viaje que cambia o un aviso de tienda
  que se limpia se guardan otra vez con la misma clave. Los intentos (TAB-17), los viajes
  (TAB-16) y las re-consultas (TAB-18) solo se insertan: repetir su clave es
  ``ErrorDeIntegridad``.
- **A un instante:** las lecturas que reciben ``ahora`` o ``instante`` no devuelven nada
  posterior a él. El instante siempre lo pasa quien llama: el repositorio no lee el reloj.
- **Errores:** una clave o restricción violada levanta ``ErrorDeIntegridad`` con el nombre de
  la restricción (el mismo en memoria y en PostgreSQL); un valor que no cabe en su columna sin
  cambiarlo (un ``float``, un monto con más de 2 decimales, un instante sin zona, un texto
  vacío), ``TypeError`` o ``ValueError`` antes de escribir. Ningún mensaje lleva la URL, la
  contraseña, el SQL ni los valores (RNF-8).
- El repositorio **no decide**: no aplica la tabla de design.md §6 ni la ventana; solo guarda y
  reconstruye lo guardado.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

from oip.persistencia.repositorios._tipos import ErrorRepositorio

if TYPE_CHECKING:
    from collections.abc import Iterable
    from contextlib import AbstractContextManager

    from oip.avisos.bot import EventoBot
    from oip.avisos.decision import TipoDecision
    from oip.avisos.ventana import Ventana
    from oip.catalogos import Confianza, EstadoDisponibilidad, Nivel, Zona
    from oip.configuracion import Configuracion
    from oip.evaluacion.contexto import RegistroEvaluacion
    from oip.persistencia.repositorios import CapturaNueva, Carga
    from oip.registros.historial import Visita
    from oip.viajes.rutas import MotivoNoIr, Recomendacion

__all__ = [
    "Aviso",
    "AvisoDeTienda",
    "Candado",
    "CandadoOcupado",
    "CandadoPerdido",
    "ClaseAviso",
    "DecisionGuardada",
    "EstadoDeViajeGuardado",
    "Intento",
    "ReConsultaGuardada",
    "RepositorioAvisos",
    "TipoAvisoDeTienda",
    "ViajeGuardado",
]


class CandadoOcupado(ErrorRepositorio):
    """Otra vuelta de ``oip-avisos`` (el servicio o un ``tick`` a mano) tiene el candado."""

    def __init__(self) -> None:
        super().__init__("otra vuelta de oip-avisos ya está corriendo")


class CandadoPerdido(ErrorRepositorio):
    """El candado se perdió mientras corría el servicio (por ejemplo, se cayó su conexión)."""

    def __init__(self) -> None:
        super().__init__("se perdió el candado de oip-avisos")


class Candado(Protocol):
    """El candado que tiene una vuelta de ``oip-avisos`` mientras corre (T61)."""

    def comprobar(self) -> None:
        """Levanta ``CandadoPerdido`` si el candado ya no es de esta vuelta."""
        ...


class ClaseAviso(StrEnum):
    """``alert.kind`` (TAB-13): un mensaje de Telegram."""

    INMEDIATO = "INMEDIATO"
    AGRUPADO = "AGRUPADO"
    RESUMEN = "RESUMEN"
    TIENDA = "TIENDA"
    OPERATIVO = "OPERATIVO"  # 🛑 de la parte A (TAB-24; MIG-0009; guía §10.1)


class TipoAvisoDeTienda(StrEnum):
    """``store_notice.kind`` (TAB-19; DEC-345 10)."""

    PRECIOS_DISTINTOS = "PRECIOS_DISTINTOS"
    SIN_DISTANCIA = "SIN_DISTANCIA"


@dataclass(frozen=True)
class Aviso:
    """Un mensaje (TAB-13). ``intentos`` cuenta los intentos hechos; ``proximo_intento`` es el
    reintento pendiente (para el índice de vencidos); ``cuerpo`` es el HTML enviado;
    ``ranura_resumen``, la fecha y hora del resumen (solo ``RESUMEN``, única)."""

    id: UUID
    clase: ClaseAviso
    decidido_en: dt.datetime
    intentos: int = 0
    primer_intento: dt.datetime | None = None
    proximo_intento: dt.datetime | None = None
    entregado_en: dt.datetime | None = None
    no_entregado_en: dt.datetime | None = None
    cuerpo: str | None = None
    ranura_resumen: dt.datetime | None = None


@dataclass(frozen=True)
class DecisionGuardada:
    """La decisión de una oportunidad (TAB-14, una por evaluación). ``aviso`` es el mensaje
    que la lleva (``None`` si no va en un mensaje o si está acumulada); ``acumulada`` dice que
    encontró la ventana llena (S-29) y sigue en verdadero después de liberarse."""

    evaluacion: UUID
    producto: UUID
    cadena: str
    decidida_en: dt.datetime
    decision: TipoDecision
    nivel: Nivel | None
    precio: Decimal
    aviso: UUID | None = None
    acumulada: bool = False


@dataclass(frozen=True)
class EstadoDeViajeGuardado:
    """La recomendación de viaje vigente de una oportunidad de tienda (TAB-15). ``motivo`` solo
    con ``NO_IR``, ``espera_hasta`` solo con ``EN_ESPERA`` y ``viaje`` solo con ``IR``;
    ``sin_confirmar`` es la marca "no se pudo confirmar" (RN-007 §11)."""

    evaluacion: UUID
    tienda: str
    recomendacion: Recomendacion
    actualizado_en: dt.datetime
    motivo: MotivoNoIr | None = None
    primera_espera_en: dt.datetime | None = None
    espera_hasta: dt.datetime | None = None
    viaje: UUID | None = None
    confianza: Confianza | None = None
    sin_confirmar: bool = False


@dataclass(frozen=True)
class ViajeGuardado:
    """Un viaje ``IR`` (TAB-16), con los montos ya redondeados por ``oip.viajes`` (§14)."""

    id: UUID
    calculado_en: dt.datetime
    tiendas: tuple[str, ...]
    zona: Zona
    km: Decimal
    horas: Decimal
    costo: Decimal
    ganancia_oportunidades: Decimal
    ganancia_viaje: Decimal
    llamar: bool
    id_version_configuracion: int


@dataclass(frozen=True)
class Intento:
    """Un intento de envío (TAB-17). ``codigo_error`` solo si falló (un código corto, nunca el
    token ni la URL)."""

    aviso: UUID
    intentado_en: dt.datetime
    ok: bool
    codigo_error: str | None = None


@dataclass(frozen=True)
class ReConsultaGuardada:
    """Una re-consulta antes de salir (TAB-18; CMP-55). Con éxito trae el estado (y la cantidad,
    si hay); con falla, solo el código."""

    id: UUID
    tienda: str
    publicacion: UUID
    consultada_en: dt.datetime
    ok: bool
    estado: EstadoDisponibilidad | None = None
    cantidad: int | None = None
    codigo_error: str | None = None


@dataclass(frozen=True)
class AvisoDeTienda:
    """Un aviso de tienda (TAB-19): precios distintos o sin distancia. Abierto mientras
    ``limpiado_en`` es ``None``; hay a lo más uno abierto por tienda y tipo. ``aviso`` es el
    mensaje que lo envió (solo precios distintos, DEC-345 10)."""

    tienda: str
    tipo: TipoAvisoDeTienda
    levantado_en: dt.datetime
    limpiado_en: dt.datetime | None = None
    aviso: UUID | None = None


@runtime_checkable
class RepositorioAvisos(Protocol):
    """Lo que el servicio de avisos pide a la base (CTR-18). Ver el docstring del módulo."""

    # --- Candado (T61) ------------------------------------------------------------------

    def candado(self) -> AbstractContextManager[Candado]:
        """Una sola vuelta a la vez sobre la misma base: ``oip avisos correr`` y ``oip avisos
        tick`` lo toman antes de su primera vuelta y lo sueltan al salir. Si ya lo tiene otro,
        levanta ``CandadoOcupado`` sin esperar. ``oip viaje reconsultar`` y el bot no lo toman:
        solo agregan filas que la siguiente vuelta lee."""
        ...

    # --- Parte B (solo lectura) -------------------------------------------------------

    def vigentes_para_avisos(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        """Las oportunidades vigentes a ``ahora``: la evaluación vigente de cada publicación con
        ``NIVEL_ASIGNADO`` (CMP-25), en orden de ``listing_id``."""
        ...

    def vigentes_ya_no_recomendadas(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        """Las evaluaciones vigentes a ``ahora`` (CMP-25, de cualquier resultado) que son una
        reevaluación ``no_longer_recommended``, en orden de ``listing_id`` (la fila 1 de
        design.md §6; T59)."""
        ...

    def visitas(self, tienda: str, *, instante: dt.datetime) -> tuple[Visita, ...]:
        """Las visitas de ``store_visit`` de la tienda con ``captured_at`` y ``visited_at`` ≤
        ``instante``, en orden de ``visited_at`` e ``id`` (como la lectura de T53)."""
        ...

    # --- TAB-14 decisiones --------------------------------------------------------------

    def guardar_decision(self, decision: DecisionGuardada) -> None:
        """Inserta o reemplaza la decisión de la evaluación."""
        ...

    def decision(self, evaluacion: UUID) -> DecisionGuardada | None: ...

    def decisiones_pendientes(self) -> tuple[DecisionGuardada, ...]:
        """Las decisiones que no son finales (``EN_ESPERA`` y ``NO_AVISA_DISPONIBILIDAD``,
        design.md §6), en orden de ``decided_at`` y evaluación."""
        ...

    def ultimo_entregado(
        self, producto: UUID, cadena: str, *, instante: dt.datetime
    ) -> tuple[Aviso, tuple[DecisionGuardada, ...]] | None:
        """El último aviso de oportunidades (no de tienda) **entregado** a ``instante`` que
        lleva la clave (producto + cadena, DEC-345 17), con las decisiones de esa clave que
        lleva, en orden de ``decided_at`` y evaluación. ``None`` si no hay."""
        ...

    # --- TAB-13 y TAB-17 avisos e intentos ------------------------------------------------

    def guardar_aviso(
        self,
        aviso: Aviso,
        decisiones: Iterable[DecisionGuardada] = (),
        aviso_de_tienda: AvisoDeTienda | None = None,
    ) -> None:
        """Inserta o reemplaza el aviso y, en la misma transacción, las decisiones que lleva y
        el aviso de tienda que lo envía (T59: así un reinicio no deja un mensaje de tienda sin
        su TAB-19 y no se manda dos veces)."""
        ...

    def leer_aviso(self, id_: UUID) -> Aviso | None: ...

    def decisiones_del_aviso(self, aviso: UUID) -> tuple[DecisionGuardada, ...]:
        """Las decisiones que lleva el aviso, en orden de ``decided_at`` y evaluación (T63: el
        teclado de los avisos de tienda se arma con sus evaluaciones al enviar)."""
        ...

    def guardar_intento(self, intento: Intento, aviso: Aviso | None = None) -> None:
        """Inserta el intento y, si se da, reemplaza el aviso en la misma transacción (así un
        reinicio a mitad de los reintentos no deja el intento sin su aviso al día)."""
        ...

    def intentos(self, aviso: UUID) -> tuple[Intento, ...]:
        """Los intentos del aviso, en orden de ``attempted_at``."""
        ...

    def ventana(self, ahora: dt.datetime, configuracion: Configuracion) -> Ventana:
        """La ``Ventana`` de CMP-50 a ``ahora``, reconstruida de TAB-13 y TAB-14 con el tamaño, la
        duración y los reintentos de ``alerts`` (PAR-15):

        - cada aviso ``INMEDIATO`` o ``AGRUPADO`` decidido a ``ahora`` es un
          ``AvisoEnVentana`` con clave = su ``id`` y oportunidades = las evaluaciones que lleva
          (orden de ``decided_at`` y evaluación); primer intento, entrega y no entrega solo si
          ya pasaron a ``ahora``; ``fallos`` = sus intentos fallidos a ``ahora``;
        - cada decisión acumulada decidida a ``ahora`` cuyo agrupado todavía no existía a
          ``ahora`` es una ``Acumulada``, en orden de decisión.
        """
        ...

    def avisos_pendientes(
        self, *, instante: dt.datetime, clases: Iterable[ClaseAviso] | None = None
    ) -> tuple[Aviso, ...]:
        """Los avisos decididos a ``instante`` que todavía no se entregaron ni quedaron no
        entregados (de las ``clases`` dadas; ``None``: todas), en orden de ``decided_at`` e
        ``id``. El servicio reintenta con ella el resumen y los avisos de tienda, que no están
        en la ventana (T59)."""
        ...

    def resumen_enviado(self, ranura: dt.datetime) -> bool:
        """``True`` si ya hay un resumen de esa ranura (fecha y hora del resumen)."""
        ...

    # --- TAB-15 y TAB-16 viajes ---------------------------------------------------------

    def estados_de_viaje(self) -> tuple[EstadoDeViajeGuardado, ...]:
        """Todos los estados de viaje, en orden de evaluación."""
        ...

    def guardar_estado_de_viaje(self, estado: EstadoDeViajeGuardado) -> None: ...

    def guardar_viaje(self, viaje: ViajeGuardado) -> None: ...

    def leer_viaje(self, id_: UUID) -> ViajeGuardado | None: ...

    # --- TAB-18 re-consultas ------------------------------------------------------------

    def guardar_reconsulta(self, reconsulta: ReConsultaGuardada) -> None: ...

    def ultima_reconsulta(
        self, publicacion: UUID, *, exitosa: bool = False
    ) -> ReConsultaGuardada | None:
        """La re-consulta más reciente de la publicación (``checked_at`` y después ``id``); con
        ``exitosa``, la más reciente con ``ok`` (la ``ultima_exitosa`` de T51)."""
        ...

    # --- TAB-19 avisos de tienda --------------------------------------------------------

    def avisos_de_tienda(self, *, abiertos: bool = False) -> tuple[AvisoDeTienda, ...]:
        """Los avisos de tienda (con ``abiertos``, solo los sin limpiar), en orden de tienda,
        tipo y ``raised_at``."""
        ...

    def guardar_aviso_de_tienda(self, aviso: AvisoDeTienda) -> None: ...

    # --- TAB-20 bitácora del bot (MIG-0008; T62) ------------------------------------------

    def registrar_evento_bot(self, evento: EventoBot) -> bool:
        """Inserta el evento. Devuelve ``False`` sin escribir nada si ese ``update_id`` ya
        estaba (Telegram lo volvió a entregar tras un reinicio): la bitácora solo crece."""
        ...

    def ultima_actualizacion_bot(self) -> int | None:
        """El mayor ``update_id`` registrado (o ``None``): el bot arranca en el siguiente."""
        ...

    def eventos_bot(self) -> tuple[EventoBot, ...]:
        """Todos los eventos, en orden de ``update_id``."""
        ...

    def guardar_visita_del_bot(self, evento: EventoBot, carga: Carga, visita: CapturaNueva) -> bool:
        """Una visita registrada con un botón (T63), en **una** transacción: el evento de
        TAB-20, la carga ``load_run`` de origen telegram (ya terminada, con 1 cargada o 1
        duplicada) y la captura ``store_visit``, como una captura por archivo. Si ese
        ``update_id`` ya estaba, devuelve ``False`` sin escribir nada; una visita con la misma
        huella que otra ya guardada cuenta como duplicada y no se repite."""
        ...
