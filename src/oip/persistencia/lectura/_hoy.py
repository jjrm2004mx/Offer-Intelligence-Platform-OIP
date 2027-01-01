"""El resumen de la pantalla Inicio (DEC-360; ``oip.lectura.modelos.Hoy``), compartido por los
adaptadores de memoria y de PostgreSQL, que solo cambian de dónde salen las filas, y las cuentas
que comparte con Oportunidades: las abiertas por nivel y las que no convienen por motivo.

No decide ni recalcula nada: cuenta las oportunidades abiertas por nivel, suma la ganancia total
**guardada** de su canal elegido y dice cuántas consultas de hoy lleva la fuente externa de cada
comercio con la misma cuenta que el planificador (``TRACK`` más ``REQUEST``; DEC-355, T75).
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from oip.adquisicion.pausas import Pausa, duracion_si_repite
from oip.adquisicion.planificador import costo_externo, sin_cupo_externo
from oip.adquisicion.tipos import TipoTrabajo
from oip.catalogos import Motivo, Nivel, Resultado
from oip.configuracion import Adquisicion, Configuracion
from oip.lectura.filtros import FiltroEvaluaciones
from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import (
    ConsultasDeHoy,
    Hoy,
    NoConvienen,
    PausaLeida,
    VersionConfiguracionLeida,
)
from oip.persistencia.adquisicion._filas import pausa_de_fila

__all__ = ["EN_CONTRA", "armar_hoy", "contar_motivos", "contar_niveles", "inicio_del_dia"]

Fila = Mapping[str, Any]

#: Los resultados de ``FiltroEvaluaciones.no_convienen()``.
EN_CONTRA = frozenset(map(Resultado, FiltroEvaluaciones.no_convienen().resultados))
_ORDEN_DE_MOTIVOS = {motivo.value: n for n, motivo in enumerate(Motivo)}


def inicio_del_dia(al: dt.datetime, cfg: Configuracion) -> dt.datetime:
    """El inicio del día de ``al`` en la zona de PAR-01."""
    local = al.astimezone(ZoneInfo(cfg.general.timezone))
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def contar_niveles(niveles: Iterable[str | None]) -> tuple[tuple[Codigo, int], ...]:
    """Cuántas oportunidades hay de cada nivel, de mayor a menor y con los que están en cero."""
    cuenta = dict.fromkeys((nivel.value for nivel in Nivel), 0)
    for nivel in niveles:
        if nivel in cuenta:
            cuenta[nivel] += 1
    return tuple((Codigo.de(Nivel(nivel)), n) for nivel, n in cuenta.items())


def contar_motivos(grupos: Iterable[tuple[str, Iterable[str], int]]) -> NoConvienen:
    """``grupos`` son ``(resultado, motivos, cuántas)`` de las vigentes de ``EN_CONTRA``. Con la
    misma cuenta van en el orden del catálogo (REQ §3.2.3) y las que no tienen motivo, al final."""
    total, cuenta = 0, Counter[str]()
    for resultado, motivos, cuantas in grupos:
        total += cuantas
        for codigo in tuple(motivos) or (resultado,):
            cuenta[codigo] += cuantas
    al_final = len(_ORDEN_DE_MOTIVOS)
    orden = sorted(cuenta.items(), key=lambda m: (-m[1], _ORDEN_DE_MOTIVOS.get(m[0], al_final)))
    return NoConvienen(total, tuple((Codigo.de(codigo), n) for codigo, n in orden))


def _consultas(
    trabajos: Iterable[Fila], cfg: Configuracion, agotados: Collection[str] = ()
) -> tuple[ConsultasDeHoy, ...]:
    if cfg.acquisition is None:
        return ()
    usadas: dict[str, int] = {}
    for t in trabajos:
        if t["extra"]:  # salen del mes, no del tope del día (DEC-389)
            continue
        comercio = t["retailer"]
        costo = costo_externo(TipoTrabajo(t["kind"]), t["query"], t["target"], comercio, cfg)
        usadas[comercio] = usadas.get(comercio, 0) + costo
    sin_cupo = sin_cupo_externo(agotados, cfg)
    return tuple(
        ConsultasDeHoy(
            Codigo.de_comercio(comercio),
            usadas.get(comercio, 0),
            externo.daily_cap,
            agotadas=comercio in sin_cupo,
        )
        for comercio, externo in sorted((cfg.acquisition.tracking.sources or {}).items())
        if cfg.retailers[comercio].active  # un comercio apagado no consulta nada
    )


def _activo(visto: dt.datetime | None, al: dt.datetime, cfg: Configuracion) -> bool:
    if visto is None or cfg.acquisition is None:
        return False
    return al - visto < dt.timedelta(minutes=cfg.acquisition.worker_silence_minutes)


def _pausa(
    p: Pausa, acq: Adquisicion, cfg: Configuracion, momento: Callable[[dt.datetime], Momento]
) -> PausaLeida:
    dura = duracion_si_repite(p, acq.phase, acq)
    comercio = cfg.retailers.get(p.comercio)
    return PausaLeida(
        comercio=Codigo.de_comercio(p.comercio),
        hasta=None if p.hasta is None else momento(p.hasta),
        inicio=momento(p.inicio),
        bloqueadas=p.bloqueadas,
        total=p.total,
        dias_de_racha=acq.block.escalation_days,
        si_repite_min=None if dura is None else int(dura.total_seconds()) // 60,
        activo=comercio is not None and bool(comercio.active),
    )


def armar_hoy(
    *,
    al: dt.datetime,
    cfg: Configuracion,
    momento: Callable[[dt.datetime], Momento],
    abiertas: Iterable[tuple[UUID, str | None, Decimal | None]],
    en_revision: int,
    descubiertos_hoy: int,
    ultima_pagina: dt.datetime | None,
    ultimo_dato: dt.datetime | None,
    worker_visto: dt.datetime | None,
    trabajos: Iterable[Fila],
    agotados: Collection[str],
    pausas: Iterable[Fila],
    configuracion: VersionConfiguracionLeida | None,
) -> Hoy:
    """``abiertas`` son ``(id, nivel del aviso, ganancia total del canal elegido)`` de cada
    oportunidad vigente; ``trabajos``, los de hoy de TAB-21; ``agotados``, los
    comercios que hoy ya no pudo consultar el Worker por falta de consultas (TAB-22;
    DEC-369); ``pausas``, las filas de TAB-23."""
    filas = list(abiertas)
    ganancias = [g for _, _, g in filas if g is not None]
    vigentes = sorted(
        (p for p in map(pausa_de_fila, pausas) if p.inicio <= al and p.vigente(al)),
        key=lambda p: (p.comercio, p.inicio),
    )
    return Hoy(
        abiertas=len(filas),
        por_nivel=contar_niveles(nivel for _, nivel, _ in filas),
        ganancia_posible=Monto.de(sum(ganancias, Decimal(0))) if ganancias else None,
        en_revision=en_revision,
        descubiertos_hoy=descubiertos_hoy,
        ultima_pagina=None if ultima_pagina is None else momento(ultima_pagina),
        ultimo_dato=None if ultimo_dato is None else momento(ultimo_dato),
        worker_visto=None if worker_visto is None else momento(worker_visto),
        worker_activo=_activo(worker_visto, al, cfg),
        consultas=_consultas(trabajos, cfg, agotados),
        # Sin la parte A en la configuración nadie consulta: no hay nada que reanudar.
        pausas=()
        if cfg.acquisition is None
        else tuple(_pausa(p, cfg.acquisition, cfg, momento) for p in vigentes),
        configuracion=configuracion,
    )
