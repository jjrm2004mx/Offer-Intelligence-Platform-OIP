"""Pantalla Inicio (CMP-85; DEC-360): lo más importante del día, para decidir en un vistazo.

Junta lo que las demás pantallas ya muestran: las oportunidades abiertas y lo que dejarían, las
mejores primero, el viaje que conviene, los mejores descuentos por evaluar, lo que espera a Jesús
y el estado del sistema. Si ninguna conviene, dice por qué. No calcula ninguna regla: las cifras
salen de ``Hoy`` y de las lecturas de cada pantalla, ya con su formato.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.catalogos import Resultado
from oip.lectura.columnas import iso_utc
from oip.lectura.filtros import ORDEN_EVALUACIONES, FiltroEvaluaciones, FiltroSolicitudes
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.modelos import DescubiertoLeido, FilaEvaluacion, Hoy
from oip.web.api import _SOLO_AL
from oip.web.vistas._comun import (
    _consultas,
    _Formulario,
    _pantalla,
    _responder,
    _url,
    enlace_seguro,
    fecha_larga,
)
from oip.web.vistas._motivos import por_que_no

router = APIRouter()

_MEJORES = 4
_DESCUBIERTOS = 5
_SOLICITUDES = 3
# Lo descubierto que todavía puede llegar a oportunidad (textos.SEGUIMIENTO_DESCUBIERTO).
_POR_EVALUAR = frozenset({"PASA_FILTRO", "EN_SEGUIMIENTO"})


@dataclass(frozen=True)
class Pendiente:
    """Algo que espera a Jesús: qué pasa, qué hacer y a dónde ir."""

    icono: str
    tono: str
    titulo: str
    detalle: str
    href: str


@dataclass(frozen=True)
class _Tramo:
    """Un nivel del reparto de oportunidades: su cuenta, su enlace y su lugar en la barra."""

    codigo: Any
    cuantas: int
    numero: int
    x: str
    ancho: str
    href: str


def _cuantos(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


def _reparto(hoy: Hoy) -> list[_Tramo]:
    """La barra de niveles: anchos en porcentaje de las abiertas, en el orden de los niveles."""
    tramos, antes = [], 0
    for n, (codigo, cuantas) in enumerate(hoy.por_nivel, start=1):
        x = 100 * antes // hoy.abiertas if hoy.abiertas else 0
        antes += cuantas
        fin = 100 * antes // hoy.abiertas if hoy.abiertas else 0
        href = _url("/oportunidades", {"nivel": [codigo.codigo]})
        tramos.append(_Tramo(codigo, cuantas, n, f"{x}%", f"{fin - x}%", href))
    return tramos


def _pendientes(consultas: Any, hoy: Hoy, al: datetime) -> list[Pendiente]:
    lista: list[Pendiente] = []
    no_entregados = consultas.avisos_no_entregados(al)
    if no_entregados:
        lista.append(
            Pendiente(
                "campana",
                "peligro",
                _cuantos(len(no_entregados), "aviso no se entregó", "avisos no se entregaron"),
                "Agotó sus reintentos: sus ofertas solo están en el tablero.",
                "/oportunidades#aviso-no-entregado",
            )
        )
    for pausa in hoy.pausas:
        cuando = (
            f"Se reanuda el {pausa.hasta.texto}."
            if pausa.hasta is not None
            else "Sigue en pausa hasta que la autorices."
        )
        lista.append(
            Pendiente(
                "espera", "aviso", f"{pausa.comercio.texto} está en pausa", cuando, "/descubiertos"
            )
        )
    if not hoy.worker_activo:
        visto = hoy.worker_visto
        lista.append(
            Pendiente(
                "robot",
                "aviso",
                "El Worker no da señal",
                (f"Se reportó {visto.relativo}. " if visto else "Nunca se ha reportado. ")
                + "Revisa que tu PC esté encendida y el Worker abierto.",
                "/descubiertos",
            )
        )
    for consulta in hoy.consultas:
        if consulta.agotadas or consulta.usadas >= consulta.tope:
            lista.append(
                Pendiente(
                    "medidor",
                    "aviso",
                    f"{consulta.comercio.texto} llegó a su tope de hoy",
                    "Ya no quedan consultas. Mañana sigue solo."
                    if consulta.agotadas
                    else f"{consulta.usadas} de {consulta.tope} consultas. Mañana sigue solo.",
                    "/configuracion/busqueda",
                )
            )
    if hoy.en_revision:
        lista.append(
            Pendiente(
                "revision",
                "neutro",
                _cuantos(hoy.en_revision, "oferta por revisar", "ofertas por revisar"),
                "Les falta un dato para poder recomendarlas.",
                "/revision-manual",
            )
        )
    for aviso in consultas.avisos_de_tienda(al):
        lista.append(Pendiente("tiendas", "aviso", aviso.que_hacer, aviso.tipo.texto, "/tiendas"))
    return lista


def _descuentos(todos: tuple[DescubiertoLeido, ...]) -> list[dict[str, Any]]:
    """Los descuentos anunciados más altos entre lo que aún puede evaluarse."""
    candidatos = [
        d for d in todos if d.descuento is not None and d.seguimiento.codigo in _POR_EVALUAR
    ]
    candidatos.sort(key=lambda d: d.descuento.valor, reverse=True)  # type: ignore[union-attr]
    return [{"d": d, "enlace": enlace_seguro(d.url)} for d in candidatos[:_DESCUBIERTOS]]


def _canal(fila: FilaEvaluacion) -> Any:
    codigo = fila.canal_del_nivel or fila.canal_elegido
    if codigo is None:
        return None
    return fila.amazon if codigo.codigo == "amazon" else fila.local


@router.get("/", include_in_schema=False)
@_pantalla
def inicio(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _SOLO_AL)
    al = p.al(solicitud)
    consultas = _consultas(solicitud)
    hoy = consultas.hoy(al)
    mejores = consultas.evaluaciones(
        FiltroEvaluaciones(
            vista="vigentes", resultados=frozenset({Resultado.NIVEL_ASIGNADO.value})
        ),
        ORDEN_EVALUACIONES,
        PedidoDePagina(_MEJORES, None),
        al,
    )
    return _responder(
        solicitud,
        "inicio.html",
        activa="inicio",
        fecha=fecha_larga(al, solicitud.app.state.zona),
        hoy=hoy,
        reparto=_reparto(hoy),
        mejores=[{"f": f, "canal": _canal(f)} for f in mejores.filas],
        por_que_no=None if hoy.abiertas else por_que_no(consultas.no_convienen(al)),
        al=iso_utc(mejores.al),
        viajes=consultas.viajes(al).viajes,
        descuentos=_descuentos(consultas.descubiertos(al)),
        solicitudes=consultas.solicitudes(FiltroSolicitudes(), al)[:_SOLICITUDES],
        pendientes=_pendientes(consultas, hoy, al),
        compras=consultas.compras(al),
    )
