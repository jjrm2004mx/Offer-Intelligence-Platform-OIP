"""Compras y ventas que Jesús registra en el tablero (CMP-102; CTR-38; DEC-370; MIG-0016)."""

from oip.persistencia.compras.repositorio import (
    CompraNueva,
    NoAlcanzan,
    NoEsta,
    NoSePuedeRegistrar,
    RepositorioCompras,
    RepositorioComprasMemoria,
    RepositorioComprasPostgres,
    TieneVentas,
    VentaNueva,
)

__all__ = [
    "CompraNueva",
    "NoAlcanzan",
    "NoEsta",
    "NoSePuedeRegistrar",
    "RepositorioCompras",
    "RepositorioComprasMemoria",
    "RepositorioComprasPostgres",
    "TieneVentas",
    "VentaNueva",
]
