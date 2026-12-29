"""El filtro previo de lo descubierto (A7; DEC-355, DEC-382): qué vale la pena seguir.

Decide solo el descuento anunciado, sea cual sea la categoría. Lo usan la recepción de una página
(``oip.ingesta.descubrimientos``), el seguimiento, la lista Descubiertos y la vista previa de
Configuración: siempre con el mínimo de la configuración activa.
"""

from __future__ import annotations

from decimal import Decimal

from oip.configuracion import Configuracion

__all__ = ["cumple_filtro_previo"]


def cumple_filtro_previo(cfg: Configuracion, comercio: str, anunciado: Decimal) -> bool:
    """Hay descuento anunciado y llega al mínimo del comercio (PAR-17)."""
    if cfg.acquisition is None:
        return False
    descubrimiento = cfg.acquisition.discovery.get(comercio)
    if descubrimiento is None:
        return False
    return anunciado > 0 and anunciado >= descubrimiento.prefilter_min_discount_pct
