"""El filtro previo de lo descubierto (A7; DEC-355): qué vale la pena seguir.

Lo usan la recepción de una página (``oip.ingesta.descubrimientos``) y la vista previa de
Configuración, que cuenta cuántos descubiertos pasarían con otros valores.
"""

from __future__ import annotations

from decimal import Decimal

from oip.catalogos import Categoria
from oip.configuracion import Configuracion

__all__ = ["cumple_filtro_previo"]


def cumple_filtro_previo(
    cfg: Configuracion, comercio: str, categoria: Categoria | str | None, anunciado: Decimal
) -> bool:
    """``category`` acordada para ese comercio y descuento anunciado ≥ el mínimo de PAR-17."""
    if cfg.acquisition is None or categoria is None:
        return False
    descubrimiento = cfg.acquisition.discovery.get(comercio)
    if descubrimiento is None or categoria not in descubrimiento.categories:
        return False
    return anunciado >= descubrimiento.prefilter_min_discount_pct
