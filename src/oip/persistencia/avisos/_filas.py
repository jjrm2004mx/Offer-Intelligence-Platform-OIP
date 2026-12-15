"""Filas de TAB-13 a TAB-19 ↔ tipos de ``protocolo`` y la ventana reconstruida (CMP-53).

Lo comparten ``RepositorioAvisosMemoria`` y ``RepositorioAvisosPostgres``: cada uno lee o
escribe sus filas y aquí se convierten, para que las dos implementaciones devuelvan lo mismo.
Antes de escribir, cada fila pasa por ``normalizar`` (la misma de la parte B): un valor que no
cabe levanta ``TypeError`` o ``ValueError`` con la tabla y la columna, sin el valor.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from oip.avisos.bot import AccionBot, EventoBot, TipoActualizacion
from oip.avisos.decision import TipoDecision
from oip.avisos.ventana import Acumulada, AvisoEnVentana, Ventana
from oip.catalogos import Confianza, EstadoDisponibilidad, Nivel, Zona
from oip.configuracion import Configuracion
from oip.entradas.capturas import ResultadoVisita
from oip.persistencia.avisos import tablas
from oip.persistencia.avisos.protocolo import (
    Aviso,
    AvisoDeTienda,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    TipoAvisoDeTienda,
    ViajeGuardado,
)
from oip.persistencia.repositorios._columnas import Fila, enum_o_none, normalizar
from oip.registros.historial import Visita
from oip.viajes.rutas import MotivoNoIr, Recomendacion

__all__ = [
    "EN_VENTANA",
    "NO_FINALES",
    "armar_ventana",
    "aviso_de_fila",
    "aviso_de_tienda_de_fila",
    "codigos_de_clase",
    "decision_de_fila",
    "estado_de_fila",
    "evento_bot_de_fila",
    "exigir",
    "fila_aviso",
    "fila_aviso_de_tienda",
    "fila_decision",
    "fila_estado",
    "fila_evento_bot",
    "fila_intento",
    "fila_reconsulta",
    "fila_viaje",
    "intento_de_fila",
    "reconsulta_de_fila",
    "viaje_de_fila",
    "visita_de_fila",
]

#: Las clases de aviso que cuentan en la ventana (design.md §7).
EN_VENTANA = (ClaseAviso.INMEDIATO.value, ClaseAviso.AGRUPADO.value)
#: Las decisiones que se vuelven a decidir en cada ``tick`` (design.md §6).
NO_FINALES = tuple(d.value for d in TipoDecision if not d.es_final)


def exigir(valor: Any, tipo: type, nombre: str) -> None:
    """``TypeError`` sin el valor si ``valor`` no es una instancia de ``tipo``."""
    if not isinstance(valor, tipo):
        raise TypeError(f"{nombre}: se esperaba {tipo.__name__}")


def codigos_de_clase(clases: Iterable[ClaseAviso] | None) -> frozenset[str] | None:
    """Los valores de ``alert.kind`` de ``clases`` (``None``: todas); ``TypeError`` si una no es
    ``ClaseAviso``."""
    if clases is None:
        return None
    if isinstance(clases, str):
        raise TypeError("clases: se esperaba un conjunto de ClaseAviso")
    codigos = []
    for clase in clases:
        if not isinstance(clase, ClaseAviso):
            raise TypeError("clases: se esperaba un conjunto de ClaseAviso")
        codigos.append(clase.value)
    return frozenset(codigos)


# --- TAB-13 alert ----------------------------------------------------------------------


def fila_aviso(a: Aviso) -> Fila:
    exigir(a, Aviso, "aviso")
    return normalizar(
        tablas.alert,
        {
            "id": a.id,
            "kind": a.clase,
            "decided_at": a.decidido_en,
            "first_attempt_at": a.primer_intento,
            "next_attempt_at": a.proximo_intento,
            "delivered_at": a.entregado_en,
            "undelivered_at": a.no_entregado_en,
            "attempts": a.intentos,
            "body": a.cuerpo,
            "digest_slot": a.ranura_resumen,
        },
    )


def aviso_de_fila(f: Mapping[str, Any]) -> Aviso:
    return Aviso(
        id=f["id"],
        clase=ClaseAviso(f["kind"]),
        decidido_en=f["decided_at"],
        intentos=f["attempts"],
        primer_intento=f["first_attempt_at"],
        proximo_intento=f["next_attempt_at"],
        entregado_en=f["delivered_at"],
        no_entregado_en=f["undelivered_at"],
        cuerpo=f["body"],
        ranura_resumen=f["digest_slot"],
    )


# --- TAB-14 alert_decision -------------------------------------------------------------


def fila_decision(d: DecisionGuardada) -> Fila:
    exigir(d, DecisionGuardada, "decision")
    return normalizar(
        tablas.alert_decision,
        {
            "evaluation_id": d.evaluacion,
            "product_id": d.producto,
            "chain": d.cadena,
            "decided_at": d.decidida_en,
            "decision": d.decision,
            "alert_level": d.nivel,
            "price": d.precio,
            "alert_id": d.aviso,
            "accumulated": d.acumulada,
        },
    )


def decision_de_fila(f: Mapping[str, Any]) -> DecisionGuardada:
    return DecisionGuardada(
        evaluacion=f["evaluation_id"],
        producto=f["product_id"],
        cadena=f["chain"],
        decidida_en=f["decided_at"],
        decision=TipoDecision(f["decision"]),
        nivel=enum_o_none(Nivel, f["alert_level"]),
        precio=f["price"],
        aviso=f["alert_id"],
        acumulada=f["accumulated"],
    )


# --- TAB-15 trip_state y TAB-16 trip ---------------------------------------------------


def fila_estado(e: EstadoDeViajeGuardado) -> Fila:
    exigir(e, EstadoDeViajeGuardado, "estado")
    return normalizar(
        tablas.trip_state,
        {
            "evaluation_id": e.evaluacion,
            "store_code": e.tienda,
            "recommendation": e.recomendacion,
            "reason": e.motivo,
            "first_waiting_at": e.primera_espera_en,
            "wait_until": e.espera_hasta,
            "trip_id": e.viaje,
            "confidence": e.confianza,
            "unconfirmed": e.sin_confirmar,
            "updated_at": e.actualizado_en,
        },
    )


def estado_de_fila(f: Mapping[str, Any]) -> EstadoDeViajeGuardado:
    return EstadoDeViajeGuardado(
        evaluacion=f["evaluation_id"],
        tienda=f["store_code"],
        recomendacion=Recomendacion(f["recommendation"]),
        actualizado_en=f["updated_at"],
        motivo=enum_o_none(MotivoNoIr, f["reason"]),
        primera_espera_en=f["first_waiting_at"],
        espera_hasta=f["wait_until"],
        viaje=f["trip_id"],
        confianza=enum_o_none(Confianza, f["confidence"]),
        sin_confirmar=f["unconfirmed"],
    )


def fila_viaje(v: ViajeGuardado) -> Fila:
    exigir(v, ViajeGuardado, "viaje")
    return normalizar(
        tablas.trip,
        {
            "id": v.id,
            "computed_at": v.calculado_en,
            "stores": v.tiendas,
            "zone": v.zona,
            "km": v.km,
            "hours": v.horas,
            "cost": v.costo,
            "opportunities_profit": v.ganancia_oportunidades,
            "trip_profit": v.ganancia_viaje,
            "call": v.llamar,
            "config_version_id": v.id_version_configuracion,
        },
    )


def viaje_de_fila(f: Mapping[str, Any]) -> ViajeGuardado:
    return ViajeGuardado(
        id=f["id"],
        calculado_en=f["computed_at"],
        tiendas=tuple(f["stores"]),
        zona=Zona(f["zone"]),
        km=f["km"],
        horas=f["hours"],
        costo=f["cost"],
        ganancia_oportunidades=f["opportunities_profit"],
        ganancia_viaje=f["trip_profit"],
        llamar=f["call"],
        id_version_configuracion=f["config_version_id"],
    )


# --- TAB-17 alert_attempt --------------------------------------------------------------


def fila_intento(i: Intento) -> Fila:
    exigir(i, Intento, "intento")
    return normalizar(
        tablas.alert_attempt,
        {
            "alert_id": i.aviso,
            "attempted_at": i.intentado_en,
            "ok": i.ok,
            "error_code": i.codigo_error,
        },
    )


def intento_de_fila(f: Mapping[str, Any]) -> Intento:
    return Intento(
        aviso=f["alert_id"],
        intentado_en=f["attempted_at"],
        ok=f["ok"],
        codigo_error=f["error_code"],
    )


# --- TAB-18 availability_check ---------------------------------------------------------


def fila_reconsulta(r: ReConsultaGuardada) -> Fila:
    exigir(r, ReConsultaGuardada, "reconsulta")
    return normalizar(
        tablas.availability_check,
        {
            "id": r.id,
            "store_code": r.tienda,
            "listing_id": r.publicacion,
            "checked_at": r.consultada_en,
            "ok": r.ok,
            "state": r.estado,
            "quantity": r.cantidad,
            "error_code": r.codigo_error,
        },
    )


def reconsulta_de_fila(f: Mapping[str, Any]) -> ReConsultaGuardada:
    return ReConsultaGuardada(
        id=f["id"],
        tienda=f["store_code"],
        publicacion=f["listing_id"],
        consultada_en=f["checked_at"],
        ok=f["ok"],
        estado=enum_o_none(EstadoDisponibilidad, f["state"]),
        cantidad=f["quantity"],
        codigo_error=f["error_code"],
    )


# --- TAB-19 store_notice ---------------------------------------------------------------


def fila_aviso_de_tienda(a: AvisoDeTienda) -> Fila:
    exigir(a, AvisoDeTienda, "aviso de tienda")
    return normalizar(
        tablas.store_notice,
        {
            "store_code": a.tienda,
            "kind": a.tipo,
            "raised_at": a.levantado_en,
            "cleared_at": a.limpiado_en,
            "alert_id": a.aviso,
        },
    )


def aviso_de_tienda_de_fila(f: Mapping[str, Any]) -> AvisoDeTienda:
    return AvisoDeTienda(
        tienda=f["store_code"],
        tipo=TipoAvisoDeTienda(f["kind"]),
        levantado_en=f["raised_at"],
        limpiado_en=f["cleared_at"],
        aviso=f["alert_id"],
    )


# --- store_visit (parte B) -------------------------------------------------------------


def visita_de_fila(f: Mapping[str, Any]) -> Visita:
    """Como ``oip.persistencia.lectura._registros`` (T53): ``id`` desempata por su entero."""
    return Visita(
        tienda=f["store_code"],
        producto=f["product_id"],
        evaluacion=f["evaluation_id"],
        resultado=ResultadoVisita(f["result"]),
        visitada_en=f["visited_at"],
        id=f["id"].int,
    )


# --- Ventana (CMP-50) ------------------------------------------------------------------


def _a(valor: dt.datetime | None, ahora: dt.datetime) -> dt.datetime | None:
    """El instante si ya pasó a ``ahora``; si no, todavía no ocurrió."""
    return valor if valor is not None and valor <= ahora else None


def armar_ventana(
    ahora: dt.datetime,
    configuracion: Configuracion,
    avisos: Iterable[Mapping[str, Any]],
    decisiones: Iterable[Mapping[str, Any]],
    intentos: Iterable[Mapping[str, Any]],
) -> Ventana:
    """La ``Ventana`` a ``ahora`` desde las filas (ver ``RepositorioAvisos.ventana``). Las filas
    pueden traer de más (otras clases, posteriores a ``ahora``): aquí se filtran."""
    vacia = Ventana.desde_configuracion(configuracion)
    propios = sorted(
        (f for f in avisos if f["kind"] in EN_VENTANA and f["decided_at"] <= ahora),
        key=lambda f: (f["decided_at"], f["id"]),
    )
    decididas = sorted(
        (f for f in decisiones if f["decided_at"] <= ahora),
        key=lambda f: (f["decided_at"], f["evaluation_id"]),
    )
    por_aviso: dict[UUID, list[UUID]] = {}
    for f in decididas:
        if f["alert_id"] is not None:
            por_aviso.setdefault(f["alert_id"], []).append(f["evaluation_id"])
    fallos: dict[UUID, int] = {}
    for f in intentos:
        if not f["ok"] and f["attempted_at"] <= ahora:
            fallos[f["alert_id"]] = fallos.get(f["alert_id"], 0) + 1
    en_ventana = tuple(
        AvisoEnVentana(
            clave=f["id"],
            oportunidades=tuple(por_aviso.get(f["id"], ())),
            agrupado=f["kind"] == ClaseAviso.AGRUPADO.value,
            decidido_en=f["decided_at"],
            primer_intento=_a(f["first_attempt_at"], ahora),
            fallos=fallos.get(f["id"], 0),
            entregado_en=_a(f["delivered_at"], ahora),
            no_entregado_en=_a(f["undelivered_at"], ahora),
        )
        for f in propios
    )
    ya_existen = {f["id"] for f in propios}
    acumuladas = tuple(
        Acumulada(f["evaluation_id"], f["decided_at"])
        for f in decididas
        if f["accumulated"] and f["alert_id"] not in ya_existen
    )
    return Ventana(
        max_por_ventana=vacia.max_por_ventana,
        minutos_ventana=vacia.minutos_ventana,
        reintentos=vacia.reintentos,
        avisos=en_ventana,
        acumuladas=acumuladas,
    )


# --- TAB-20 bot_event (MIG-0008; T62) --------------------------------------------------


def fila_evento_bot(e: EventoBot) -> Fila:
    exigir(e, EventoBot, "evento")
    return normalizar(
        tablas.bot_event,
        {
            "update_id": e.id_actualizacion,
            "received_at": e.recibido_en,
            "allowed": e.permitido,
            "kind": e.tipo.value,
            "action": None if e.accion is None else e.accion.value,
            "store_code": e.tienda,
            "evaluation_id": e.evaluacion,
        },
    )


def evento_bot_de_fila(f: Mapping[str, Any]) -> EventoBot:
    return EventoBot(
        id_actualizacion=f["update_id"],
        recibido_en=f["received_at"],
        permitido=f["allowed"],
        tipo=TipoActualizacion(f["kind"]),
        accion=enum_o_none(AccionBot, f["action"]),
        tienda=f["store_code"],
        evaluacion=f["evaluation_id"],
    )
