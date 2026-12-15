"""Persistencia de avisos y viajes (CMP-53; CTR-17, CTR-18; design.md §10).

TAB-13 a TAB-19 (``tablas``, su propio ``MetaData``, creadas por MIG-0007) y la interfaz
``RepositorioAvisos`` con dos implementaciones que pasan la misma batería:
``RepositorioAvisosMemoria`` (pruebas y desarrollo) y ``RepositorioAvisosPostgres``. Las usa el
servicio ``oip-avisos`` (CMP-54, T59); la lectura del tablero (T60) lee estas tablas como
``oip_lector``.
"""

from oip.persistencia.avisos.memoria import RepositorioAvisosMemoria
from oip.persistencia.avisos.postgres import RepositorioAvisosPostgres
from oip.persistencia.avisos.protocolo import (
    Aviso,
    AvisoDeTienda,
    Candado,
    CandadoOcupado,
    CandadoPerdido,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    RepositorioAvisos,
    TipoAvisoDeTienda,
    ViajeGuardado,
)

__all__ = [
    "Aviso",
    "AvisoDeTienda",
    "Candado",
    "CandadoOcupado",
    "CandadoPerdido",
    "ClaseAviso",
    "DecisionGuardada",
    "EstadoDeViajeGuardado",
    "Intento",
    "ReConsultaGuardada",
    "RepositorioAvisos",
    "RepositorioAvisosMemoria",
    "RepositorioAvisosPostgres",
    "TipoAvisoDeTienda",
    "ViajeGuardado",
]
