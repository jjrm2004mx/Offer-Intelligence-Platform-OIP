"""Ayudas de las pruebas de pantallas (DEC-360): el menú lateral y el botón de exportar."""

import html
import re

_ENLACE_MENU = re.compile(
    r'<a href="([^"]+)"( aria-current="page")? title="([^"]+)">'
    r'<i class="icono i-[a-z]+" aria-hidden="true"></i>([^<]+)</a>'
)
_EXPORTAR = re.compile(
    r'<a class="boton boton-mini" href="([^"]+)" title="Exportar [^"]+">'
    r'<i class="icono i-descargar icono-chico" aria-hidden="true"></i>'
    r'<span class="boton-texto">(Exportar [^<]+)</span></a>'
)


def menu(texto: str) -> list[tuple[str, str]]:
    """``(ruta, nombre)`` de cada enlace del menú, en orden."""
    navegacion = texto.split("<nav", 1)[1].split("</nav>", 1)[0]
    enlaces = _ENLACE_MENU.findall(navegacion)
    assert all(titulo == nombre for _, _, titulo, nombre in enlaces)
    return [(ruta, html.unescape(nombre)) for ruta, _, _, nombre in enlaces]


def activa(texto: str) -> str | None:
    """El nombre de la pantalla marcada en el menú; ``None`` si ninguna."""
    navegacion = texto.split("<nav", 1)[1].split("</nav>", 1)[0]
    marcadas = [n for _, actual, _, n in _ENLACE_MENU.findall(navegacion) if actual]
    assert len(marcadas) <= 1
    return html.unescape(marcadas[0]) if marcadas else None


def exportar(texto: str) -> tuple[str, str]:
    """``(href, texto)`` del único botón de exportar."""
    ((href, nombre),) = _EXPORTAR.findall(texto)
    return html.unescape(href), html.unescape(nombre)
