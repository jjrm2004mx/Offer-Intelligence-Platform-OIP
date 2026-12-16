"""``RepositorioAvisosMemoria`` (CMP-53; CTR-18): pruebas y desarrollo.

Guarda las filas de TAB-13 a TAB-19 ya normalizadas (como las devolvería PostgreSQL) y rechaza
lo mismo que PostgreSQL con el mismo nombre de restricción: los ``CHECK`` se evalúan leyendo su
texto SQL de ``tablas`` (``repositorios._checks``), y la clave primaria, los únicos, el índice
único parcial de TAB-19 y las llaves foráneas se comprueban aquí. Cada método que escribe es una
transacción: se aplica sobre una copia y solo se confirma si todo cabe.

Las dos lecturas de la parte B (``vigentes_para_avisos`` y ``visitas``) salen de un
``RepositorioMemoria`` (``base``), como en PostgreSQL salen de las tablas de B.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import Index, Table, UniqueConstraint

from oip.avisos.bot import EventoBot
from oip.avisos.ventana import Ventana
from oip.configuracion import Configuracion
from oip.entradas.capturas import VisitaTienda
from oip.evaluacion.contexto import RegistroEvaluacion
from oip.persistencia import tablas as tablas_b
from oip.persistencia.avisos import _filas, tablas
from oip.persistencia.avisos.protocolo import (
    Aviso,
    AvisoDeTienda,
    CandadoOcupado,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    ViajeGuardado,
)
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    ErrorDeIntegridad,
    ReporteCarga,
    RepositorioMemoria,
)
from oip.persistencia.repositorios._checks import _compilar
from oip.persistencia.repositorios._columnas import Fila, exigir_tipo, instante_utc
from oip.persistencia.vigente import vigentes_en_memoria
from oip.registros.historial import Visita

__all__ = ["RepositorioAvisosMemoria"]

Clave = tuple[Any, ...]


def _pk(tabla: Table, fila: Mapping[str, Any]) -> Clave:
    return tuple(fila[c.name] for c in tabla.primary_key.columns)


def _unicos(tabla: Table) -> list[tuple[str, Callable[[Mapping[str, Any]], Clave | None]]]:
    """Únicos e índices únicos de ``tabla`` (sin la clave primaria), con su nombre. Una clave
    con un nulo no choca (como en PostgreSQL)."""
    unicos: list[tuple[str, Callable[[Mapping[str, Any]], Clave | None]]] = []
    for restriccion in tabla.constraints:
        if isinstance(restriccion, UniqueConstraint):
            columnas = tuple(c.name for c in restriccion.columns)

            def clave(f: Mapping[str, Any], columnas: tuple[str, ...] = columnas) -> Clave | None:
                valores = tuple(f[c] for c in columnas)
                return None if None in valores else valores

            unicos.append((str(restriccion.name), clave))
    for indice in tabla.indexes:
        if not isinstance(indice, Index) or not indice.unique:
            continue
        if indice.name != "ux_store_notice_abierto":  # pragma: no cover
            raise NotImplementedError(f"índice único sin equivalente en memoria: {indice.name}")

        def abierto(f: Mapping[str, Any]) -> Clave | None:
            return (f["store_code"], f["kind"]) if f["cleared_at"] is None else None

        unicos.append((str(indice.name), abierto))
    return unicos


class _Tabla:
    def __init__(self, tabla: Table) -> None:
        self.tabla = tabla
        self.pk_nombre = str(tabla.primary_key.name)
        self.checks = _compilar(tabla)
        self.unicos = _unicos(tabla)
        self.foraneas = [
            (str(fk.name), [c.name for c in fk.columns], fk.referred_table.name)
            for fk in tabla.foreign_key_constraints
        ]


_TABLAS = {nombre: _Tabla(t) for nombre, t in tablas.metadata.tables.items()}


class _Transaccion:
    """Escrituras sobre una copia de las filas; ``confirmar`` las deja en el repositorio."""

    def __init__(self, filas: dict[str, dict[Clave, Fila]]) -> None:
        self._origen = filas
        self.filas = {nombre: dict(t) for nombre, t in filas.items()}

    def escribir(self, tabla: Table, fila: Fila, *, reemplazar: bool) -> None:
        t = _TABLAS[tabla.name]
        # Como PostgreSQL: primero los CHECK, luego los únicos y al final las llaves foráneas.
        for nombre, expr in t.checks:
            if expr(fila) is False:
                raise ErrorDeIntegridad(nombre)
        propias = self.filas[tabla.name]
        pk = _pk(tabla, fila)
        if pk in propias and not reemplazar:
            raise ErrorDeIntegridad(t.pk_nombre)
        for nombre, clave in t.unicos:
            valor = clave(fila)
            if valor is None:
                continue
            if any(clave(otra) == valor for k, otra in propias.items() if k != pk):
                raise ErrorDeIntegridad(nombre)
        for nombre, locales, referida in t.foraneas:
            valores = tuple(fila[c] for c in locales)
            if None in valores:
                continue
            if valores not in self.filas[referida]:
                raise ErrorDeIntegridad(nombre)
        propias[pk] = fila

    def confirmar(self) -> None:
        self._origen.update(self.filas)


class _CandadoMemoria:
    """En memoria el candado no se puede perder."""

    def comprobar(self) -> None:
        return None


class RepositorioAvisosMemoria:
    """Implementación en memoria de ``RepositorioAvisos``. ``base`` es el repositorio de la
    parte B del que se leen las oportunidades vigentes y las visitas (uno vacío si no se da)."""

    def __init__(self, base: RepositorioMemoria | None = None) -> None:
        if base is not None and not isinstance(base, RepositorioMemoria):
            raise TypeError("base: se esperaba un RepositorioMemoria")
        self._base = RepositorioMemoria() if base is None else base
        self._filas: dict[str, dict[Clave, Fila]] = {n: {} for n in tablas.metadata.tables}
        self._candado = threading.Lock()

    def __repr__(self) -> str:
        return "RepositorioAvisosMemoria()"

    @contextmanager
    def candado(self) -> Iterator[_CandadoMemoria]:
        """Una vuelta a la vez sobre este repositorio (como el de PostgreSQL sobre su base)."""
        if not self._candado.acquire(blocking=False):
            raise CandadoOcupado
        try:
            yield _CandadoMemoria()
        finally:
            self._candado.release()

    @property
    def base(self) -> RepositorioMemoria:
        return self._base

    def filas(self, tabla: Table) -> tuple[Mapping[str, Any], ...]:
        """Las filas guardadas de ``tabla`` (para las pruebas; no es parte del Protocol)."""
        return tuple(self._filas[tabla.name].values())

    def _escribir(self, *escrituras: tuple[Table, Fila, bool]) -> None:
        transaccion = _Transaccion(self._filas)
        for tabla, fila, reemplazar in escrituras:
            transaccion.escribir(tabla, fila, reemplazar=reemplazar)
        transaccion.confirmar()

    def _de(self, tabla: Table) -> Iterable[Fila]:
        return self._filas[tabla.name].values()

    # --- Parte B ----------------------------------------------------------------------

    def vigentes_para_avisos(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        return self._base.oportunidades_abiertas(instante=instante_utc(ahora, "ahora"))

    def vigentes_ya_no_recomendadas(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        evaluaciones = self._base.filas(tablas_b.evaluation)
        ids = vigentes_en_memoria(
            evaluaciones,
            self._base.filas(tablas_b.price_observation),
            instante_utc(ahora, "ahora"),
        )
        ya_no = {f["id"] for f in evaluaciones if f["no_longer_recommended"]}
        return tuple(self._base.leer_evaluacion(i) for i in ids if i in ya_no)  # type: ignore[misc]

    def visitas(self, tienda: str, *, instante: dt.datetime) -> tuple[Visita, ...]:
        exigir_tipo(tienda, str, "tienda")
        limite = instante_utc(instante)
        filas = [
            f
            for f in self._base.filas(tablas_b.store_visit)
            if f["store_code"] == tienda
            and f["captured_at"] <= limite
            and f["visited_at"] <= limite
        ]
        filas.sort(key=lambda f: (f["visited_at"], f["id"]))
        return tuple(_filas.visita_de_fila(f) for f in filas)

    # --- TAB-14 -----------------------------------------------------------------------

    def guardar_decision(self, decision: DecisionGuardada) -> None:
        self._escribir((tablas.alert_decision, _filas.fila_decision(decision), True))

    def decision(self, evaluacion: UUID) -> DecisionGuardada | None:
        exigir_tipo(evaluacion, UUID, "evaluacion")
        fila = self._filas["alert_decision"].get((evaluacion,))
        return None if fila is None else _filas.decision_de_fila(fila)

    def decisiones_pendientes(self) -> tuple[DecisionGuardada, ...]:
        filas = [f for f in self._de(tablas.alert_decision) if f["decision"] in _filas.NO_FINALES]
        filas.sort(key=lambda f: (f["decided_at"], f["evaluation_id"]))
        return tuple(_filas.decision_de_fila(f) for f in filas)

    def ultimo_entregado(
        self, producto: UUID, cadena: str, *, instante: dt.datetime
    ) -> tuple[Aviso, tuple[DecisionGuardada, ...]] | None:
        exigir_tipo(producto, UUID, "producto")
        exigir_tipo(cadena, str, "cadena")
        limite = instante_utc(instante)
        avisos = self._filas["alert"]
        de_la_clave = [
            f
            for f in self._de(tablas.alert_decision)
            if f["product_id"] == producto and f["chain"] == cadena and f["alert_id"] is not None
        ]
        entregados = {
            f["alert_id"]: avisos[(f["alert_id"],)]
            for f in de_la_clave
            if avisos[(f["alert_id"],)]["kind"] != ClaseAviso.TIENDA.value
            and avisos[(f["alert_id"],)]["delivered_at"] is not None
            and avisos[(f["alert_id"],)]["delivered_at"] <= limite
        }
        if not entregados:
            return None
        ultimo = max(entregados.values(), key=lambda a: (a["delivered_at"], a["id"]))
        suyas = sorted(
            (f for f in de_la_clave if f["alert_id"] == ultimo["id"]),
            key=lambda f: (f["decided_at"], f["evaluation_id"]),
        )
        return _filas.aviso_de_fila(ultimo), tuple(_filas.decision_de_fila(f) for f in suyas)

    def decisiones_del_aviso(self, aviso: UUID) -> tuple[DecisionGuardada, ...]:
        exigir_tipo(aviso, UUID, "aviso")
        suyas = sorted(
            (f for f in self._de(tablas.alert_decision) if f["alert_id"] == aviso),
            key=lambda f: (f["decided_at"], f["evaluation_id"]),
        )
        return tuple(_filas.decision_de_fila(f) for f in suyas)

    # --- TAB-13 y TAB-17 --------------------------------------------------------------

    def guardar_aviso(
        self,
        aviso: Aviso,
        decisiones: Iterable[DecisionGuardada] = (),
        aviso_de_tienda: AvisoDeTienda | None = None,
    ) -> None:
        fila = _filas.fila_aviso(aviso)
        otras = [_filas.fila_decision(d) for d in decisiones]
        tienda = [] if aviso_de_tienda is None else [_filas.fila_aviso_de_tienda(aviso_de_tienda)]
        self._escribir(
            (tablas.alert, fila, True),
            *((tablas.alert_decision, f, True) for f in otras),
            *((tablas.store_notice, f, True) for f in tienda),
        )

    def leer_aviso(self, id_: UUID) -> Aviso | None:
        exigir_tipo(id_, UUID, "id")
        fila = self._filas["alert"].get((id_,))
        return None if fila is None else _filas.aviso_de_fila(fila)

    def guardar_intento(self, intento: Intento, aviso: Aviso | None = None) -> None:
        escrituras = []
        if aviso is not None:
            escrituras.append((tablas.alert, _filas.fila_aviso(aviso), True))
        escrituras.append((tablas.alert_attempt, _filas.fila_intento(intento), False))
        self._escribir(*escrituras)

    def intentos(self, aviso: UUID) -> tuple[Intento, ...]:
        exigir_tipo(aviso, UUID, "aviso")
        filas = sorted(
            (f for f in self._de(tablas.alert_attempt) if f["alert_id"] == aviso),
            key=lambda f: f["attempted_at"],
        )
        return tuple(_filas.intento_de_fila(f) for f in filas)

    def ventana(self, ahora: dt.datetime, configuracion: Configuracion) -> Ventana:
        limite = instante_utc(ahora, "ahora")
        return _filas.armar_ventana(
            limite,
            configuracion,
            self._de(tablas.alert),
            self._de(tablas.alert_decision),
            self._de(tablas.alert_attempt),
        )

    def avisos_pendientes(
        self, *, instante: dt.datetime, clases: Iterable[ClaseAviso] | None = None
    ) -> tuple[Aviso, ...]:
        limite = instante_utc(instante)
        codigos = _filas.codigos_de_clase(clases)
        filas = sorted(
            (
                f
                for f in self._de(tablas.alert)
                if f["decided_at"] <= limite
                and f["delivered_at"] is None
                and f["undelivered_at"] is None
                and (codigos is None or f["kind"] in codigos)
            ),
            key=lambda f: (f["decided_at"], f["id"]),
        )
        return tuple(_filas.aviso_de_fila(f) for f in filas)

    def resumen_enviado(self, ranura: dt.datetime) -> bool:
        ranura = instante_utc(ranura, "ranura")
        return any(f["digest_slot"] == ranura for f in self._de(tablas.alert))

    # --- TAB-15 y TAB-16 --------------------------------------------------------------

    def estados_de_viaje(self) -> tuple[EstadoDeViajeGuardado, ...]:
        filas = sorted(self._de(tablas.trip_state), key=lambda f: f["evaluation_id"])
        return tuple(_filas.estado_de_fila(f) for f in filas)

    def guardar_estado_de_viaje(self, estado: EstadoDeViajeGuardado) -> None:
        self._escribir((tablas.trip_state, _filas.fila_estado(estado), True))

    def guardar_viaje(self, viaje: ViajeGuardado) -> None:
        self._escribir((tablas.trip, _filas.fila_viaje(viaje), False))

    def leer_viaje(self, id_: UUID) -> ViajeGuardado | None:
        exigir_tipo(id_, UUID, "id")
        fila = self._filas["trip"].get((id_,))
        return None if fila is None else _filas.viaje_de_fila(fila)

    # --- TAB-18 -----------------------------------------------------------------------

    def guardar_reconsulta(self, reconsulta: ReConsultaGuardada) -> None:
        self._escribir((tablas.availability_check, _filas.fila_reconsulta(reconsulta), False))

    def ultima_reconsulta(
        self, publicacion: UUID, *, exitosa: bool = False
    ) -> ReConsultaGuardada | None:
        exigir_tipo(publicacion, UUID, "publicacion")
        exigir_tipo(exitosa, bool, "exitosa")
        filas = [
            f
            for f in self._de(tablas.availability_check)
            if f["listing_id"] == publicacion and (f["ok"] or not exitosa)
        ]
        if not filas:
            return None
        return _filas.reconsulta_de_fila(max(filas, key=lambda f: (f["checked_at"], f["id"])))

    # --- TAB-19 -----------------------------------------------------------------------

    def avisos_de_tienda(self, *, abiertos: bool = False) -> tuple[AvisoDeTienda, ...]:
        exigir_tipo(abiertos, bool, "abiertos")
        filas = sorted(
            (f for f in self._de(tablas.store_notice) if not abiertos or f["cleared_at"] is None),
            key=lambda f: (f["store_code"], f["kind"], f["raised_at"]),
        )
        return tuple(_filas.aviso_de_tienda_de_fila(f) for f in filas)

    def guardar_aviso_de_tienda(self, aviso: AvisoDeTienda) -> None:
        self._escribir((tablas.store_notice, _filas.fila_aviso_de_tienda(aviso), True))

    # --- TAB-20 -----------------------------------------------------------------------

    def registrar_evento_bot(self, evento: EventoBot) -> bool:
        fila = _filas.fila_evento_bot(evento)
        if (fila["update_id"],) in self._filas[tablas.bot_event.name]:
            return False
        self._escribir((tablas.bot_event, fila, False))
        return True

    def ultima_actualizacion_bot(self) -> int | None:
        return max((f["update_id"] for f in self._de(tablas.bot_event)), default=None)

    def eventos_bot(self) -> tuple[EventoBot, ...]:
        filas = sorted(self._de(tablas.bot_event), key=lambda f: f["update_id"])
        return tuple(_filas.evento_bot_de_fila(f) for f in filas)

    def guardar_visita_del_bot(self, evento: EventoBot, carga: Carga, visita: CapturaNueva) -> bool:
        fila = _filas.fila_evento_bot(evento)
        exigir_tipo(carga, Carga, "carga")
        exigir_tipo(visita, CapturaNueva, "visita")
        if visita.id_carga != carga.id or visita.producto is not None or visita.identificadores:
            raise ValueError("visita: de la carga que se guarda, sin producto nuevo")
        if not isinstance(visita.captura, VisitaTienda):
            raise ValueError("visita: se esperaba una captura store_visit")
        if (fila["update_id"],) in self._filas[tablas.bot_event.name]:
            return False
        self._base.iniciar_carga(carga)
        nueva = self._base.guardar_captura(visita)
        self._base.terminar_carga(
            carga.id,
            ReporteCarga(
                terminada_en=carga.iniciada_en,
                cargados=int(nueva),
                rechazados=0,
                duplicados=int(not nueva),
                rechazados_por_motivo={},
            ),
        )
        self._escribir((tablas.bot_event, fila, False))
        return True
