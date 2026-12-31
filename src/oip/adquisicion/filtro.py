"""El filtro previo de lo descubierto (A7; DEC-355, DEC-382): qué vale la pena seguir.

Deciden el descuento anunciado y el precio por pieza (DEC-384), sea cual sea la categoría.
Lo usan la recepción de una página
(``oip.ingesta.descubrimientos``), el seguimiento, la lista Descubiertos y la vista previa de
Configuración: siempre con el mínimo de la configuración activa.
"""

from __future__ import annotations

from decimal import Decimal

from oip.configuracion import Configuracion

__all__ = ["cumple_filtro_previo", "precio_en_rango"]


def precio_en_rango(cfg: Configuracion, comercio: str, precio: Decimal) -> bool:
    """El precio por pieza está entre el mínimo y el máximo del comercio, los que tenga."""
    if cfg.acquisition is None:
        return False
    propio = cfg.acquisition.discovery.get(comercio)
    if propio is None:
        return False
    return (propio.min_price is None or precio >= propio.min_price) and (
        propio.max_price is None or precio <= propio.max_price
    )


def cumple_filtro_previo(
    cfg: Configuracion, comercio: str, anunciado: Decimal, precio: Decimal
) -> bool:
    """Hay descuento anunciado, llega al mínimo del comercio y el precio actual está en su rango
    (PAR-17)."""
    if cfg.acquisition is None:
        return False
    descubrimiento = cfg.acquisition.discovery.get(comercio)
    if descubrimiento is None:
        return False
    if not precio_en_rango(cfg, comercio, precio):
        return False
    return anunciado > 0 and anunciado >= descubrimiento.prefilter_min_discount_pct
