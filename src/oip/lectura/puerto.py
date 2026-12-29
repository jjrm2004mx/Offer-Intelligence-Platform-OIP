"""El puerto de lectura de la parte C (CMP-28; design.md CTR-11).

Lo que la API y las pantallas pueden pedir. Lo implementan ``ConsultasLecturaMemoria`` (CI y
pruebas de la web) y, en producción, el adaptador de PostgreSQL. Reglas de todo adaptador: solo
lee; nada posterior a ``al``; un id del tipo equivocado levanta ``TypeError`` sin el valor;
ningún mensaje lleva SQL, URL, contraseñas ni valores de un registro; no decide nada.

Los métodos de Artículos (``articulos``, ``articulos_todos``, ``articulo``, ``precios``,
``disponibilidad``, ``amazon`` y ``capturas``) son de T47; ``resultados_reales`` y ``tiendas``,
de T53; ``oferta`` y ``compras``, de T85; ``viajes``, ``avisos_no_entregados`` y
``avisos_de_tienda``, y el ``viaje`` y el ``aviso`` de cada fila de evaluación, de T60 (CTR-19);
``descubiertos``, de T77; ``solicitudes``, ``solicitudes_detalle`` y ``solicitud``, de T74 (parte
D, CTR-34); ``hoy``, de la pantalla Inicio, y ``no_convienen``, de Inicio y Oportunidades (DEC-360).
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from oip.adquisicion.equipo import ReporteWorker
from oip.lectura.filtros import (
    FiltroArticulos,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroRevision,
    FiltroSolicitudes,
    Orden,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo
from oip.lectura.modelos import (
    AvisoDeTiendaLeido,
    AvisoNoEntregado,
    CapturasArticulo,
    Compras,
    DescubiertoLeido,
    DetalleArticulo,
    DetalleCarga,
    DetalleEvaluacion,
    DetalleSolicitud,
    FilaArticulo,
    FilaCarga,
    FilaEvaluacion,
    FilaRevision,
    FilaSolicitud,
    Hoy,
    NoConvienen,
    Pagina,
    PuntoAmazon,
    ResultadoRealLeido,
    Resumen,
    SerieDisponibilidad,
    SeriePrecios,
    TiendaLeida,
    VersionConfiguracionLeida,
    Viajes,
)

__all__ = ["ConsultasLectura", "DemasiadasFilas"]


class DemasiadasFilas(Exception):
    """El filtro da más filas que el máximo de una exportación. No exporta a medias."""

    def __init__(self) -> None:
        super().__init__("Hay más filas que el máximo permitido: acota los filtros.")


class ConsultasLectura(Protocol):
    def resumen(self, al: datetime) -> Resumen: ...

    def hoy(self, al: datetime) -> Hoy:
        """Lo que la pantalla Inicio resume a ``al`` (DEC-360): oportunidades abiertas por
        nivel y su ganancia guardada, revisión manual, lo descubierto hoy, el Worker, las
        consultas del día a la fuente externa, las pausas y la configuración activa."""
        ...

    def reporte_worker(self) -> ReporteWorker | None:
        """Lo último que dijo la PC de sus consultas y su horario (DEC-378)."""
        ...

    def no_convienen(self, al: datetime) -> NoConvienen:
        """Cuántas vigentes no convienen a ``al`` y por qué motivos (DEC-360)."""
        ...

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

    # --- Artículos (T47) ---

    def articulos(
        self, filtro: FiltroArticulos, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaArticulo]:
        """Los artículos visibles a ``al`` (con alguna observación de precio ≤ ``al``)."""
        ...

    def articulos_todos(
        self, filtro: FiltroArticulos, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaArticulo, ...]:
        """Todas las filas del filtro, sin paginar (para el CSV); levanta ``DemasiadasFilas``
        si son más de ``maximo``."""
        ...

    def articulo(self, id: UUID, al: datetime) -> DetalleArticulo | None:
        """El detalle de un artículo (``None`` si no existe o no es visible a ``al``)."""
        ...

    def precios(
        self,
        id: UUID,
        desde: datetime | None,
        hasta: datetime | None,
        comercio: str | None,
        al: datetime,
    ) -> tuple[SeriePrecios, ...] | None:
        """Una serie por publicación con puntos en el rango; ``None`` si el artículo no existe
        o no es visible a ``al``; ``()`` si no hay puntos."""
        ...

    def disponibilidad(
        self,
        id: UUID,
        desde: datetime | None,
        hasta: datetime | None,
        comercio: str | None,
        al: datetime,
    ) -> tuple[SerieDisponibilidad, ...] | None: ...

    def amazon(
        self, id: UUID, desde: datetime | None, hasta: datetime | None, al: datetime
    ) -> tuple[PuntoAmazon, ...] | None: ...

    def capturas(self, id: UUID, al: datetime) -> CapturasArticulo | None: ...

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

    # --- Registros de Jesús (T53) ---

    def resultados_reales(self, al: datetime) -> tuple[ResultadoRealLeido, ...]:
        """Cada ``opportunity_outcome`` con ``captured_at ≤ al``, con el ``chosen_channel`` de su
        evaluación (si es visible a ``al``) y si Jesús vendió por otro canal (RN-018 §8), en
        orden de ``sold_on`` y después ``id``."""
        ...

    def oferta(self, id_: UUID, al: datetime) -> FilaEvaluacion | None:
        """La fila de una evaluación por su ``id``, vigente o no; ``None`` si no existe a ``al`` o
        no tiene publicación. Es contra la que se compara una compra (T85)."""
        ...

    def compras(self, al: datetime) -> Compras:
        """Las compras y ventas que Jesús registró en el tablero (TAB-33 y TAB-34) y no quitó a
        ``al``, comparadas con lo que calculó su evaluación (DEC-370). Las que entraron por archivo
        no llevan compra y solo salen en ``resultados_reales``."""
        ...

    def tiendas(self, al: datetime) -> tuple[TiendaLeida, ...]:
        """Cada tienda con visitas a ``al`` o en PAR-03 de la configuración activa, en orden de
        código: zona o sin distancia, historial efectivo, confianza ajustada y precios
        distintos (design.md §4 y §5; C14). Exige el esquema "2"; si no, ``ValueError``."""
        ...

    # --- Viajes y avisos (T60) ---

    def viajes(self, al: datetime) -> Viajes:
        """Los viajes ``IR`` y las oportunidades ``EN_ESPERA`` a ``al``, solo de oportunidades
        vigentes (``NIVEL_ASIGNADO``); ver ``oip.persistencia.lectura._avisos``."""
        ...

    def avisos_no_entregados(self, al: datetime) -> tuple[AvisoNoEntregado, ...]:
        """Los mensajes que a ``al`` agotaron sus reintentos (S-32; C11), el más reciente
        primero, con sus oportunidades."""
        ...

    def avisos_de_tienda(self, al: datetime) -> tuple[AvisoDeTiendaLeido, ...]:
        """Los avisos de tienda abiertos a ``al`` (precios distintos y sin distancia; C14)."""
        ...

    def descubiertos(self, al: datetime, *, todos: bool = False) -> tuple[DescubiertoLeido, ...]:
        """Los descubiertos (TAB-29; DEC-355, T77) que llegan al descuento mínimo de su comercio
        (DEC-382): lo último visto, con el descuento anunciado y en qué va su seguimiento.
        ``todos``: también los demás y sin tope."""
        ...

    # --- Solicitudes (T74; parte D, CTR-34) ---

    def solicitudes(self, filtro: FiltroSolicitudes, al: datetime) -> tuple[FilaSolicitud, ...]:
        """Las búsquedas de clientes (TAB-30) iniciadas a ``al`` o antes que cumplen el filtro,
        de la más nueva a la más vieja (hasta ``MAX_SOLICITUDES``), con su recomendada."""
        ...

    def solicitudes_detalle(
        self, filtro: FiltroSolicitudes, al: datetime, maximo: int
    ) -> tuple[DetalleSolicitud, ...]:
        """El detalle de cada búsqueda del filtro, en el mismo orden (para el CSV); levanta
        ``DemasiadasFilas`` si son más de ``maximo`` opciones en total."""
        ...

    def solicitud(self, numero: int, al: datetime) -> DetalleSolicitud | None:
        """El detalle de una búsqueda (``None`` si no existe o se inició después de ``al``)."""
        ...
