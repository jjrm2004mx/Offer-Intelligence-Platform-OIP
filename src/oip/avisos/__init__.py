"""Avisos por Telegram (parte C): decisión del aviso (CMP-49). Puro, sin reloj ni I/O."""

from oip.avisos.decision import (
    AvisoPrevio,
    ClaveAviso,
    DecisionAviso,
    OportunidadParaAviso,
    SucursalAviso,
    TipoDecision,
    decidir_aviso,
)

__all__ = [
    "AvisoPrevio",
    "ClaveAviso",
    "DecisionAviso",
    "OportunidadParaAviso",
    "SucursalAviso",
    "TipoDecision",
    "decidir_aviso",
]
