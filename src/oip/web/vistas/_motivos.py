"""Por qué no conviene una oferta (CMP-85; DEC-360), para Inicio, Oportunidades y el Detalle.

Dice en palabras los motivos que guardó el motor, con las cifras guardadas. Aquí no se decide ni se
vuelve a calcular ninguna regla.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from oip.catalogos import CausaCanalCerrado, Motivo, Resultado
from oip.lectura import textos
from oip.lectura.filtros import FiltroEvaluaciones
from oip.lectura.formato import Codigo, Monto, Porcentaje
from oip.lectura.modelos import DetalleEvaluacion, NoConvienen
from oip.lectura.requisitos import AvanceDelHistorial, avance_del_historial
from oip.web.vistas._comun import _url

#: Los valores de ``resultado`` en la URL de Oportunidades.
EN_CONTRA = sorted(FiltroEvaluaciones.no_convienen().resultados)

_ICONOS = {
    Motivo.EVITAR.value: "prohibido",
    Motivo.MERCADO_YA_BARATO.value: "porcentaje",
    Motivo.SIN_CANAL_DISPONIBLE.value: "carrito",
    Motivo.MARGEN_NEGATIVO.value: "tendencia-baja",
    Motivo.SOLO_REFERENCIA.value: "balanza",
    Motivo.SIN_HISTORIAL_SUFICIENTE.value: "historial",
    Motivo.SIN_REFERENCIA_DE_USADOS.value: "etiqueta",
    Motivo.COINCIDENCIA_NO_CONFIRMADA.value: "codigo",
    Motivo.VENDEDOR_EXTERNO.value: "tiendas",
    Motivo.PARTICULAR.value: "usuario",
    Motivo.RIESGO_DE_PROCEDENCIA.value: "escudo",
    Motivo.DEMANDA_DESCONOCIDA.value: "ayuda",
    Resultado.SIN_NIVEL.value: "meta",
}

# Dónde está el valor de Configuración que decide un motivo. No están los que dependen de un dato
# que falta o de quién vende: ningún valor los quita.
_AJUSTES = {
    Motivo.EVITAR.value: ("/configuracion/listas", "Ver la lista"),
    Motivo.MERCADO_YA_BARATO.value: ("/configuracion/descuentos", "Cambiar el mínimo"),
    Motivo.MARGEN_NEGATIVO.value: ("/configuracion/costos", "Ver los costos"),
    Motivo.SOLO_REFERENCIA.value: ("/configuracion/descuentos", "Cambiar el mínimo"),
    Motivo.SIN_HISTORIAL_SUFICIENTE.value: (
        "/configuracion/descuentos",
        "Cambiar cuántos se piden",
    ),
    Motivo.RIESGO_DE_PROCEDENCIA.value: ("/configuracion/listas", "Ver la lista"),
}


def icono_del_motivo(codigo: str) -> str:
    return _ICONOS.get(codigo, "atencion")


# --- Todas juntas: Inicio y Oportunidades ----------------------------------------------------


@dataclass(frozen=True)
class Razon:
    """Un motivo en palabras, cuántas ofertas lo tienen y el enlace a ellas."""

    icono: str
    titulo: str
    por_que: str
    cuantas: int
    href: str


@dataclass(frozen=True)
class PorQueNo:
    total: int
    href: str
    razones: tuple[Razon, ...]


def por_que_no(cuenta: NoConvienen) -> PorQueNo | None:
    """Lo que pinta ``_por_que_no.html``; ``None`` si no hay ninguna en contra. Cada enlace abre
    justo las que cuenta su renglón."""
    if not cuenta.total:
        return None
    razones = []
    for motivo, cuantas in cuenta.por_motivo:
        de_un_resultado = motivo.codigo in EN_CONTRA
        pares = (
            {"resultado": [motivo.codigo]}
            if de_un_resultado
            else {"resultado": EN_CONTRA, "motivo": [motivo.codigo]}
        )
        razones.append(
            Razon(
                icono_del_motivo(motivo.codigo),
                motivo.texto,
                textos.por_que_no(motivo.codigo),
                cuantas,
                _url("/oportunidades", pares),
            )
        )
    return PorQueNo(cuenta.total, _url("/oportunidades", {"resultado": EN_CONTRA}), tuple(razones))


# --- Una sola: el Detalle --------------------------------------------------------------------


@dataclass(frozen=True)
class Explicacion:
    """Un motivo de la oferta: qué quiere decir, dónde se ajusta y, si le falta historial, cuánto
    lleva."""

    motivo: Codigo
    icono: str
    por_que: str
    ajuste: tuple[str, str] | None
    avance: AvanceDelHistorial | None


def explicaciones(d: DetalleEvaluacion, entrada: Mapping[str, Any] | None) -> list[Explicacion]:
    """Los motivos de la oferta en su orden (REQ §3.2.3): el primero es el principal."""
    avance = avance_del_historial(entrada, d)
    return [
        Explicacion(
            m,
            icono_del_motivo(m.codigo),
            textos.por_que_no(m.codigo),
            _precio_local(d, m) or _AJUSTES.get(m.codigo),
            avance if m.codigo == Motivo.SIN_HISTORIAL_SUFICIENTE.value else None,
        )
        for m in d.motivos
    ]


def _precio_local(d: DetalleEvaluacion, motivo: Codigo) -> tuple[str, str] | None:
    """Poner en cuánto se vende cerca, si eso es lo que le falta a la oferta (DEC-374)."""
    if d.id_producto is None:
        return None
    ruta = f"/articulos/{d.id_producto}/venta-local"
    if motivo.codigo == Motivo.SIN_REFERENCIA_DE_USADOS.value:
        return ruta, "Poner anuncios locales"
    causas = {x.codigo for c in d.canales for x in c.causas}
    falta = CausaCanalCerrado.SIN_PRECIO_LOCAL.value in causas
    if motivo.codigo == Motivo.SIN_CANAL_DISPONIBLE.value and falta:
        return ruta, "Poner en cuánto se vende cerca"
    return None


def en_concreto(d: DetalleEvaluacion) -> str | None:
    """Lo que pasó con esta oferta, con sus cifras: sigue al motivo principal en la frase de
    arriba. Sin cifras que lo digan, lo que quiere decir el motivo."""
    if d.motivo_principal is None:
        return None
    codigo = d.motivo_principal.codigo
    frase = None
    if codigo == Motivo.SIN_CANAL_DISPONIBLE.value:
        frase = _causas(d)
    elif codigo == Motivo.MARGEN_NEGATIVO.value:
        frase = _perdidas(d)
    elif codigo in (Motivo.MERCADO_YA_BARATO.value, Motivo.SOLO_REFERENCIA.value):
        frase = _contra_lo_habitual(d)
    return frase or textos.por_que_no(codigo)


def _causas(d: DetalleEvaluacion) -> str | None:
    """``Amazon: sin precio de venta. Venta local: sin precio local``."""
    por_canal = []
    for c in d.canales:
        causas = [x.texto.replace(" en Amazon", "") for x in c.causas]
        if causas:
            juntas = ", ".join(x[:1].lower() + x[1:] for x in causas)
            por_canal.append(f"{c.canal.texto}: {juntas}")
    return ". ".join(por_canal) or None


def _perdidas(d: DetalleEvaluacion) -> str | None:
    """``Amazon: pierdes $34.34 por unidad. Venta local: pierdes $32.78 por unidad``."""
    return (
        ". ".join(
            f"{c.canal.texto}: pierdes {Monto.de(abs(c.margen_ajustado.valor)).texto} por unidad"
            for c in d.canales
            if c.margen_ajustado is not None and c.margen_ajustado.valor < 0
        )
        or None
    )


def _contra_lo_habitual(d: DetalleEvaluacion) -> str | None:
    """``Precio habitual $63.90 y hoy $61.00: solo 4.5 % abajo de verdad``."""
    habitual = d.referencias.precio_habitual if d.referencias is not None else None
    if habitual is None or d.precio is None or d.descuento_real is None:
        return None
    real = d.descuento_real
    if abs(real.valor) < Decimal("0.05"):  # a un decimal, 0.0 %
        cierre = "cuesta lo de siempre"
    elif real.valor > 0:
        cierre = f"solo {real.texto} abajo de verdad"
    else:
        cierre = f"{Porcentaje.de(-real.valor).texto} más caro que de costumbre"
    return f"Precio habitual {habitual.texto} y hoy {d.precio.texto}: {cierre}"
