"""Reglas de la parte A en el Core: consulta responsable (RN-010 v3; REQ-2026-0001 v2.11 §3.1).

Funciones **puras** (design.md §2, CMP-60 a CMP-63): los instantes llegan como parámetros, con
zona; sin reloj, sin I/O y sin red. El Core no consulta comercios (DEC-173, DEC-194): estas
reglas deciden qué pedir al Worker, cuándo pausar un comercio y cuándo reintentar.

- ``pausas``: pausa por bloqueo escalonada (A2, A3; S-19, S-20; DEC-349 punto 2).
- ``reintentos``: reintentos de un error temporal a 1, 5 y 15 min (A4).
- ``cache``: caché de 6 h, 1 h para un cliente y nunca para la re-consulta (A5).
- ``planificador``: trabajos nuevos, prioridad, tope diario y horario de la fase 1.
"""

from oip.adquisicion.cache import Proposito, proposito_de, vigente
from oip.adquisicion.pausas import (
    Consulta,
    DecisionPausa,
    MotivoPausa,
    Pausa,
    autorizar,
    contar_bloqueo,
    en_pausa,
    revisar_bloqueo,
)
from oip.adquisicion.planificador import (
    PRIORIDAD,
    Catalogo,
    ProductoConfirmado,
    PublicacionSeguida,
    Trabajo,
    TrabajoNuevo,
    consultas_del_dia,
    dentro_de_horario,
    elegir,
    planificar,
    puede_consultar,
)
from oip.adquisicion.reintentos import SiguienteIntento, siguiente_intento
from oip.adquisicion.tipos import EstadoTrabajo, Resultado, TipoTrabajo

__all__ = [
    "PRIORIDAD",
    "Catalogo",
    "Consulta",
    "DecisionPausa",
    "EstadoTrabajo",
    "MotivoPausa",
    "Pausa",
    "ProductoConfirmado",
    "Proposito",
    "PublicacionSeguida",
    "Resultado",
    "SiguienteIntento",
    "TipoTrabajo",
    "Trabajo",
    "TrabajoNuevo",
    "autorizar",
    "consultas_del_dia",
    "contar_bloqueo",
    "dentro_de_horario",
    "elegir",
    "en_pausa",
    "planificar",
    "proposito_de",
    "puede_consultar",
    "revisar_bloqueo",
    "siguiente_intento",
    "vigente",
]
