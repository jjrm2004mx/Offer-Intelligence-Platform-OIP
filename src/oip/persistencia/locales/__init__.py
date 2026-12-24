"""Precios de venta local que Jesús pone en el tablero (CMP-106; CTR-39; DEC-374; MIG-0018)."""

from oip.persistencia.locales.repositorio import (
    AnuncioNuevo,
    EstimadoNuevo,
    NoEsta,
    NoSePuedeGuardar,
    Pendiente,
    RepositorioLocales,
    RepositorioLocalesMemoria,
    RepositorioLocalesPostgres,
    YaSeUso,
)

__all__ = [
    "AnuncioNuevo",
    "EstimadoNuevo",
    "NoEsta",
    "NoSePuedeGuardar",
    "Pendiente",
    "RepositorioLocales",
    "RepositorioLocalesMemoria",
    "RepositorioLocalesPostgres",
    "YaSeUso",
]
