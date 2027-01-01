"""Filas de TAB-30 y TAB-31 y los tipos de ``protocolo`` (las dos implementaciones).

Cada fila sale de ``normalizar`` (``repositorios._columnas``): completa, con cada valor como lo
guarda y lo devuelve PostgreSQL, o ``TypeError``/``ValueError`` antes de escribir.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID

from oip.busqueda.modelos import EstadoComercio, ListaDeOpciones, Opcion, Resultado
from oip.entradas.capturas import Modalidad
from oip.persistencia.busqueda import tablas
from oip.persistencia.busqueda.protocolo import Busqueda, OpcionGuardada, SolicitudGuardada
from oip.persistencia.busqueda.tablas import EstadoBusqueda, GrupoGuardado
from oip.persistencia.repositorios._columnas import Fila, normalizar, utc

__all__ = [
    "busqueda_de_fila",
    "fila_busqueda_nueva",
    "filas_opciones",
    "json_comercios",
    "opcion_de_fila",
    "opciones_de_lista",
]


def json_comercios(comercios: Mapping[str, EstadoComercio]) -> str:
    """``retailer_states`` como texto JSON canónico (llaves ordenadas)."""
    datos = {str(c): EstadoComercio(e).value for c, e in comercios.items()}
    return json.dumps(datos, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _comercios_de(valor: Any) -> dict[str, EstadoComercio] | None:
    if valor is None:
        return None
    datos = json.loads(valor) if isinstance(valor, str) else valor
    return {c: EstadoComercio(e) for c, e in sorted(datos.items())}


def fila_busqueda_nueva(solicitud: SolicitudGuardada, iniciada_en: dt.datetime) -> Fila:
    fila = normalizar(
        tablas.client_search,
        {
            "client_request_id": solicitud.id,
            "config_version_id": solicitud.id_configuracion,
            "items": tuple(solicitud.solicitud.items),
            "state": EstadoBusqueda.BUSCANDO,
            "started_at": iniciada_en,
            "extra": solicitud.extra,
        },
    )
    fila.pop("id")
    return fila


def busqueda_de_fila(f: Mapping[str, Any]) -> Busqueda:
    def instante(nombre: str) -> dt.datetime | None:
        valor = f[nombre]
        return None if valor is None else utc(valor)

    return Busqueda(
        numero=f["id"],
        solicitud=f["client_request_id"],
        id_configuracion=f["config_version_id"],
        items=tuple(f["items"]),
        estado=EstadoBusqueda(f["state"]),
        iniciada_en=utc(f["started_at"]),
        planeada_en=instante("planned_at"),
        terminada_en=instante("finished_at"),
        avisada_tarde_en=instante("late_notified_at"),
        avisada_lista_en=instante("ready_notified_at"),
        resultado=None if f["outcome"] is None else Resultado(f["outcome"]),
        comercios=_comercios_de(f["retailer_states"]),
        modalidad_sugerida=(
            None if f["suggested_modality"] is None else Modalidad(f["suggested_modality"])
        ),
        tasa_impuesto_pct=f["tax_rate_pct"],
        extra=f["extra"],
    )


def _guardada(
    opcion: Opcion, posicion: int, grupo: GrupoGuardado, **cambios: Any
) -> OpcionGuardada:
    datos: dict[str, Any] = {
        "posicion": posicion,
        "grupo": grupo,
        "recomendada": opcion.recomendada,
        "item": opcion.item,
        "observaciones": tuple(UUID(r) for r in opcion.referencias),
        "comercio": opcion.comercio,
        "cadena": opcion.cadena,
        "sucursal": opcion.sucursal,
        "vendedor": str(opcion.vendedor),
        "estado": opcion.estado.value,
        "modo_compra": opcion.modo_compra.value,
        "precio": opcion.precio,
        "envio": opcion.envio,
        "piezas": opcion.piezas,
        "disponibles": opcion.disponibles,
        "total": opcion.total,
        "impuesto": opcion.impuesto_estimado,
        "disponibilidad": opcion.disponibilidad.value,
        "confianza": None if opcion.confianza is None else opcion.confianza.value,
        "calidad": None if opcion.calidad is None else opcion.calidad.value,
        "consultada_en": opcion.consultada_en,
        "url": opcion.url,
        "motivo": None if opcion.motivo is None else opcion.motivo.value,
        "marcas": tuple(m.value for m in opcion.marcas),
    }
    datos.update(cambios)
    return OpcionGuardada(**datos)


def opciones_de_lista(lista: ListaDeOpciones) -> tuple[OpcionGuardada, ...]:
    """Las filas de TAB-31 de una lista: disponibles, otras y, al final, las dos partes del
    par. El ahorro y los costos aparte van en la recomendada."""
    salida: list[OpcionGuardada] = []
    costos = lista.costos_aparte
    for opcion in lista.disponibles:
        cambios: dict[str, Any] = {}
        if opcion.recomendada:
            cambios["ahorro"] = lista.ahorro
            if costos is not None:
                cambios["viaje"] = costos.viaje
                cambios["entrega"] = costos.entrega
        salida.append(_guardada(opcion, len(salida) + 1, GrupoGuardado.DISPONIBLE, **cambios))
    for opcion in lista.otras:
        salida.append(_guardada(opcion, len(salida) + 1, GrupoGuardado.OTRA))
    if lista.par is not None:
        par = lista.par
        for opcion, piezas in par.partes:
            salida.append(
                _guardada(
                    opcion,
                    len(salida) + 1,
                    GrupoGuardado.PAR,
                    recomendada=False,
                    piezas=piezas,
                    total=par.total,
                    impuesto=par.impuesto_estimado,
                    ahorro=par.ahorro,
                    ahorro_pct=par.ahorro_pct,
                    motivo=None,
                    marcas=(),
                )
            )
    return tuple(salida)


def filas_opciones(numero: int, opciones: tuple[OpcionGuardada, ...]) -> list[Fila]:
    return [
        normalizar(
            tablas.client_search_option,
            {
                "search_id": numero,
                "position": o.posicion,
                "option_group": o.grupo,
                "recommended": o.recomendada,
                "item": o.item,
                "observation_ids": tuple(str(i) for i in o.observaciones),
                "retailer": o.comercio,
                "chain": o.cadena,
                "store_code": o.sucursal,
                "seller": o.vendedor,
                "condition": o.estado,
                "purchase_mode": o.modo_compra,
                "price": o.precio,
                "shipping": o.envio,
                "pieces": o.piezas,
                "available_quantity": o.disponibles,
                "total": o.total,
                "tax_estimate": o.impuesto,
                "availability": o.disponibilidad,
                "confidence": o.confianza,
                "price_quality": o.calidad,
                "extracted_at": o.consultada_en,
                "url": o.url,
                "reason": o.motivo,
                "marks": o.marcas,
                "savings": o.ahorro,
                "savings_pct": o.ahorro_pct,
                "trip_cost": o.viaje,
                "delivery_cost": o.entrega,
            },
        )
        for o in opciones
    ]


def opcion_de_fila(f: Mapping[str, Any]) -> OpcionGuardada:
    return OpcionGuardada(
        posicion=f["position"],
        grupo=GrupoGuardado(f["option_group"]),
        recomendada=f["recommended"],
        item=f["item"],
        observaciones=tuple(UUID(i) for i in f["observation_ids"]),
        comercio=f["retailer"],
        cadena=f["chain"],
        sucursal=f["store_code"],
        vendedor=f["seller"],
        estado=f["condition"],
        modo_compra=f["purchase_mode"],
        precio=f["price"],
        envio=f["shipping"],
        piezas=f["pieces"],
        disponibles=f["available_quantity"],
        total=f["total"],
        impuesto=f["tax_estimate"],
        disponibilidad=f["availability"],
        confianza=f["confidence"],
        calidad=f["price_quality"],
        consultada_en=utc(f["extracted_at"]),
        url=f["url"],
        motivo=f["reason"],
        marcas=tuple(f["marks"]),
        ahorro=f["savings"],
        ahorro_pct=f["savings_pct"],
        viaje=f["trip_cost"],
        entrega=f["delivery_cost"],
    )


def cambios_lista(
    lista: ListaDeOpciones,
    estado: EstadoBusqueda,
    comercios: Mapping[str, EstadoComercio],
    ahora: dt.datetime,
) -> Fila:
    """Las columnas de TAB-30 que cambia ``guardar_lista``, ya normalizadas."""
    if estado is EstadoBusqueda.BUSCANDO:
        raise ValueError("client_search.state: una lista deja la búsqueda PARCIAL o LISTA")
    completa = normalizar(
        tablas.client_search,
        {
            "id": 1,
            "client_request_id": UUID(int=0),
            "config_version_id": 1,
            "items": ("x",),
            "state": EstadoBusqueda(estado),
            "started_at": ahora,
            "finished_at": ahora,
            "outcome": lista.resultado,
            "retailer_states": json_comercios(comercios),
            "suggested_modality": lista.modalidad_sugerida,
            "tax_rate_pct": Decimal(lista.tasa_impuesto_pct),
            "extra": False,
        },
    )
    claves = (
        "state",
        "finished_at",
        "outcome",
        "retailer_states",
        "suggested_modality",
        "tax_rate_pct",
    )
    return {k: completa[k] for k in claves}
