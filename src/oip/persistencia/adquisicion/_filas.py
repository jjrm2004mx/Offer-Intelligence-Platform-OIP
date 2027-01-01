"""Filas de TAB-21 a TAB-26 y los tipos de ``protocolo`` (las dos implementaciones).

Cada fila sale de ``normalizar`` (``repositorios._columnas``): completa, con cada valor como lo
guarda y lo devuelve PostgreSQL, o ``TypeError``/``ValueError`` antes de escribir.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from oip.adquisicion.equipo import ReporteWorker, Topes
from oip.adquisicion.pausas import Consulta, Pausa
from oip.adquisicion.planificador import Trabajo
from oip.adquisicion.tipos import EstadoTrabajo, Resultado, TipoTrabajo
from oip.persistencia.adquisicion import tablas
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    PaginaDescubierta,
    ProductoDescubierto,
    Recibo,
)
from oip.persistencia.repositorios._columnas import Fila, normalizar

__all__ = [
    "COLUMNAS_ULTIMA_VISTA",
    "aviso_de_fila",
    "fila_pagina",
    "fila_producto",
    "otra_vista",
    "pagina_de_fila",
    "consulta_de_fila",
    "fila_aviso",
    "fila_consulta",
    "fila_latido",
    "fila_pausa",
    "fila_recibo",
    "fila_trabajo",
    "id_de_trabajo",
    "latido_de_fila",
    "fila_reporte",
    "reporte_de_fila",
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
            "category": t.categoria,
            "search_id": t.busqueda,
            "query": t.consulta,
            "extra": t.extra,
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
        categoria=f["category"],
        busqueda=f["search_id"],
        consulta=f["query"],
        extra=f["extra"],
    )


def fila_consulta(c: ConsultaRegistrada) -> Fila:
    if not isinstance(c, ConsultaRegistrada):
        raise TypeError("consulta: se esperaba una ConsultaRegistrada")
    return normalizar(
        tablas.crawl_log,
        {
            "id": c.id,
            "crawl_job_id": None if c.trabajo is None else id_de_trabajo(c.trabajo),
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
            "reason": a.motivo,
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
        motivo=f["reason"],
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


def fila_reporte(r: ReporteWorker) -> Fila:
    if not isinstance(r, ReporteWorker):
        raise TypeError("reporte: se esperaba un ReporteWorker")
    t = r.topes
    desde, hasta = r.horario or (None, None)
    return normalizar(
        tablas.worker_report,
        {
            "id": 1,
            "received_at": r.recibido_en,
            "day": r.dia,
            "used_today": r.usadas_hoy,
            "used_month": r.usadas_mes,
            "daily_cap": None if t is None else t.diario,
            "client_reserve": None if t is None else t.clientes,
            "monthly_cap": None if t is None else t.mensual,
            "start_hour": desde,
            "end_hour": hasta,
        },
    )


def reporte_de_fila(f: Mapping[str, Any]) -> ReporteWorker:
    return ReporteWorker(
        recibido_en=f["received_at"],
        dia=f["day"],
        usadas_hoy=f["used_today"],
        usadas_mes=f["used_month"],
        topes=None
        if f["daily_cap"] is None
        else Topes(f["daily_cap"], f["client_reserve"], f["monthly_cap"]),
        horario=None if f["start_hour"] is None else (f["start_hour"], f["end_hour"]),
    )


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


_SEP_RECHAZO = "|"


def fila_pagina(p: PaginaDescubierta) -> Fila:
    if not isinstance(p, PaginaDescubierta):
        raise TypeError("pagina: se esperaba una PaginaDescubierta")
    for item, motivo in p.rechazados:
        if _SEP_RECHAZO in item or _SEP_RECHAZO in motivo:
            raise ValueError("discovery_page.rejected: el itemId y el motivo van sin '|'")
    return normalizar(
        tablas.discovery_page,
        {
            "id": p.id,
            "idempotency_key": p.clave_idempotencia,
            "retailer": p.comercio,
            "source": p.fuente,
            "category": p.categoria,
            "oip_category": p.categoria_oip,
            "url": p.url,
            "nao": p.nao,
            "store_code": p.tienda,
            "seen_at": p.visto_en,
            "state": p.estado,
            "reason": p.motivo,
            "received_at": p.recibida_en,
            "accepted": p.aceptados,
            "new_items": p.nuevos,
            "to_track": p.a_track,
            "rejected": [f"{i}{_SEP_RECHAZO}{m}" for i, m in p.rechazados],
        },
    )


def pagina_de_fila(f: Mapping[str, Any]) -> PaginaDescubierta:
    return PaginaDescubierta(
        id=f["id"],
        clave_idempotencia=f["idempotency_key"],
        comercio=f["retailer"],
        fuente=f["source"],
        categoria=f["category"],
        categoria_oip=f["oip_category"],
        url=f["url"],
        nao=f["nao"],
        tienda=f["store_code"],
        visto_en=f["seen_at"],
        estado=f["state"],
        motivo=f["reason"],
        recibida_en=f["received_at"],
        aceptados=f["accepted"],
        nuevos=f["new_items"],
        a_track=f["to_track"],
        rechazados=tuple(
            tuple(r.split(_SEP_RECHAZO, 1))  # type: ignore[misc]
            for r in f["rejected"]
        ),
    )


def fila_producto(p: ProductoDescubierto) -> Fila:
    """La fila de TAB-29 de un producto visto **por primera vez** (una vez visto, sin
    publicación)."""
    if not isinstance(p, ProductoDescubierto):
        raise TypeError("producto: se esperaba un ProductoDescubierto")
    return normalizar(
        tablas.discovered_item,
        {
            "retailer": p.comercio,
            "item_id": p.item_id,
            "store_code": p.tienda,
            "url": p.url,
            "model": p.modelo,
            "name": p.nombre,
            "price_was": p.precio_anterior,
            "price_current": p.precio_actual,
            "category": p.categoria,
            "oip_category": p.categoria_oip,
            "passes_prefilter": p.pasa_filtro,
            "first_seen_at": p.visto_en,
            "last_seen_at": p.visto_en,
            "times_seen": 1,
            "last_page_id": p.pagina,
            "listing_id": None,
        },
    )


#: Columnas de TAB-29 que cambian con la vista más reciente de un producto.
COLUMNAS_ULTIMA_VISTA = (
    "url",
    "model",
    "name",
    "price_was",
    "price_current",
    "category",
    "oip_category",
    "passes_prefilter",
    "last_page_id",
)


def otra_vista(previa: Mapping[str, Any], nueva: Fila) -> Fila:
    """La fila de TAB-29 tras otra vista (``nueva`` sale de ``fila_producto``): una vez más,
    la primera y la última vez y, si esta vista es la más reciente, sus datos."""
    fila = dict(previa)
    fila["times_seen"] = previa["times_seen"] + 1
    fila["first_seen_at"] = min(previa["first_seen_at"], nueva["first_seen_at"])
    if nueva["last_seen_at"] >= previa["last_seen_at"]:
        fila["last_seen_at"] = nueva["last_seen_at"]
        for columna in COLUMNAS_ULTIMA_VISTA:
            fila[columna] = nueva[columna]
    return fila


def utc(instante: dt.datetime) -> dt.datetime:
    return instante.astimezone(dt.UTC)
