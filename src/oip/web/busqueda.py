"""Enlaces de búsqueda de un artículo en Google y en Amazon (DEC-357), solo de pantalla.

Son enlaces que abre la persona en su navegador: OIP no consulta nada (DEC-173, DEC-194). Se
arman con el código de barras (sin los ceros de relleno del GTIN-14) y con el nombre del
artículo (marca y modelo, o el título de la oferta, DEC-342). El dominio de Amazon sale de la
configuración versionada (PAR-02, el comercio con ``amazon_listing``), nunca del código: sin él
no hay búsqueda en Amazon.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus

__all__ = ["Busqueda", "atajos", "busquedas", "dominio_amazon", "marca_y_modelo", "upc"]

_GOOGLE = "https://www.google.com/search?q="
_LARGO_UPC = 12


@dataclass(frozen=True, slots=True)
class Busqueda:
    """Un enlace de búsqueda: dónde busca (``Google``, ``Amazon``), por qué dato y su URL."""

    sitio: str
    por: str
    href: str


def upc(gtin: str | None) -> str | None:
    """El código de barras para buscar: un GTIN de solo dígitos sin los ceros de relleno, hasta
    12 dígitos (``00037103405333`` → ``037103405333``). Otro valor: ``None``."""
    if gtin is None:
        return None
    valor = gtin.strip()
    if not valor or not valor.isascii() or not valor.isdigit():
        return None
    while len(valor) > _LARGO_UPC and valor.startswith("0"):
        valor = valor[1:]
    return valor


def marca_y_modelo(valor: str, nombre: str | None = None) -> str:
    """El identificador ``marca|modelo`` legible: ``husky|h310mts`` → ``Husky · H310MTS``.

    Si el nombre del artículo es la marca y el modelo, se toman de ahí con sus mayúsculas.
    """
    marca, separador, modelo = valor.partition("|")
    if not separador:
        return valor
    if nombre is not None and nombre.casefold() == f"{marca} {modelo}".casefold():
        return f"{nombre[: len(marca)]} · {nombre[len(marca) + 1 :]}"
    return f"{marca[:1].upper()}{marca[1:]} · {modelo.upper()}"


def dominio_amazon(comercios: Iterable[Any]) -> str | None:
    """El primer dominio del comercio con ficha de Amazon (``amazon_listing``) de PAR-02."""
    return next((c.domains[0] for c in comercios if c.amazon_listing and c.domains), None)


def _amazon(dominio: str | None) -> str | None:
    """La búsqueda en el dominio de Amazon que da la configuración."""
    if not dominio:
        return None
    return f"https://www.{dominio.strip().lower().removeprefix('www.')}/s?k="


def busquedas(
    gtin: str | None, nombre: str | None, dominio_amazon: str | None
) -> tuple[Busqueda, ...]:
    """Google y Amazon por código de barras (si hay) y por nombre (si hay)."""
    codigo = upc(gtin)
    texto = (nombre or "").strip()
    amazon = _amazon(dominio_amazon)
    resultado: list[Busqueda] = []
    for por, dato in (("código", codigo), ("modelo", texto)):
        if not dato:
            continue
        resultado.append(Busqueda("Google", por, _GOOGLE + quote_plus(dato)))
        if amazon is not None:
            resultado.append(Busqueda("Amazon", por, amazon + quote_plus(dato)))
    return tuple(resultado)


def atajos(
    gtin: str | None, nombre: str | None, dominio_amazon: str | None
) -> tuple[Busqueda, ...]:
    """Los atajos de las listas (DEC-390): Google y Amazon por código de barras; sin código, por
    nombre."""
    return busquedas(gtin, None if upc(gtin) else nombre, dominio_amazon)
