"""Resultados reales de Jesús en el motor (CMP-48; RN-005 §4, RN-017 §4; S-26; design.md §11).

Funciones puras: los resultados llegan ya leídos de ``opportunity_outcome`` por quien llama;
sin reloj, sin I/O y sin red. Sin ``float``: la mediana usa aritmética entera.
"""

from collections.abc import Iterable

from oip.catalogos import DemandaLocal
from oip.configuracion import Registros
from oip.entradas.capturas import ResultadoReal

__all__ = ["dias_de_venta", "dias_por_unidad_recalibrados", "nivel_recalibrado"]


def dias_de_venta(resultado: ResultadoReal) -> int:
    """Días entre la compra y la venta (``sold_on`` − ``purchased_on``)."""
    if not isinstance(resultado, ResultadoReal):
        raise TypeError("se esperaba un ResultadoReal")
    return (resultado.sold_on - resultado.purchased_on).days


def dias_por_unidad_recalibrados(dias: Iterable[int], records: Registros) -> int | None:
    """Mediana de los días de venta (con número par, el promedio de los dos del medio),
    redondeada a entero hacia arriba en la mitad (``ROUND_HALF_UP``), mínimo 1. ``None`` con
    menos de ``local_recalibration.min_sales`` ventas: la demanda no cambia (RN-017 §4)."""
    if not isinstance(records, Registros):
        raise TypeError("se esperaban los parámetros de registros (PAR-16)")
    ordenados = sorted(dias)
    for d in ordenados:
        if type(d) is not int or d < 0:
            raise ValueError("los días de venta son enteros no negativos")
    if len(ordenados) < records.local_recalibration.min_sales:
        return None
    medio = len(ordenados) // 2
    if len(ordenados) % 2:
        mediana = ordenados[medio]
    else:
        # Promedio de los dos del medio con la mitad hacia arriba (ROUND_HALF_UP en enteros).
        mediana = (ordenados[medio - 1] + ordenados[medio] + 1) // 2
    return max(1, mediana)


def nivel_recalibrado(dias: int, records: Registros) -> DemandaLocal:
    """Nivel de demanda local con los días recalibrados (S-26): ≤ ``high_max_days`` alta,
    ≤ ``medium_max_days`` media, más, baja."""
    if not isinstance(records, Registros):
        raise TypeError("se esperaban los parámetros de registros (PAR-16)")
    if type(dias) is not int or dias < 1:
        raise ValueError("los días por unidad son un entero positivo")
    recalibracion = records.local_recalibration
    if dias <= recalibracion.high_max_days:
        return DemandaLocal.HIGH
    if dias <= recalibracion.medium_max_days:
        return DemandaLocal.MEDIUM
    return DemandaLocal.LOW
