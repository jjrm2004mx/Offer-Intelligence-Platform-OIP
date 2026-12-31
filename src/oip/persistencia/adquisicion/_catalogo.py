"""El catálogo que se sigue (CMP-63), armado con filas de la parte B (las dos implementaciones).

- **Publicaciones:** cada ``listing`` (por ``first_seen_at`` e ``id``) con el instante de su
  último ``price_observation`` (``None`` si no tiene). El planificador descarta las de un
  comercio de fichas (``amazon_listing``) y aplica el tope de 300.
  También la ``category`` de su producto y si tiene una oportunidad abierta a ``ahora`` (TAB-12
  a un instante, CMP-25), para el seguimiento por SerpApi (T77).
- **Descubiertos pendientes** (T77): los de TAB-29 con descuento anunciado, sin publicación y sin
  un ``TRACK`` ``HECHO`` de su URL. El mínimo lo aplica el servicio, con la configuración activa
  (DEC-382).
- **Productos confirmados:** cada producto con al menos una observación de precio
  ``identification = confirmed`` (por ``id``), con el instante de su última ficha de Amazon
  (``amazon_listing_observation``; ``None`` si no tiene).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Iterable, Mapping
from typing import Any
from uuid import UUID

from oip.adquisicion.planificador import (
    Catalogo,
    DatosFicha,
    DescubiertoPendiente,
    ProductoConfirmado,
    PublicacionSeguida,
)
from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo, descuento_anunciado
from oip.catalogos import Identificacion

__all__ = ["armar", "ficha", "pendientes"]


def pendientes(
    descubiertos: Iterable[Mapping[str, Any]], trabajos: Iterable[Mapping[str, Any]]
) -> tuple[DescubiertoPendiente, ...]:
    """Los descubiertos de TAB-29 con descuento anunciado, sin publicación y sin un
    ``TRACK`` ``HECHO`` (TAB-21) de su comercio y URL: uno por comercio y URL (la vista más
    reciente), por comercio y URL."""
    hechos = {
        (f["retailer"], f["target"])
        for f in trabajos
        if f["kind"] == TipoTrabajo.TRACK.value and f["state"] == EstadoTrabajo.HECHO.value
    }
    elegidos: dict[tuple[str, str], Mapping[str, Any]] = {}
    for f in descubiertos:
        clave = (f["retailer"], f["url"])
        if (
            f["price_was"] is None
            or f["price_was"] <= f["price_current"]
            or f["listing_id"] is not None
            or clave in hechos
        ):
            continue
        previo = elegidos.get(clave)
        if previo is None or f["last_seen_at"] > previo["last_seen_at"]:
            elegidos[clave] = f
    return tuple(
        DescubiertoPendiente(
            comercio=f["retailer"],
            url=f["url"],
            categoria=f["oip_category"],
            descuento=descuento_anunciado(f["price_was"], f["price_current"]),
            ahorro=f["price_was"] - f["price_current"],
            precio=f["price_current"],
            visto=f["last_seen_at"],
            pagina=f["category"],
        )
        for _, f in sorted(elegidos.items())
    )


def _maximo(destino: dict[UUID, dt.datetime], clave: UUID, instante: dt.datetime) -> None:
    anterior = destino.get(clave)
    if anterior is None or instante > anterior:
        destino[clave] = instante


def armar(
    publicaciones: Iterable[Mapping[str, Any]],
    precios: Iterable[Mapping[str, Any]],
    fichas: Iterable[Mapping[str, Any]],
    *,
    categorias: Mapping[UUID, str | None] | None = None,
    abiertas: Collection[UUID] = (),
    descubiertos: tuple[DescubiertoPendiente, ...] = (),
    paginas: Iterable[Mapping[str, Any]] = (),
    vueltas: Mapping[tuple[str, str], dt.datetime] | None = None,
) -> Catalogo:
    """``publicaciones``, ``precios`` y ``fichas`` ya filtradas a lo que existía a ``ahora``;
    ``categorias`` es la ``category`` de cada producto y ``abiertas``, las publicaciones con
    oportunidad abierta a ``ahora``. ``paginas``: las de TAB-28 que leyó la fuente externa."""
    categorias = categorias or {}
    externas: dict[tuple[str, str], dt.datetime] = {}
    for f in paginas:
        clave = (f["retailer"], f["oip_category"])
        externas[clave] = max(externas.get(clave, f["seen_at"]), f["seen_at"])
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
            categoria=categorias.get(f["product_id"]),
            oportunidad_abierta=f["id"] in abiertas,
        )
        for f in sorted(publicaciones, key=lambda f: (f["first_seen_at"], str(f["id"])))
    )
    productos = tuple(
        ProductoConfirmado(str(p), ultima_ficha.get(p)) for p in sorted(confirmados, key=str)
    )
    return Catalogo(
        publicaciones=seguidas,
        productos=productos,
        descubiertos=descubiertos,
        paginas_externas=externas,
        vueltas=vueltas or {},
    )


def ficha(
    producto: Mapping[str, Any],
    identificadores: Iterable[Mapping[str, Any]],
    publicaciones: Iterable[Mapping[str, Any]],
    precios: Iterable[Mapping[str, Any]],
    comercio: str,
    metodo: str,
) -> DatosFicha:
    """``datos_ficha`` de ``producto`` con sus ``product_identifier``, sus ``listing`` y sus
    ``price_observation`` (o su última de cada publicación, categoría y ``extraction_method``)."""
    propias = {f["id"]: f["canonical_url"] for f in publicaciones if f["retailer_code"] == comercio}
    # El desempate por texto da lo mismo en memoria y en PostgreSQL.
    orden = sorted(precios, key=lambda f: (f["observed_at"], str(f["listing_id"]), f["category"]))
    de_ficha = [f for f in orden if f["listing_id"] in propias]
    externas = [f for f in de_ficha if (f["extraction_method"] or "").startswith(metodo)]
    categoria = producto["category"]
    if categoria is None and orden:
        categoria = orden[-1]["category"]
    return DatosFicha(
        producto=str(producto["id"]),
        gtins=tuple(sorted(f["value"] for f in identificadores if f["kind"] == "gtin")),
        marca=producto["brand"],
        modelo=producto["model"],
        categoria=categoria,
        url=propias[de_ficha[-1]["listing_id"]] if de_ficha else None,
        ultima_externa=externas[-1]["observed_at"] if externas else None,
    )
