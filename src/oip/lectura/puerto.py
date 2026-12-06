"""El puerto de lectura de la parte C (CMP-28; design.md CTR-11).

Lo que la API y las pantallas pueden pedir. Lo implementan ``ConsultasLecturaMemoria`` (CI y
pruebas de la web) y, en producción, el adaptador de PostgreSQL. Reglas de todo adaptador: solo
lee; nada posterior a ``al``; un id del tipo equivocado levanta ``TypeError`` sin el valor;
ningún mensaje lleva SQL, URL, contraseñas ni valores de un registro; no decide nada.

Los métodos de Artículos (``articulos``, ``articulo``, ``precios``, ``disponibilidad``,
``amazon`` y ``capturas``) entran con T47.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from oip.lectura.filtros import FiltroCargas, FiltroEvaluaciones, FiltroRevision, Orden
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo
from oip.lectura.modelos import (
    DetalleCarga,
    DetalleEvaluacion,
    FilaCarga,
    FilaEvaluacion,
    FilaRevision,
    Pagina,
    Resumen,
    VersionConfiguracionLeida,
)

__all__ = ["ConsultasLectura", "DemasiadasFilas"]


class DemasiadasFilas(Exception):
    """El filtro da más filas que el máximo de una exportación. No exporta a medias."""

    def __init__(self) -> None:
        super().__init__("Hay más filas que el máximo permitido: acota los filtros.")


class ConsultasLectura(Protocol):
    def resumen(self, al: datetime) -> Resumen: ...

    def evaluaciones(
        self, filtro: FiltroEvaluaciones, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaEvaluacion]: ...

    def evaluaciones_todas(
        self, filtro: FiltroEvaluaciones, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaEvaluacion, ...]:
        """Todas las filas del filtro, sin paginar (para el CSV); levanta ``DemasiadasFilas``
        si son más de ``maximo``."""
        ...

    def evaluacion(self, id: UUID, *, al: datetime | None = None) -> DetalleEvaluacion | None:
        """El detalle de una evaluación (``None`` si no existe). ``al`` limita la cadena
        ("siguiente") y es contra lo que se mide "hace N"; sin él, contra la propia
        evaluación."""
        ...

    def entrada(self, id: UUID) -> Mapping[str, Any] | None:
        """El ``input_snapshot`` tal cual (``None`` si no existe o es un rechazo)."""
        ...

    def revision_manual(
        self, filtro: FiltroRevision, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaRevision]: ...

    def cargas(
        self, filtro: FiltroCargas, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaCarga]: ...

    def carga(self, id: UUID, *, al: datetime | None = None) -> DetalleCarga | None: ...

    def configuracion(
        self, id: int, *, al: datetime | None = None
    ) -> VersionConfiguracionLeida | None: ...

    def comercios(self) -> tuple[Codigo, ...]:
        """Los comercios que acepta un filtro: los de PAR-02 de la configuración activa, en
        orden alfabético, y ``particular`` al final (T42)."""
        ...
