"""Enlaces de búsqueda de un artículo para Jesús (DEC-357): Google y Amazon por código de
barras y por marca y modelo.

Solo arma direcciones que Jesús abre en su navegador: el Core no consulta nada (DEC-173). El
dominio de Amazon sale de la configuración (el comercio con ``amazon_listing``), nunca del
código; sin él no hay búsquedas en Amazon.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote_plus

from oip.lectura.modelos import IdentificadorLeido

__all__ = [
    "Busqueda",
    "busqueda_rapida",
    "busquedas",
    "codigo_para_buscar",
    "marca_y_modelo",
]

_GOOGLE = "https://www.google.com/search?q="


@dataclass(frozen=True, slots=True)
class Busqueda:
    """Un enlace de búsqueda: dónde (``Google``, ``Amazon``), por qué dato y la dirección."""

    donde: str
    por: str
    href: str


def codigo_para_buscar(gtin: str) -> str:
    """El código de barras como se busca: el GTIN-14 guardado sin los ceros de relleno, hasta
    12 dígitos (UPC-A) o 13 (EAN-13). ``00037103405333`` → ``037103405333``."""
    codigo = gtin.strip()
    while len(codigo) > 12 and codigo.startswith("0"):
        codigo = codigo[1:]
    return codigo


def marca_y_modelo(valor: str, nombre: str | None = None) -> str:
    """La clave ``marca|modelo`` para leerla: ``Marca · Modelo``.

    La clave se guarda en minúsculas; si el nombre del artículo es la misma marca y modelo,
    se toman de ahí con sus mayúsculas (``husky|h310mts`` y ``Husky H310MTS`` →
    ``Husky · H310MTS``). Si no, la clave tal cual, con el separador legible."""
    marca, _, modelo = valor.partition("|")
    if nombre:
        palabras = nombre.split()
        cuantas = len(marca.split())
        if " ".join(nombre.casefold().split()) == f"{marca} {modelo}" and 0 < cuantas < len(
            palabras
        ):
            return f"{' '.join(palabras[:cuantas])} · {' '.join(palabras[cuantas:])}"
    return f"{marca} · {modelo}" if modelo else valor


def _amazon(dominio: str | None) -> str | None:
    if not dominio:
        return None
    host = dominio if dominio.startswith("www.") else f"www.{dominio}"
    return f"https://{host}/s?k="


def _por_modelo(nombre: str | None, identificadores: Iterable[IdentificadorLeido]) -> str | None:
    for i in identificadores:
        if i.clase.codigo == "brand_model":
            return marca_y_modelo(i.valor, nombre).replace(" · ", " ")
    return nombre.strip() if nombre and nombre.strip() else None


def _gtin(identificadores: Iterable[IdentificadorLeido]) -> str | None:
    for i in identificadores:
        if i.clase.codigo == "gtin" and i.valor.strip():
            return codigo_para_buscar(i.valor)
    return None


def busquedas(
    nombre: str | None,
    identificadores: Iterable[IdentificadorLeido],
    dominio_amazon: str | None,
) -> tuple[Busqueda, ...]:
    """Las búsquedas de un artículo, en orden: por código de barras (Google, Amazon) y por
    marca y modelo (Google, Amazon). Sin código de barras, solo las de marca y modelo (o del
    nombre); sin dominio de Amazon, solo las de Google."""
    identificadores = tuple(identificadores)
    amazon = _amazon(dominio_amazon)
    salida: list[Busqueda] = []
    for por, consulta in (
        ("código de barras", _gtin(identificadores)),
        ("marca y modelo", _por_modelo(nombre, identificadores)),
    ):
        if consulta is None:
            continue
        q = quote_plus(consulta)
        salida.append(Busqueda("Google", por, _GOOGLE + q))
        if amazon is not None:
            salida.append(Busqueda("Amazon", por, amazon + q))
    return tuple(salida)


def busqueda_rapida(
    nombre: str | None, identificadores: Iterable[IdentificadorLeido] = ()
) -> str | None:
    """El atajo "Buscar" de las listas: Google por código de barras si lo hay; si no, por
    marca y modelo o por el nombre."""
    identificadores = tuple(identificadores)
    consulta = _gtin(identificadores) or _por_modelo(nombre, identificadores)
    return None if consulta is None else _GOOGLE + quote_plus(consulta)
