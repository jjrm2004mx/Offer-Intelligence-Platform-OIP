"""Modelos de lectura inmutables de la parte C (CMP-26; design.md CTR-08).

Lo que el tablero y la API muestran: filas, detalle, canal leído, cargas, rechazos, resumen y
página. Cada cifra viene ya envuelta (``Monto``, ``Porcentaje``, ``Codigo``, ``Momento`` de
``oip.lectura.formato``); ausente es ``None`` y la interfaz muestra ``—``. No leen la base, no
dan formato ni calculan reglas. Sin ``fastapi``, ``jinja2`` ni ``sqlalchemy``.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje

__all__ = [
    "CanalLeido",
    "DetalleCarga",
    "DetalleEvaluacion",
    "EvaluacionDeCarga",
    "FilaCarga",
    "FilaEvaluacion",
    "FilaRechazo",
    "FilaRevision",
    "ObservacionUsadaLeida",
    "Pagina",
    "ReferenciasLeidas",
    "Resumen",
    "VersionConfiguracionLeida",
]


@dataclass(frozen=True, slots=True)
class CanalLeido:
    """Un canal de una evaluación (TAB-11) tal como se guardó."""

    canal: Codigo
    estado: Codigo
    causas: tuple[Codigo, ...]
    precio_venta: Monto | None
    costo_venta: Monto | None
    margen_neto: Monto | None
    margen_ajustado: Monto | None
    margen_neto_pct: Porcentaje | None
    margen_ajustado_pct: Porcentaje | None
    rendimiento_mensual: Porcentaje | None
    devoluciones: Monto | None
    castigo: Monto | None
    ganancia_total: Monto | None
    unidades: int | None
    dias_para_recuperar: int | None
    nivel: Codigo | None
    nivel_calculado: Codigo | None
    marcas: tuple[Codigo, ...]
    elegido: bool


@dataclass(frozen=True, slots=True)
class FilaEvaluacion:
    """Una fila de la lista de evaluaciones (Oportunidades, Historial, Solo referencia)."""

    id: UUID
    producto: str
    comercio: Codigo
    sucursal: str | None
    precio: Monto | None
    descuento_real: Porcentaje | None
    resultado: Codigo
    nivel: Codigo | None
    canal_del_nivel: Codigo | None
    canal_elegido: Codigo | None
    amazon: CanalLeido | None
    local: CanalLeido | None
    calidad_precio: Codigo | None
    confianza: Codigo | None
    motivo_principal: Codigo | None
    marcas: tuple[Codigo, ...]
    ya_no_recomendada: bool
    observada: Momento | None
    evaluada: Momento
    enlace_comercio: str | None


@dataclass(frozen=True, slots=True)
class FilaRevision:
    """Una fila de la cola de revisión manual: una publicación cuya vigente es
    ``REVISION_MANUAL``."""

    id: UUID
    producto: str
    comercio: Codigo
    sucursal: str | None
    precio: Monto | None
    motivo_principal: Codigo | None
    motivos: tuple[Codigo, ...]
    marcas: tuple[Codigo, ...]
    nivel_calculado: Codigo | None
    canales_por_revisar: tuple[Codigo, ...]
    amazon: CanalLeido | None
    local: CanalLeido | None
    que_la_resolveria: str | None
    desde: Momento
    evaluada: Momento
    enlace_comercio: str | None


@dataclass(frozen=True, slots=True)
class ReferenciasLeidas:
    """Las referencias de precio de una evaluación (eje 1), sin redondear."""

    precio_habitual: Monto | None
    fuente_precio_habitual: str | None
    episodio_inicio: date | None
    episodio_valor_congelado: Monto | None
    precio_mercado_hoy: Monto | None
    msrp: Monto | None
    minimo_60_dias_amazon: Monto | None
    precio_venta_amazon: Monto | None
    valor_referencia_usados: Monto | None


@dataclass(frozen=True, slots=True)
class ObservacionUsadaLeida:
    id: UUID
    fecha: Momento


@dataclass(frozen=True, slots=True)
class VersionConfiguracionLeida:
    """Versión de la configuración de una evaluación: su id, versión, huella y fecha."""

    id: int
    version: str
    huella: str
    cargada: Momento


@dataclass(frozen=True, slots=True)
class DetalleEvaluacion:
    """Detalle "cómo se evaluó" (mapa §3). Un rechazo de validación solo trae el motivo, la
    carga y el renglón (DEC-250): lo demás queda en ``None`` o vacío."""

    id: UUID
    resultado: Codigo
    evaluada: Momento
    producto: str | None
    comercio: Codigo | None
    sucursal: str | None
    precio: Monto | None
    observada: Momento | None
    enlace_comercio: str | None
    nivel: Codigo | None
    canal_del_nivel: Codigo | None
    canal_elegido: Codigo | None
    calidad_precio: Codigo | None
    confianza: Codigo | None
    identificacion: Codigo | None
    en_una_frase: str | None
    motivo_principal: Codigo | None
    motivos: tuple[Codigo, ...]
    marcas: tuple[Codigo, ...]
    motivo_rechazo: Codigo | None
    que_significa: str | None
    descuento_anunciado: Porcentaje | None
    descuento_real: Porcentaje | None
    costo_compra: Monto | None
    referencias: ReferenciasLeidas | None
    canales: tuple[CanalLeido, ...]
    observaciones_usadas: tuple[ObservacionUsadaLeida, ...]
    configuracion: VersionConfiguracionLeida | None
    versiones_rn: tuple[tuple[str, int], ...]
    id_anterior: UUID | None
    id_siguiente: UUID | None
    referencias_cambiadas: tuple[Codigo, ...]
    ya_no_recomendada: bool
    id_carga: UUID | None
    renglon: int | None


@dataclass(frozen=True, slots=True)
class FilaCarga:
    """Una carga por archivo (``load_run``), sin el contenido de sus renglones."""

    id: UUID
    archivo: str
    huella: str
    formato: Codigo
    tipo_registro: Codigo | None
    inicio: Momento
    fin: Momento | None
    duracion_segundos: int | None
    cargados: int
    rechazados: int
    duplicados: int
    id_version_configuracion: int
    version_configuracion: str | None


@dataclass(frozen=True, slots=True)
class FilaRechazo:
    renglon: int
    tipo: Codigo | None
    motivo: Codigo
    campo: str | None
    que_significa: str


@dataclass(frozen=True, slots=True)
class EvaluacionDeCarga:
    """Una evaluación que produjo una carga, con su resultado."""

    id: UUID
    resultado: Codigo
    renglon: int | None
    evaluada: Momento


@dataclass(frozen=True, slots=True)
class DetalleCarga:
    carga: FilaCarga
    rechazados_por_motivo: tuple[tuple[Codigo, int], ...]
    rechazos: tuple[FilaRechazo, ...]
    evaluaciones: tuple[EvaluacionDeCarga, ...]


@dataclass(frozen=True, slots=True)
class Resumen:
    """El embudo de la pantalla Oportunidades."""

    cargados: int
    rechazados: int
    evaluadas: int
    abiertas: int
    ultimo_dato: Momento | None


@dataclass(frozen=True, slots=True)
class Pagina[T]:
    """Una página de filas a un instante fijo. ``siguiente`` es el cursor opaco de la página
    que sigue, o ``None`` en la última."""

    filas: tuple[T, ...]
    al: Momento
    siguiente: str | None
