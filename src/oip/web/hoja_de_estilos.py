"""La URL de la hoja de estilos con su huella (DEC-357): tras un despliegue el navegador pide la
nueva en lugar de usar la de su caché. ``StaticFiles`` ignora el parámetro ``v``."""

from __future__ import annotations

import hashlib
from pathlib import Path

__all__ = ["HOJA_DE_ESTILOS"]

_CSS = Path(__file__).parent / "estaticos" / "oip.css"
HOJA_DE_ESTILOS = f"/estaticos/oip.css?v={hashlib.sha256(_CSS.read_bytes()).hexdigest()[:12]}"
