"""Arma ``estaticos/iconos.svg`` (una tira de iconos de 24 x 24) y su bloque de clases en
``oip.css`` a partir de la carpeta ``icons/`` del paquete de npm ``lucide-static`` (DEC-360).

    py -3 scripts/armar_iconos.py <carpeta de lucide-static>/icons

La tira se usa como máscara de CSS (``.icono``): el icono toma el color del texto y la página no
lleva ningún ``<svg>`` repetido ni nada que la CSP no permita. La posición de cada icono sale del
orden de ``ICONOS``: agrega los nuevos **al final** y sube ``VERSION``, que cambia la URL para que
el navegador no use la tira de su caché. Después actualiza la huella en ``VENDOR.md``.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

VERSION = 1
CELDA = 24
ESTATICOS = Path(__file__).resolve().parent.parent / "src" / "oip" / "web" / "estaticos"
INICIO, FIN = "/* iconos: inicio */", "/* iconos: fin */"

#: Nombre de la clase (``i-<nombre>``) -> icono de Lucide.
ICONOS: dict[str, str] = {
    # Menú
    "inicio": "house",
    "oportunidades": "zap",
    "articulos": "package",
    "viajes": "route",
    "tiendas": "store",
    "descubiertos": "badge-percent",
    "solicitudes": "user-search",
    "revision": "clipboard-check",
    "cargas": "file-up",
    "configuracion": "sliders-horizontal",
    "menu": "menu",
    "salir": "log-out",
    "sol": "sun",
    "luna": "moon",
    "monitor": "monitor",
    # Acciones
    "buscar": "search",
    "cerrar": "x",
    "filtro": "list-filter",
    "orden": "arrow-down-wide-narrow",
    "descargar": "download",
    "externo": "external-link",
    "derecha": "chevron-right",
    "izquierda": "chevron-left",
    "abajo": "chevron-down",
    "flecha": "arrow-right",
    "sube": "arrow-up",
    "baja": "arrow-down",
    "ambos": "arrow-up-down",
    "actualizar": "refresh-cw",
    "deshacer": "undo-2",
    "guardar": "save",
    "mas": "plus",
    "borrar": "trash-2",
    "editar": "pencil",
    "copiar": "copy",
    "ver": "eye",
    # Estados
    "listo": "check",
    "bien": "circle-check",
    "mal": "circle-x",
    "alerta": "triangle-alert",
    "atencion": "circle-alert",
    "info": "info",
    "ayuda": "circle-help",
    "candado": "lock",
    "espera": "hourglass",
    "prohibido": "ban",
    "estrella": "star",
    "idea": "lightbulb",
    "escudo": "shield-check",
    # Conceptos
    "reloj": "clock",
    "calendario": "calendar",
    "historial": "history",
    "lugar": "map-pin",
    "coche": "car",
    "telefono": "phone",
    "campana": "bell",
    "enviar": "send",
    "usuario": "user",
    "personas": "users",
    "dinero": "circle-dollar-sign",
    "monedas": "coins",
    "cartera": "wallet",
    "recibo": "receipt",
    "etiqueta": "tag",
    "porcentaje": "percent",
    "carrito": "shopping-cart",
    "balanza": "scale",
    "trato": "handshake",
    "banco": "landmark",
    "camion": "truck",
    "codigo": "barcode",
    "meta": "target",
    "medidor": "gauge",
    "tendencia": "trending-up",
    "tendencia-baja": "trending-down",
    "grafica": "chart-line",
    "barras": "chart-column",
    "capas": "layers",
    "cajas": "boxes",
    "lista": "list-checks",
    "actividad": "activity",
    "base": "database",
    "robot": "bot",
    # Categorías de producto
    "herramientas": "wrench",
    "lampara": "lamp",
    "cocina": "cooking-pot",
    "electronica": "headphones",
    "consola": "gamepad-2",
    "disco": "disc-3",
    "juguete": "toy-brick",
    "reloj-pulsera": "watch",
    "joya": "gem",
    "belleza": "sparkles",
}

_PERMITIDOS = {"path", "circle", "rect", "line", "polyline", "polygon", "ellipse"}


def _figuras(archivo: Path) -> str:
    raiz = ET.fromstring(archivo.read_text(encoding="utf-8"))  # noqa: S314 - paquete fijado
    salida = []
    for figura in raiz:
        nombre = figura.tag.rpartition("}")[2]
        if nombre not in _PERMITIDOS:
            raise SystemExit(f"{archivo.name}: figura no esperada <{nombre}>")
        atributos = "".join(f' {k}="{v}"' for k, v in figura.attrib.items())
        salida.append(f"<{nombre}{atributos}/>")
    return "".join(salida)


def main(carpeta: Path) -> None:
    celdas = [
        f'<g transform="translate({n * CELDA})">{_figuras(carpeta / f"{lucide}.svg")}</g>'
        for n, lucide in enumerate(ICONOS.values())
    ]
    ancho = CELDA * len(ICONOS)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{ancho}" height="{CELDA}" '
        f'viewBox="0 0 {ancho} {CELDA}" fill="none" stroke="#000" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">\n' + "\n".join(celdas) + "\n</svg>\n"
    )
    (ESTATICOS / "iconos.svg").write_text(svg, encoding="utf-8", newline="\n")

    css = ESTATICOS / "oip.css"
    clases = " ".join(f".i-{nombre}{{--n:{n}}}" for n, nombre in enumerate(ICONOS))
    renglones, renglon = [], ""
    for clase in clases.split(" "):
        if len(renglon) + len(clase) > 98:
            renglones.append(renglon.rstrip())
            renglon = ""
        renglon += clase + " "
    renglones.append(renglon.rstrip())
    bloque = (
        f'{INICIO}\nhtml {{ --tira: url("/estaticos/iconos.svg?v={VERSION}"); }}\n'
        + "\n".join(renglones)
        + f"\n{FIN}"
    )
    texto = css.read_text(encoding="utf-8")
    nuevo, veces = re.subn(
        re.escape(INICIO) + r".*?" + re.escape(FIN), lambda _: bloque, texto, flags=re.S
    )
    if veces != 1:
        raise SystemExit(f"oip.css: se esperaba un bloque {INICIO} … {FIN}")
    css.write_text(nuevo, encoding="utf-8", newline="\n")
    print(f"{len(ICONOS)} iconos: iconos.svg y oip.css")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))
