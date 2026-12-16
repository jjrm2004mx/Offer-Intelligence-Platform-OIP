"""Filas de TAB-21 a TAB-26 y los tipos de ``protocolo`` (las dos implementaciones).

Cada fila sale de ``normalizar`` (``repositorios._columnas``): completa, con cada valor como lo
guarda y lo devuelve PostgreSQL, o ``TypeError``/``ValueError`` antes de escribir.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from oip.adquisicion.pausas import Consulta, Pausa
from oip.adquisicion.planificador import Trabajo
from oip.adquisicion.tipos import EstadoTrabajo, Resultado, TipoTrabajo
from oip.persistencia.adquisicion import tablas
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    Recibo,
)
from oip.persistencia.repositorios._columnas import Fila, normalizar

__all__ = [
    "aviso_de_fila",
    "consulta_de_fila",
    "fila_aviso",
    "fila_consulta",
    "fila_latido",
    "fila_pausa",
    "fila_recibo",
    "fila_trabajo",
    "id_de_trabajo",
    "latido_de_fila",
    "pausa_de_fila",
    "recibo_de_fila",
    "trabajo_de_fila",
]


def id_de_trabajo(valor: object) -> UUID:
    """El ``crawlJobId`` como ``UUID``: el ``id`` de un ``Trabajo`` es su texto canónico."""
    if type(valor) is not str:
        raise TypeError("id del trabajo: se esperaba texto")
    try:
        id_ = UUID(valor)
    except ValueError:
        raise ValueError("id del trabajo: se esperaba un UUID") from None
    if str(id_) != valor:
        raise ValueError("id del trabajo: se esperaba el UUID en minúsculas con guiones")
    return id_


def fila_trabajo(t: Trabajo) -> Fila:
    if not isinstance(t, Trabajo):
        raise TypeError("trabajo: se esperaba un Trabajo")
    return normalizar(
        tablas.crawl_job,
        {
            "id": id_de_trabajo(t.id),
            "retailer": t.comercio,
            "kind": TipoTrabajo(t.tipo),
            "priority": t.prioridad,
            "target": t.objetivo,
            "store_code": t.sucursal,
            "state": EstadoTrabajo(t.estado),
            "attempts": t.intentos,
            "next_attempt_at": t.siguiente_intento_en,
            "taken_at": t.tomado_en,
            "deadline_at": t.plazo,
            "created_at": t.creado_en,
        },
    )


def trabajo_de_fila(f: Mapping[str, Any]) -> Trabajo:
    return Trabajo(
        id=str(f["id"]),
        comercio=f["retailer"],
        tipo=TipoTrabajo(f["kind"]),
        objetivo=f["target"],
        estado=EstadoTrabajo(f["state"]),
        creado_en=f["created_at"],
        sucursal=f["store_code"],
        intentos=f["attempts"],
        siguiente_intento_en=f["next_attempt_at"],
        tomado_en=f["taken_at"],
        plazo=f["deadline_at"],
    )


def fila_consulta(c: ConsultaRegistrada) -> Fila:
    if not isinstance(c, ConsultaRegistrada):
        raise TypeError("consulta: se esperaba una ConsultaRegistrada")
    return normalizar(
        tablas.crawl_log,
        {
            "id": c.id,
            "crawl_job_id": id_de_trabajo(c.trabajo),
            "retailer": c.comercio,
            "at": c.instante,
            "outcome": Resultado(c.resultado),
            "duration_ms": c.duracion_ms,
            "phase": c.fase,
            "access_mode": c.modo_acceso,
            "error_code": c.codigo_error,
        },
    )


def consulta_de_fila(f: Mapping[str, Any]) -> Consulta:
    return Consulta(f["at"], Resultado(f["outcome"]))


def fila_pausa(p: Pausa) -> Fila:
    if not isinstance(p, Pausa):
        raise TypeError("pausa: se esperaba una Pausa")
    return normalizar(
        tablas.retailer_pause,
        {
            "retailer": p.comercio,
            "started_at": p.inicio,
            "until": p.hasta,
            "step": p.escalon,
            "blocked": p.bloqueadas,
            "total": p.total,
            "authorized_at": p.autorizada_en,
            "authorized_by": p.autorizada_por,
        },
    )


def pausa_de_fila(f: Mapping[str, Any]) -> Pausa:
    return Pausa(
        comercio=f["retailer"],
        inicio=f["started_at"],
        hasta=f["until"],
        escalon=f["step"],
        bloqueadas=f["blocked"],
        total=f["total"],
        autorizada_en=f["authorized_at"],
        autorizada_por=f["authorized_by"],
    )


def fila_aviso(a: AvisoAdquisicion) -> Fila:
    if not isinstance(a, AvisoAdquisicion):
        raise TypeError("aviso: se esperaba un AvisoAdquisicion")
    return normalizar(
        tablas.acquisition_notice,
        {
            "id": a.id,
            "kind": ClaseAvisoAdquisicion(a.clase),
            "retailer": a.comercio,
            "raised_at": a.levantado_en,
            "step": a.escalon,
            "until": a.hasta,
            "blocked": a.bloqueadas,
            "total": a.total,
            "alert_id": a.aviso,
        },
    )


def aviso_de_fila(f: Mapping[str, Any]) -> AvisoAdquisicion:
    return AvisoAdquisicion(
        id=f["id"],
        clase=ClaseAvisoAdquisicion(f["kind"]),
        levantado_en=f["raised_at"],
        comercio=f["retailer"],
        escalon=f["step"],
        hasta=f["until"],
        bloqueadas=f["blocked"],
        total=f["total"],
        aviso=f["alert_id"],
    )


def fila_latido(latido: Latido) -> Fila:
    if not isinstance(latido, Latido):
        raise TypeError("latido: se esperaba un Latido")
    return normalizar(
        tablas.worker_heartbeat,
        {"accepted": latido.aceptado, "phase": latido.fase, "seen_at": latido.visto_en},
    )


def latido_de_fila(f: Mapping[str, Any]) -> Latido:
    return Latido(f["accepted"], f["phase"], f["seen_at"])


def fila_recibo(r: Recibo) -> Fila:
    if not isinstance(r, Recibo):
        raise TypeError("recibo: se esperaba un Recibo")
    return normalizar(
        tablas.worker_receipt,
        {
            "crawl_job_id": id_de_trabajo(r.trabajo),
            "idempotency_key": r.clave_idempotencia,
            "received_at": r.recibido_en,
            "load_run_id": r.carga,
            "rejected_reason": r.motivo_rechazo,
        },
    )


def recibo_de_fila(f: Mapping[str, Any]) -> Recibo:
    return Recibo(
        trabajo=str(f["crawl_job_id"]),
        clave_idempotencia=f["idempotency_key"],
        recibido_en=f["received_at"],
        carga=f["load_run_id"],
        motivo_rechazo=f["rejected_reason"],
    )


def utc(instante: dt.datetime) -> dt.datetime:
    return instante.astimezone(dt.UTC)
