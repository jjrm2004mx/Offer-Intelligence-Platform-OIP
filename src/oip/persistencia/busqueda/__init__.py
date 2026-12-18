"""Persistencia de la parte D (CMP-77; CTR-30, CTR-31; d-busqueda-articulo design.md §5).

TAB-30 ``client_search`` y TAB-31 ``client_search_option`` (``tablas``, su propio
``MetaData``, creadas por MIG-0011) y la interfaz ``RepositorioBusqueda`` con dos
implementaciones que pasan la misma batería: ``RepositorioBusquedaMemoria`` (pruebas y
desarrollo) y ``RepositorioBusquedaPostgres``. Las usan el servicio de búsqueda (CMP-75, en el
``tick`` de ``oip-ingesta``), ``oip-avisos`` (🔎 y 🛑) y el CLI (``oip solicitud``).
"""

from oip.persistencia.busqueda.memoria import RepositorioBusquedaMemoria
from oip.persistencia.busqueda.postgres import RepositorioBusquedaPostgres
from oip.persistencia.busqueda.protocolo import (
    ALIAS_OCULTO,
    AvisoBusqueda,
    Busqueda,
    OpcionGuardada,
    RepositorioBusqueda,
    SolicitudGuardada,
    TipoAvisoBusqueda,
)
from oip.persistencia.busqueda.tablas import EstadoBusqueda, GrupoGuardado

__all__ = [
    "ALIAS_OCULTO",
    "AvisoBusqueda",
    "Busqueda",
    "EstadoBusqueda",
    "GrupoGuardado",
    "OpcionGuardada",
    "RepositorioBusqueda",
    "RepositorioBusquedaMemoria",
    "RepositorioBusquedaPostgres",
    "SolicitudGuardada",
    "TipoAvisoBusqueda",
]
