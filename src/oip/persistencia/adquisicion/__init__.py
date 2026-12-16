"""Persistencia de la parte A (CMP-64; CTR-25, CTR-26; design.md §7).

TAB-21 a TAB-26 (``tablas``, su propio ``MetaData``, creadas por MIG-0009) y la interfaz
``RepositorioAdquisicion`` con dos implementaciones que pasan la misma batería:
``RepositorioAdquisicionMemoria`` (pruebas y desarrollo) y ``RepositorioAdquisicionPostgres``.
Las usan el servicio del planificador (CMP-66), ``oip-ingesta`` (CMP-65, T66) y ``oip-avisos``
(los avisos 🛑).
"""

from oip.persistencia.adquisicion.memoria import RepositorioAdquisicionMemoria
from oip.persistencia.adquisicion.postgres import RepositorioAdquisicionPostgres
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    Recibo,
    RepositorioAdquisicion,
)

__all__ = [
    "AvisoAdquisicion",
    "ClaseAvisoAdquisicion",
    "ConsultaRegistrada",
    "Latido",
    "Recibo",
    "RepositorioAdquisicion",
    "RepositorioAdquisicionMemoria",
    "RepositorioAdquisicionPostgres",
]
