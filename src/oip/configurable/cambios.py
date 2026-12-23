"""Qué cambió entre dos configuraciones, en las palabras del catálogo (CMP-90; DEC-361).

``comparar`` recorre las dos completas: un valor del catálogo sale con su nombre y su unidad; un
renglón, un nombre o una sección que se agregó o se quitó, por su nombre; y lo que solo cambia por
archivo, con el nombre de ``_POR_ARCHIVO`` o, si no está ahí, con la ruta del parámetro. El chat de
Telegram y el equipo autorizado nunca salen con su valor (DEC-211).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from oip.configurable.catalogo import (
    Campo,
    Coleccion,
    Ruta,
    Seccion,
    Tipo,
    clave_de,
    secciones,
    valor_en,
)
from oip.configurable.edicion import leido
from oip.configuracion import Configuracion, datos_de_configuracion
from oip.lectura import textos

__all__ = ["Cambio", "comparar", "rutas_distintas"]

_NO_CUENTAN = frozenset({"version", "schemaVersion"})
_SIN_VALOR = frozenset({"alerts.telegram.chat_id", "acquisition.authorized_host"})
#: Arriba del último peso se cotiza: cambia junto con el peso y no se cuenta aparte.
_DERIVADOS = frozenset({"shipping.quote_above_kg"})
_NOMBRES_A_LA_VISTA = 3
_FECHA = Campo((), "", Tipo.FECHA)
#: Cómo se llama lo que solo cambia por archivo. ``*`` es un comercio, una categoría o una regla.
_POR_ARCHIVO = {
    "acquisition.amazon.source.via": "Amazon: de dónde sale su ficha",
    "acquisition.authorized_host": "Equipo autorizado para consultar",
    "acquisition.discovery.homedepot.source": "Home Depot: quién descubre las ofertas",
    "acquisition.phase": "Fase de la consulta",
    "acquisition.phase1.daily_cap": "Tope diario por comercio",
    "acquisition.phase1.hours": "Horario de la consulta",
    "acquisition.rate.per_minute": "Consultas por minuto",
    "acquisition.tracking.sources.homedepot.via": "Home Depot: de dónde salen las lecturas",
    "alerts.telegram.chat_id": "Chat de Telegram",
    "categories.*.commission.min_per_unit": "*: comisión mínima por pieza",
    "categories.*.commission.type": "*: cómo cobra Amazon",
    "general.rn_versions.*": "Versión de la regla *",
    "retailers.*.access_mode": "*: cómo se consulta",
    "retailers.*.active": "*: encendido",
    "retailers.*.domains": "*: dominios",
    "retailers.*.stealth": "*: modo oculto",
    "retailers.*.terms_reviewed_on": "*: términos revisados",
}
_PALABRAS = {
    "api": "Servicio de terceros",
    "browser": "Navegador",
    "external": "La tarea de Chrome",
    "flat": "Una sola tasa",
    "http": "Consulta directa",
    "keepa": "Keepa",
    "serpapi": "SerpApi",
    "tiers": "Por tramos",
    "total_threshold": "Según el total",
}


@dataclass(frozen=True, slots=True)
class Cambio:
    """Un valor distinto: de qué sección es (vacía si solo cambia por archivo), su nombre y cómo
    se lee antes y después."""

    seccion: str
    clave: str
    nombre: str
    antes: str
    despues: str


def _hojas(valor: Any, ruta: Ruta = ()) -> Iterator[tuple[Ruta, Any]]:
    if isinstance(valor, Mapping):
        for clave, dentro in valor.items():
            yield from _hojas(dentro, (*ruta, clave))
    elif isinstance(valor, list) and valor and isinstance(valor[0], Mapping):
        for i, dentro in enumerate(valor):
            yield from _hojas(dentro, (*ruta, i))
    else:
        yield ruta, valor


def _distintas(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[Ruta]:
    """Las rutas cuyo valor cambia, en orden; un opcional ausente es igual a uno en nulo."""
    antes, despues = dict(_hojas(a)), dict(_hojas(b))
    return [
        ruta
        for ruta in dict.fromkeys((*despues, *antes))
        if antes.get(ruta) != despues.get(ruta) and clave_de(ruta) not in _NO_CUENTAN
    ]


def rutas_distintas(antes: Configuracion, despues: Configuracion) -> frozenset[str]:
    """Las rutas de los parámetros que cambian entre las dos."""
    rutas = _distintas(datos_de_configuracion(antes), datos_de_configuracion(despues))
    return frozenset(clave_de(ruta) for ruta in rutas)


def _en_palabras(verbo: str, nombres: Sequence[str]) -> str:
    resto = len(nombres) - _NOMBRES_A_LA_VISTA
    visibles = ", ".join(nombres[:_NOMBRES_A_LA_VISTA])
    return f"{verbo} {visibles}" + (f" y {resto} más" if resto > 0 else "")


def _de_lista(campo: Campo, antes: Any, despues: Any) -> tuple[str, str]:
    """En una lista importa qué entró y qué salió, no los nombres que siguen iguales."""
    a, b = ([leido(campo, [v]) for v in lista or []] for lista in (antes, despues))
    entraron = [v for v in b if v not in a]
    salieron = [v for v in a if v not in b]
    partes = [
        _en_palabras(verbo, nombres)
        for verbo, nombres in (("se agregó", entraron), ("se quitó", salieron))
        if nombres
    ]
    de = f"{len(a):,} en la lista" if a else "Ninguno"
    return de, f"{len(b):,}: " + "; ".join(partes or ["otro orden"])


def _de_campo(campo: Campo, antes: Any, despues: Any) -> tuple[str, str]:
    if campo.tipo in (Tipo.LISTA, Tipo.PRODUCTOS):
        return _de_lista(campo, antes, despues)
    return leido(campo, antes), leido(campo, despues)


def _crudo(ruta: Ruta, datos: Mapping[str, Any]) -> str:
    valor = valor_en(datos, ruta)
    if valor is None:
        return "Sin dato"
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, list):
        return ", ".join(str(v) for v in valor) or "Ninguno"
    if isinstance(valor, date):
        return leido(_FECHA, valor)
    return _PALABRAS.get(str(valor), str(valor))


def _crudos(ruta: Ruta, a: Mapping[str, Any], b: Mapping[str, Any]) -> tuple[str, str]:
    antes, despues = _crudo(ruta, a), _crudo(ruta, b)
    if clave_de(ruta) not in _SIN_VALOR:
        return antes, despues
    return (
        "El anterior" if valor_en(a, ruta) is not None else antes,
        "Uno nuevo (no se muestra)" if valor_en(b, ruta) is not None else despues,
    )


def _de_archivo(ruta: Ruta) -> str:
    """El nombre de un parámetro que no tiene campo en las pantallas."""
    clave = clave_de(ruta)
    if clave in _POR_ARCHIVO:
        return _POR_ARCHIVO[clave]
    for i, parte in enumerate(ruta):
        nombre = _POR_ARCHIVO.get(clave_de((*ruta[:i], "*", *ruta[i + 1 :])))
        if nombre is not None:
            de_quien = textos.comercio(str(parte))
            return nombre.replace("*", textos.etiqueta(de_quien))
    return clave


def _renglones(
    seccion: str, c: Coleccion, a: Mapping[str, Any], b: Mapping[str, Any]
) -> Iterator[tuple[Ruta, Cambio]]:
    antes, despues = (valor_en(d, c.ruta) or {} for d in (a, b))
    for clave in dict.fromkeys((*antes, *despues)):
        if (clave in antes) != (clave in despues):
            ruta = (*c.ruta, clave)
            textos = ("En la lista", "Se quitó") if clave in antes else ("No estaba", "Se agregó")
            yield ruta, Cambio(seccion, clave_de(ruta), f"{c.encabezado} {clave}", *textos)


def comparar(antes: Configuracion, despues: Configuracion) -> tuple[Cambio, ...]:
    """Los cambios de ``antes`` a ``despues``, en el orden de las pantallas."""
    a, b = datos_de_configuracion(antes), datos_de_configuracion(despues)
    pendientes = _distintas(a, b)

    def tomar(ruta: Ruta) -> bool:
        """Quita de lo pendiente lo que cuelga de ``ruta``; falso si no había nada."""
        resto = [r for r in pendientes if r[: len(ruta)] != ruta]
        habia = len(resto) < len(pendientes)
        pendientes[:] = resto
        return habia

    def completa(s: Seccion, *textos: str) -> list[Cambio]:
        """Una sección que solo tiene una de las dos va en un renglón, con todo lo suyo."""
        piezas = [p.ruta for p in (*s.campos(), *s.colecciones())]
        raices = dict.fromkeys(r[:1] for r in piezas if (r[0] in a) != (r[0] in b))
        tomadas = [tomar(ruta) for ruta in (*piezas, *raices)]
        return [Cambio(s.slug, str(piezas[0][0]), s.titulo, *textos)] if any(tomadas) else []

    cambios: list[Cambio] = []
    if not pendientes:
        return ()
    anteriores = {s.slug: s for s in secciones(antes)}
    for s in secciones(despues):
        anterior = anteriores.pop(s.slug, None)
        if anterior is None:
            cambios += completa(s, "No estaba", "Se agregó")
            continue
        for coleccion in s.colecciones():
            cambios += [c for ruta, c in _renglones(s.slug, coleccion, a, b) if tomar(ruta)]
        # Un renglón que ya no está solo aparece en la sección de antes.
        campos = dict.fromkeys((*s.campos(), *anterior.campos()))
        cambios += [
            Cambio(
                s.slug,
                campo.clave,
                campo.nombre,
                *_de_campo(campo, valor_en(a, campo.ruta), valor_en(b, campo.ruta)),
            )
            for campo in campos
            if tomar(campo.ruta)
        ]
    for s in anteriores.values():
        cambios += completa(s, "Estaba", "Se quitó")
    cambios += [
        Cambio("", clave_de(ruta), _de_archivo(ruta), *_crudos(ruta, a, b))
        for ruta in pendientes
        if clave_de(ruta) not in _DERIVADOS
    ]
    return tuple(cambios)
