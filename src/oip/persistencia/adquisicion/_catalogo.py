"""El catálogo que se sigue (CMP-63), armado con filas de la parte B (las dos implementaciones).

- **Publicaciones:** cada ``listing`` (por ``first_seen_at`` e ``id``) con el instante de su
  último ``price_observation`` (``None`` si no tiene). El planificador descarta las de un
  comercio de fichas (``amazon_listing``) y aplica el tope de 300.
- **Productos confirmados:** cada producto con al menos una observación de precio
  ``identification = confirmed`` (por ``id``), con el instante de su última ficha de Amazon
  (``amazon_listing_observation``; ``None`` si no tiene).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from oip.adquisicion.planificador import Catalogo, ProductoConfirmado, PublicacionSeguida
from oip.catalogos import Identificacion

__all__ = ["armar"]


def _maximo(destino: dict[UUID, dt.datetime], clave: UUID, instante: dt.datetime) -> None:
    anterior = destino.get(clave)
    if anterior is None or instante > anterior:
        destino[clave] = instante


def armar(
    publicaciones: Iterable[Mapping[str, Any]],
    precios: Iterable[Mapping[str, Any]],
    fichas: Iterable[Mapping[str, Any]],
) -> Catalogo:
    """``publicaciones``, ``precios`` y ``fichas`` ya filtradas a lo que existía a ``ahora``."""
    ultimo_precio: dict[UUID, dt.datetime] = {}
    confirmados: set[UUID] = set()
    for f in precios:
        _maximo(ultimo_precio, f["listing_id"], f["observed_at"])
        if f["identification"] == Identificacion.CONFIRMED.value:
            confirmados.add(f["product_id"])
    ultima_ficha: dict[UUID, dt.datetime] = {}
    for f in fichas:
        _maximo(ultima_ficha, f["product_id"], f["observed_at"])
    seguidas = tuple(
        PublicacionSeguida(
            comercio=f["retailer_code"],
            url=f["canonical_url"],
            ultimo_dato=ultimo_precio.get(f["id"]),
            sucursal=f["store_code"],
        )
        for f in sorted(publicaciones, key=lambda f: (f["first_seen_at"], str(f["id"])))
    )
    productos = tuple(
        ProductoConfirmado(str(p), ultima_ficha.get(p)) for p in sorted(confirmados, key=str)
    )
    return Catalogo(publicaciones=seguidas, productos=productos)
