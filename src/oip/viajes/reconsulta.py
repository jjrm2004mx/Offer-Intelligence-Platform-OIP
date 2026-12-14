"""Puerto de la re-consulta antes de salir (CMP-55; design.md §4; DEC-345 8).

Sin parte A no hay con qué re-consultar: ``ReConsultaSinParteA`` siempre falla. Este módulo no
abre la red ni lleva clientes HTTP (DEC-173): el acceso a comercios vive en el Worker.
"""

from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from oip.catalogos import EstadoDisponibilidad, ModoCompra

__all__ = ["CODIGO_SIN_PARTE_A", "ReConsulta", "ReConsultaSinParteA", "ResultadoReConsulta"]

CODIGO_SIN_PARTE_A = "SIN_PARTE_A"


@dataclass(frozen=True)
class ResultadoReConsulta:
    """Dato de disponibilidad de una re-consulta. Con ``ok`` verdadero trae el estado, la
    cantidad (si hay), el instante de extracción y los datos que pide la confianza; con
    ``ok`` falso, el ``codigo`` de la falla."""

    ok: bool
    estado: EstadoDisponibilidad | None = None
    cantidad: int | None = None
    extraida_en: datetime | None = None
    es_liquidacion: bool | None = None
    modo_compra: ModoCompra | None = None
    codigo: str | None = None

    def __post_init__(self) -> None:
        if self.ok and (self.estado is None or self.extraida_en is None):
            raise ValueError("una re-consulta exitosa trae el estado y el instante")
        if self.extraida_en is not None and self.extraida_en.tzinfo is None:
            raise TypeError("extraida_en debe ser un datetime con zona")
        if not self.ok and not self.codigo:
            raise ValueError("una re-consulta fallida trae su código")


class ReConsulta(Protocol):
    def consultar(self, tienda: str, publicacion: Hashable) -> ResultadoReConsulta: ...


class ReConsultaSinParteA:
    """Sin parte A: siempre falla con el código ``SIN_PARTE_A``."""

    def consultar(self, tienda: str, publicacion: Hashable) -> ResultadoReConsulta:
        return ResultadoReConsulta(ok=False, codigo=CODIGO_SIN_PARTE_A)
