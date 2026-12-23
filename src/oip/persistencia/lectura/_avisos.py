"""Viajes y avisos de la lectura (T60; CMP-56; design.md §4, §6, §7 y §10; CTR-19).

Lo comparten los dos adaptadores de ``ConsultasLectura``: cada uno lee sus filas de TAB-13 a
TAB-16 y TAB-19 (``alert``, ``alert_decision``, ``trip``, ``trip_state`` y ``store_notice``), las
oportunidades vigentes y las filas de evaluación que hagan falta, y aquí se arman los modelos.
Sin reloj, sin I/O y sin reglas nuevas: solo se lee lo que el servicio de avisos guardó.

Qué es "a ``al``" (nada posterior a ``al``):

- **Estado de viaje** (TAB-15 se reemplaza en su lugar): cuenta si ``updated_at ≤ al`` y su
  evaluación es una oportunidad **vigente** a ``al`` (``NIVEL_ASIGNADO``, CMP-25). El servicio
  no actualiza los estados de las evaluaciones que dejaron de ser vigentes (T59), así que uno
  de esos ya no dice nada.
- **Viaje** (TAB-16, solo se inserta): ``computed_at ≤ al`` y con algún estado ``IR`` que lo
  nombre.
- **Decisión** (TAB-14): ``decided_at ≤ al``. Su mensaje cuenta si ``alert.decided_at ≤ al``;
  entregado o no entregado si esos instantes ya pasaron a ``al``; si no, por entregar. Una
  decisión acumulada cuyo agrupado aún no existía a ``al`` está "acumulada".
- **Aviso de tienda** (TAB-19): abierto a ``al`` si ``raised_at ≤ al`` y no se limpió a ``al``.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from oip.catalogos import Canal, Confianza
from oip.configuracion import ConfiguracionVersionada
from oip.lectura import textos
from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import (
    AvisoDeFila,
    AvisoDeTiendaLeido,
    AvisoNoEntregado,
    EsperaLeida,
    FilaEvaluacion,
    OportunidadLeida,
    ViajeDeFila,
    ViajeLeido,
    Viajes,
)

__all__ = [
    "IR",
    "EN_ESPERA",
    "armar_avisos_de_tienda",
    "armar_no_entregados",
    "armar_viajes",
    "con_viaje_y_aviso",
    "estados_vigentes",
    "ids_de_viajes",
    "no_entregados",
]

Fila = Mapping[str, Any]
AMomento = Callable[[datetime], Momento]

IR = "IR"
EN_ESPERA = "EN_ESPERA"
_ENTREGADO, _NO_ENTREGADO, _PENDIENTE, _ACUMULADO = (
    "ENTREGADO",
    "NO_ENTREGADO",
    "PENDIENTE",
    "ACUMULADO",
)
_RANGO_CONFIANZA = {Confianza.BAJA.value: 0, Confianza.MEDIA.value: 1, Confianza.ALTA.value: 2}


def _antes(instante: datetime | None, al: datetime) -> bool:
    return instante is not None and instante <= al


def estados_vigentes(
    estados: Iterable[Fila], vigentes: Iterable[UUID], al: datetime
) -> dict[UUID, Fila]:
    """Los estados de viaje que cuentan a ``al``, por evaluación (ver el docstring)."""
    ids = set(vigentes)
    return {
        e["evaluation_id"]: e
        for e in estados
        if e["evaluation_id"] in ids and e["updated_at"] <= al
    }


def ids_de_viajes(estados: Mapping[UUID, Fila]) -> set[UUID]:
    """Las evaluaciones que salen en la pantalla Viajes: las ``IR`` y las ``EN_ESPERA``."""
    return {id_ for id_, e in estados.items() if e["recommendation"] in (IR, EN_ESPERA)}


# --- Filas de evaluación -------------------------------------------------------------------


def _viaje_de_fila(estado: Fila, momento: AMomento) -> ViajeDeFila:
    espera = estado["wait_until"]
    return ViajeDeFila(
        recomendacion=Codigo.de(estado["recommendation"]),
        motivo=None if estado["reason"] is None else Codigo.de(estado["reason"]),
        espera_hasta=None if espera is None else momento(espera),
    )


def _estado_del_mensaje(aviso: Fila, al: datetime) -> str:
    if _antes(aviso["delivered_at"], al):
        return _ENTREGADO
    if _antes(aviso["undelivered_at"], al):
        return _NO_ENTREGADO
    return _PENDIENTE


def _aviso_de_fila(decision: Fila, avisos: Mapping[UUID, Fila], al: datetime) -> AvisoDeFila:
    mensaje = avisos.get(decision["alert_id"]) if decision["alert_id"] is not None else None
    if mensaje is not None and mensaje["decided_at"] <= al:
        estado: str | None = _estado_del_mensaje(mensaje, al)
    elif decision["accumulated"]:
        estado = _ACUMULADO
    else:
        estado = None
    return AvisoDeFila(
        decision=Codigo.de(decision["decision"]),
        estado=None if estado is None else Codigo.de(estado),
    )


def con_viaje_y_aviso(
    filas: Iterable[FilaEvaluacion],
    estados: Mapping[UUID, Fila],
    decisiones: Mapping[UUID, Fila],
    avisos: Mapping[UUID, Fila],
    al: datetime,
    momento: AMomento,
) -> list[FilaEvaluacion]:
    """Cada fila con su estado de viaje (de ``estados``, ya vigentes a ``al``) y su aviso (de
    ``decisiones`` por evaluación y ``avisos`` por id)."""
    resultado = []
    for fila in filas:
        estado = estados.get(fila.id)
        decision = decisiones.get(fila.id)
        if decision is not None and decision["decided_at"] > al:
            decision = None
        resultado.append(
            replace(
                fila,
                viaje=None if estado is None else _viaje_de_fila(estado, momento),
                aviso=None if decision is None else _aviso_de_fila(decision, avisos, al),
            )
        )
    return resultado


# --- Oportunidades -------------------------------------------------------------------------


def _oportunidad(fila: FilaEvaluacion) -> OportunidadLeida:
    elegido = None if fila.canal_elegido is None else fila.canal_elegido.codigo
    canal = {Canal.AMAZON.value: fila.amazon, Canal.LOCAL.value: fila.local}.get(elegido or "")
    return OportunidadLeida(
        id=fila.id,
        producto=fila.producto,
        comercio=fila.comercio,
        sucursal=fila.sucursal,
        nivel=fila.nivel,
        canal_elegido=fila.canal_elegido,
        ganancia=None if canal is None else canal.ganancia_total,
        titulo=fila.titulo,
        categoria=fila.categoria,
    )


def _confianza(estado: Fila) -> Codigo | None:
    return None if estado["confidence"] is None else Codigo.de(Confianza(estado["confidence"]))


def armar_viajes(
    estados: Mapping[UUID, Fila],
    viajes: Mapping[UUID, Fila],
    filas: Mapping[UUID, FilaEvaluacion],
    al: datetime,
    momento: AMomento,
) -> Viajes:
    """Los viajes ``IR`` (de mayor a menor ganancia del viaje, después por id) con sus
    oportunidades (en el orden de las tiendas del viaje, después por id) y las oportunidades
    ``EN_ESPERA`` (la que vence primero, primero). ``estados`` ya son los vigentes a ``al``;
    ``filas`` da la fila de cada evaluación (una sin fila no se muestra)."""
    por_viaje: dict[UUID, list[Fila]] = {}
    esperas = []
    for id_, estado in sorted(estados.items()):
        if id_ not in filas:
            continue
        if estado["recommendation"] == IR:
            viaje = viajes.get(estado["trip_id"])
            if viaje is not None and viaje["computed_at"] <= al:
                por_viaje.setdefault(viaje["id"], []).append(estado)
        elif estado["recommendation"] == EN_ESPERA:
            primera = estado["first_waiting_at"]
            esperas.append(
                EsperaLeida(
                    oportunidad=_oportunidad(filas[id_]),
                    tienda=estado["store_code"],
                    desde=None if primera is None else momento(primera),
                    espera_hasta=momento(estado["wait_until"]),
                    confianza=_confianza(estado),
                    sin_confirmar=bool(estado["unconfirmed"]),
                )
            )
    leidos = []
    for id_viaje, miembros in por_viaje.items():
        v = viajes[id_viaje]
        tiendas = tuple(v["stores"])

        def orden(e: Fila, tiendas: tuple[str, ...] = tiendas) -> tuple[int, UUID]:
            codigo = e["store_code"]
            return (
                tiendas.index(codigo) if codigo in tiendas else len(tiendas),
                e["evaluation_id"],
            )

        miembros.sort(key=orden)
        confianzas = [e["confidence"] for e in miembros if e["confidence"] is not None]
        baja = min(confianzas, key=_RANGO_CONFIANZA.__getitem__, default=None)
        leidos.append(
            ViajeLeido(
                id=id_viaje,
                calculado=momento(v["computed_at"]),
                tiendas=tiendas,
                zona=Codigo.de(v["zone"]),
                km=v["km"],
                horas=v["hours"],
                costo=Monto.de(v["cost"]),
                ganancia_oportunidades=Monto.de(v["opportunities_profit"]),
                ganancia=Monto.de(v["trip_profit"]),
                llamar=bool(v["call"]),
                confianza=None if baja is None else Codigo.de(Confianza(baja)),
                sin_confirmar=any(e["unconfirmed"] for e in miembros),
                oportunidades=tuple(_oportunidad(filas[e["evaluation_id"]]) for e in miembros),
            )
        )
    leidos.sort(key=lambda v: (-v.ganancia.valor, v.id))
    esperas.sort(key=lambda e: (e.espera_hasta.utc, e.oportunidad.id))
    return Viajes(viajes=tuple(leidos), en_espera=tuple(esperas))


def no_entregados(avisos: Iterable[Fila], al: datetime) -> list[Fila]:
    """Los mensajes no entregados a ``al``."""
    return [a for a in avisos if _antes(a["undelivered_at"], al)]


def armar_no_entregados(
    avisos: Iterable[Fila],
    decisiones: Iterable[Fila],
    filas: Mapping[UUID, FilaEvaluacion],
    momento: AMomento,
) -> tuple[AvisoNoEntregado, ...]:
    """Cada mensaje de ``avisos`` (ya no entregados a ``al``), el más reciente primero, con las
    oportunidades que lleva (orden de ``decided_at`` y evaluación)."""
    por_aviso: dict[UUID, list[Fila]] = {}
    for d in decisiones:
        if d["alert_id"] is not None:
            por_aviso.setdefault(d["alert_id"], []).append(d)
    leidos = []
    for a in avisos:
        propias = sorted(
            por_aviso.get(a["id"], ()), key=lambda d: (d["decided_at"], d["evaluation_id"])
        )
        primer = a["first_attempt_at"]
        leidos.append(
            AvisoNoEntregado(
                id=a["id"],
                clase=Codigo.de(a["kind"]),
                decidido=momento(a["decided_at"]),
                primer_intento=None if primer is None else momento(primer),
                no_entregado=momento(a["undelivered_at"]),
                intentos=int(a["attempts"]),
                oportunidades=tuple(
                    _oportunidad(filas[d["evaluation_id"]])
                    for d in propias
                    if d["evaluation_id"] in filas
                ),
            )
        )
    leidos.sort(key=lambda a: (a.no_entregado.utc, a.id), reverse=True)
    return tuple(leidos)


def armar_avisos_de_tienda(
    avisos_de_tienda: Iterable[Fila],
    avisos: Mapping[UUID, Fila],
    config: ConfiguracionVersionada,
    al: datetime,
    momento: AMomento,
) -> tuple[AvisoDeTiendaLeido, ...]:
    """Los avisos de tienda abiertos a ``al``, en orden de tienda, tipo y ``raised_at``."""
    sucursales = config.contenido.stores
    abiertos = [
        n for n in avisos_de_tienda if n["raised_at"] <= al and not _antes(n["cleared_at"], al)
    ]
    abiertos.sort(key=lambda n: (n["store_code"], n["kind"], n["raised_at"]))
    leidos = []
    for n in abiertos:
        tienda = n["store_code"]
        sucursal = sucursales.get(tienda)
        mensaje = avisos.get(n["alert_id"]) if n["alert_id"] is not None else None
        plantilla = textos.QUE_HACER_TIENDA.get(n["kind"], "{tienda}")
        leidos.append(
            AvisoDeTiendaLeido(
                tienda=tienda,
                comercio=None if sucursal is None else Codigo.de_comercio(sucursal.retailer),
                tipo=Codigo.de(n["kind"]),
                levantado=momento(n["raised_at"]),
                enviado=mensaje is not None and _antes(mensaje["delivered_at"], al),
                que_hacer=plantilla.format(tienda=tienda),
            )
        )
    return tuple(leidos)
