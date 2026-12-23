"""Los cambios de configuración que Jesús hace en el tablero (CMP-93; CTR-36; DEC-361, DEC-362).

TAB-32 ``config_change`` (``tablas``, su propio ``MetaData``, creada por MIG-0013) y la interfaz
``RepositorioCambios`` con dos implementaciones que pasan la misma batería:
``RepositorioCambiosMemoria`` (pruebas y desarrollo) y ``RepositorioCambiosPostgres``.
"""

from oip.persistencia.configurable.memoria import RepositorioCambiosMemoria
from oip.persistencia.configurable.postgres import (
    ARCHIVO_SECRETO_CONFIG,
    VARIABLE_URL_CONFIG,
    RepositorioCambiosPostgres,
    crear_motor_config,
)
from oip.persistencia.configurable.protocolo import (
    ORIGEN_TABLERO,
    Avance,
    BaseCambiada,
    Cambio,
    CambioNuevo,
    NoSePuedeGuardar,
    OfertaVigente,
    RepositorioCambios,
    VersionGuardada,
    nombre_de_version,
)
from oip.persistencia.configurable.tablas import MAX_NOTA, TipoCambio

__all__ = [
    "ARCHIVO_SECRETO_CONFIG",
    "MAX_NOTA",
    "ORIGEN_TABLERO",
    "VARIABLE_URL_CONFIG",
    "Avance",
    "BaseCambiada",
    "Cambio",
    "CambioNuevo",
    "NoSePuedeGuardar",
    "OfertaVigente",
    "RepositorioCambios",
    "RepositorioCambiosMemoria",
    "RepositorioCambiosPostgres",
    "TipoCambio",
    "VersionGuardada",
    "crear_motor_config",
    "nombre_de_version",
]
