"""Las URL de la hoja de estilos y de la isla de búsqueda con su huella (DEC-357, DEC-391): tras
un despliegue el navegador pide la nueva en lugar de usar la de su caché. ``StaticFiles`` ignora
el parámetro ``v``."""

from __future__ import annotations

import hashlib
from pathlib import Path

__all__ = ["BUSQUEDA_JS", "HOJA_DE_ESTILOS"]

_ESTATICOS = Path(__file__).parent / "estaticos"


def _con_huella(nombre: str) -> str:
    huella = hashlib.sha256((_ESTATICOS / nombre).read_bytes()).hexdigest()[:12]
    return f"/estaticos/{nombre}?v={huella}"


HOJA_DE_ESTILOS = _con_huella("oip.css")
BUSQUEDA_JS = _con_huella("busqueda.js")
