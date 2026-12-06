"""Datos sintéticos de Artículos para probar la lectura de la parte C (T47).

Parte de ``lectura_datos.sembrar`` (B1, B2, B5, B7 y lo posterior a ``AL``) y agrega, con ids
fijos y URLs de ``example.com`` (ninguna prueba consulta un comercio):

- ``MINUSCULA``: un producto sin marca ni modelo, con título en minúsculas, una publicación y
  ninguna evaluación.
- Una segunda publicación de ``SIERRA`` en ``tienda-prueba-2`` (dos observaciones) y su ficha
  de Amazon (tres observaciones, la última posterior a ``AL``).
- Capturas de ``SIERRA`` y de demanda de ``tools``, con una de cada tipo posterior a ``AL``.

``DatosArticulos`` lleva la configuración con ``tienda-prueba`` y ``tienda-prueba-2`` (PAR-02):
es la que reciben las consultas para validar el filtro de comercio.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from uuid import UUID

import config_tienda_prueba as tienda
import lectura_datos as base
import test_t06_tester as t06
from lectura_datos import AL, CARGA_2, HORA, MIN, SIERRA
from oip.catalogos import Categoria, Identificacion, TipoRegistro
from oip.entradas.capturas import leer_captura
from oip.evaluacion.contexto import ObservacionRegistrada
from oip.persistencia.repositorios import (
    CapturaNueva,
    ObservacionNueva,
    Producto,
    Publicacion,
    Repositorio,
)

MINUSCULA = UUID(int=0x4701)
P_MINUSCULA, P_SIERRA_2, P_FICHA = (UUID(int=0x4711 + n) for n in range(3))
ZONA = "America/Tijuana"
URL_MINUSCULA = "https://tienda.example.com/p/t47-minuscula"
URL_SIERRA_2 = "https://otra.example.com/p/t47-sierra"
URL_FICHA = "https://tienda.example.com/dp/t47-ficha"


@dataclasses.dataclass(frozen=True, slots=True)
class DatosArticulos:
    repo: Repositorio
    config: object
    id_config: int
    al: dt.datetime


def _observar(
    repo,
    n: int,
    producto: UUID,
    publicacion: UUID,
    cuando: dt.datetime,
    *,
    comercio: str,
    sucursal: str | None,
    url: str,
    precio: str,
    titulo: str,
    marca: str | None,
    modelo: str | None,
    identificacion: Identificacion,
    nuevo: Producto | None = None,
    nueva: bool = False,
    **datos,
) -> UUID:
    observacion = t06._obs(
        cuando.isoformat(),
        retailerCode=comercio,
        storeCode=sucursal,
        productUrl=url,
        title=titulo,
        brand=marca,
        model=modelo,
        price={"current": precio, "currency": "USD"},
        **datos,
    )
    id_ = UUID(int=0x47000 + n)
    repo.guardar_observacion(
        ObservacionNueva(
            registrada=ObservacionRegistrada(observacion, id_, publicacion, producto),
            identificacion=identificacion,
            clave_idempotencia=f"t47|{id_.int}",
            origen="worker",
            recibida_en=t06.T0,
            producto=nuevo,
            publicacion=Publicacion(publicacion, producto, comercio, url, t06.T0, sucursal)
            if nueva
            else None,
        )
    )
    return id_


def _captura(repo, tipo: TipoRegistro, n: int, capturada: dt.datetime, **datos) -> None:
    captura = leer_captura(tipo, datos, zona=ZONA)
    guardada = repo.guardar_captura(
        CapturaNueva(
            id=UUID(int=0x47A00 + n),
            captura=captura,
            huella=f"{0x47A00 + n:064x}",
            id_carga=CARGA_2,
            capturada_en=capturada,
            id_producto=None if tipo is TipoRegistro.LOCAL_DEMAND else SIERRA,
        )
    )
    assert guardada


def sembrar_articulos(repo: Repositorio | None = None) -> DatosArticulos:
    """Guarda lo de ``lectura_datos.sembrar`` y lo de Artículos; ver el docstring del módulo."""
    sembrados = base.sembrar(repo)
    repo = sembrados.repo
    tp, tp2 = tienda.TIENDA_PRUEBA, tienda.TIENDA_PRUEBA_2

    _observar(
        repo,
        1,
        MINUSCULA,
        P_MINUSCULA,
        AL - 3 * HORA,
        comercio=tp,
        sucursal="tp-02",
        url=URL_MINUSCULA,
        precio="15.00",
        titulo="lijadora sin marca",
        marca=None,
        modelo=None,
        identificacion=Identificacion.UNCONFIRMED,
        nuevo=Producto(MINUSCULA, t06.T0, categoria=Categoria.TOOLS),
        nueva=True,
    )
    for n, cuando, precio, disponibilidad, nueva in (
        (2, AL - 30 * HORA, "35.00", {"state": "out_of_stock"}, True),
        (3, AL - HORA, "27.00", {"state": "limited_stock", "quantity": 1, "scope": "store"}, False),
    ):
        _observar(
            repo,
            n,
            SIERRA,
            P_SIERRA_2,
            cuando,
            comercio=tp2,
            sucursal="tp2-cv",
            url=URL_SIERRA_2,
            precio=precio,
            titulo="Sierra circular sintética",
            marca="MarcaT",
            modelo="T-38A",
            identificacion=Identificacion.CONFIRMED,
            nueva=nueva,
            availability=disponibilidad,
            isClearance=precio == "27.00",
        )
    for n, cuando, buy_box, ranking, vendedores in (
        (4, AL - 26 * HORA, "119.00", 12000, 4),
        (5, AL - 90 * MIN, "115.00", 11000, 5),
        (6, AL + HORA, "99.00", 10000, 6),
    ):
        _observar(
            repo,
            n,
            SIERRA,
            P_FICHA,
            cuando,
            comercio=tp,
            sucursal=None,
            url=URL_FICHA,
            precio="105.00",
            titulo="Sierra circular sintética",
            marca="MarcaT",
            modelo="T-38A",
            identificacion=Identificacion.CONFIRMED,
            nueva=n == 4,
            purchaseMode="envio",
            amazonListing={"buyBoxPrice": buy_box, "sellersNew": vendedores, "rankMain": ranking},
        )

    gtin = "0123456789012"
    _captura(
        repo,
        TipoRegistro.LOCAL_COMPARABLE,
        1,
        AL - 5 * HORA,
        gtin=gtin,
        condition="used",
        askingPrice="1500.00",
        currency="MXN",
        exchangeRate="17.3",
        city="tijuana",
        date="2026-11-10",
        sold=False,
    )
    _captura(
        repo,
        TipoRegistro.LOCAL_COMPARABLE,
        2,
        AL + HORA,
        gtin=gtin,
        condition="used",
        askingPrice="80.00",
        currency="USD",
        city="tijuana",
        date="2026-11-12",
        sold=True,
    )
    _captura(
        repo,
        TipoRegistro.LOCAL_ESTIMATE,
        3,
        AL - 5 * HORA,
        gtin=gtin,
        price="90.5",
        date="2026-11-01",
    )
    _captura(
        repo,
        TipoRegistro.MSRP,
        4,
        AL - 5 * HORA,
        gtin=gtin,
        value="149.00",
        source="fabricante",
        date="2026-10-01",
    )
    _captura(
        repo,
        TipoRegistro.LOCAL_DEMAND,
        5,
        AL - 6 * HORA,
        category="tools",
        level="medium",
        date="2026-11-01",
    )
    _captura(
        repo,
        TipoRegistro.LOCAL_DEMAND,
        6,
        AL + HORA,
        category="tools",
        level="high",
        date="2026-11-20",
    )
    return DatosArticulos(
        repo=repo,
        config=tienda.configuracion_con_sucursales_prueba(),
        id_config=sembrados.id_config,
        al=AL,
    )


__all__ = [
    "MINUSCULA",
    "P_FICHA",
    "P_MINUSCULA",
    "P_SIERRA_2",
    "DatosArticulos",
    "sembrar_articulos",
]
