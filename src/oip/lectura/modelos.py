"""Modelos de lectura inmutables de la parte C (CMP-26; design.md CTR-08).

Lo que el tablero y la API muestran: filas, detalle, canal leído, cargas, rechazos, resumen y
página. Cada cifra viene ya envuelta (``Monto``, ``Porcentaje``, ``Codigo``, ``Momento`` de
``oip.lectura.formato``); ausente es ``None`` y la interfaz muestra ``—``. No leen la base, no
dan formato ni calculan reglas. Sin ``fastapi``, ``jinja2`` ni ``sqlalchemy``.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje

__all__ = [
    "AvisoDeFila",
    "AvisoDeTiendaLeido",
    "AvisoNoEntregado",
    "CanalLeido",
    "CompraLeida",
    "Compras",
    "CapturasArticulo",
    "ComercioSinOpciones",
    "DescubiertoLeido",
    "ConsultasDeHoy",
    "ComparableLeido",
    "DemandaLeida",
    "DetalleArticulo",
    "DetalleCarga",
    "DetalleEvaluacion",
    "DetalleSolicitud",
    "DisponibilidadLeida",
    "EsperaLeida",
    "EstimadoLeido",
    "EvaluacionDeArticulo",
    "EvaluacionDeCarga",
    "FilaArticulo",
    "FilaCarga",
    "FilaEvaluacion",
    "FilaRechazo",
    "FilaRevision",
    "FilaSolicitud",
    "Hoy",
    "IdentificadorLeido",
    "MsrpLeido",
    "ObservacionUsadaLeida",
    "OpcionLeida",
    "OportunidadLeida",
    "Pagina",
    "PausaLeida",
    "PublicacionLeida",
    "PuntoAmazon",
    "PuntoPrecio",
    "ReferenciasLeidas",
    "RenglonDeVenta",
    "ResultadoRealLeido",
    "Resumen",
    "SerieDisponibilidad",
    "SeriePrecios",
    "TiendaLeida",
    "VentaLeida",
    "VersionConfiguracionLeida",
    "ViajeDeFila",
    "ViajeLeido",
    "Viajes",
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
class ViajeDeFila:
    """La recomendación de viaje vigente de una oportunidad de tienda (TAB-15; CTR-19):
    ``IR``, ``EN_ESPERA`` o ``NO_IR``. ``motivo`` solo con ``NO_IR`` y ``espera_hasta`` solo con
    ``EN_ESPERA``."""

    recomendacion: Codigo
    motivo: Codigo | None
    espera_hasta: Momento | None


@dataclass(frozen=True, slots=True)
class AvisoDeFila:
    """La decisión del aviso de una evaluación (TAB-14; design.md §6) y, si va en un mensaje o
    quedó acumulada, el estado de ese mensaje a ``al`` (``ENTREGADO``, ``NO_ENTREGADO``,
    ``PENDIENTE`` o ``ACUMULADO``; CTR-19)."""

    decision: Codigo
    estado: Codigo | None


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
    # T60 (CTR-19): solo en una oportunidad vigente con estado de viaje y en una evaluación con
    # decisión de aviso; si no, ``None``.
    viaje: ViajeDeFila | None = None
    aviso: AvisoDeFila | None = None
    # DEC-356: el precio "antes" de la oferta y la publicación de Amazon del producto (la de su
    # ficha más reciente a ``al``), para la pantalla; no son columnas de CTR-10.
    antes: Monto | None = None
    enlace_amazon: str | None = None
    # DEC-357: el código de barras (GTIN) del producto, para los enlaces de búsqueda.
    gtin: str | None = None
    # DEC-360: el título de la oferta tal como lo publicó el comercio y la categoría del
    # producto, para reconocerlo de un vistazo; no son columnas de CTR-10.
    titulo: str | None = None
    categoria: Codigo | None = None
    # DEC-370: el costo de compra calculado, para compararlo con lo que Jesús pagó; no es columna
    # de CTR-10.
    costo_compra: Monto | None = None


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
    # DEC-360: como en ``FilaEvaluacion``.
    titulo: str | None = None
    categoria: Codigo | None = None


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
    # DEC-356: como en ``FilaEvaluacion``.
    antes: Monto | None = None
    enlace_amazon: str | None = None
    # DEC-357: el código de barras (GTIN) del producto, para los enlaces de búsqueda.
    gtin: str | None = None
    # DEC-360: como en ``FilaEvaluacion``, y el producto, para enlazar su ficha.
    titulo: str | None = None
    categoria: Codigo | None = None
    id_producto: UUID | None = None
    # DEC-362: el instante de sus datos, si es la misma oferta vuelta a calcular con otros valores
    # de Configuración; ``None`` si es de una lectura nueva.
    datos_de: Momento | None = None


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
    # DEC-360: qué se evaluó y cómo quedó, sin abrir cada una.
    producto: str | None = None
    nivel: Codigo | None = None
    motivo_principal: Codigo | None = None


@dataclass(frozen=True, slots=True)
class DetalleCarga:
    carga: FilaCarga
    rechazados_por_motivo: tuple[tuple[Codigo, int], ...]
    rechazos: tuple[FilaRechazo, ...]
    evaluaciones: tuple[EvaluacionDeCarga, ...]


@dataclass(frozen=True, slots=True)
class Resumen:
    """El embudo de la pantalla Oportunidades y, desde DEC-360, cuántas abiertas hay de cada
    nivel (todos los niveles, también los que están en cero)."""

    cargados: int
    rechazados: int
    evaluadas: int
    abiertas: int
    ultimo_dato: Momento | None
    por_nivel: tuple[tuple[Codigo, int], ...] = ()


@dataclass(frozen=True, slots=True)
class NoConvienen:
    """Cuántas vigentes da ``FiltroEvaluaciones.no_convienen()`` a ``al`` y cuántas tienen cada
    motivo, el más común primero (DEC-360). Una puede tener varios motivos; una sin ninguno se
    cuenta por su resultado (``SIN_NIVEL``)."""

    total: int
    por_motivo: tuple[tuple[Codigo, int], ...]


# --- Inicio (DEC-360) ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PausaLeida:
    """Un comercio en pausa a ``al`` (TAB-23): hasta cuándo, o ``None`` si espera a que Jesús lo
    autorice. ``bloqueadas`` de ``total`` consultas la causaron. Si vuelve a bloquear en los
    ``dias_de_racha`` siguientes a reanudarlo, la pausa nueva dura ``si_repite_min`` minutos
    (``None``: hasta autorizar). ``activo``: está encendido en Configuración (DEC-375)."""

    comercio: Codigo
    hasta: Momento | None
    inicio: Momento
    bloqueadas: int
    total: int
    dias_de_racha: int
    si_repite_min: int | None
    activo: bool


@dataclass(frozen=True, slots=True)
class ConsultasDeHoy:
    """Las consultas de hoy (día de PAR-01) a la fuente externa de un comercio y su tope diario
    (PAR-17). ``agotadas``: el Worker avisó hoy que ya no le quedan, aunque la cuenta de OIP no
    llegue al tope (el Worker también cuenta lo que no pidió OIP; DEC-369)."""

    comercio: Codigo
    usadas: int
    tope: int
    agotadas: bool = False


@dataclass(frozen=True, slots=True)
class Hoy:
    """Lo que la pantalla Inicio resume a ``al`` (DEC-360). Todo sale de lo guardado: los
    niveles y la ganancia son de las oportunidades abiertas (la vigente de cada publicación) y
    ``ganancia_posible`` es la suma de la ganancia total de su canal elegido, sin volver a
    calcular ninguna. ``None`` si ninguna abierta tiene ganancia. ``worker_activo`` dice si su
    último latido aceptado está dentro de los minutos de silencio que permite PAR-17."""

    abiertas: int
    por_nivel: tuple[tuple[Codigo, int], ...]
    ganancia_posible: Monto | None
    en_revision: int
    descubiertos_hoy: int
    ultima_pagina: Momento | None
    ultimo_dato: Momento | None
    worker_visto: Momento | None
    worker_activo: bool
    consultas: tuple[ConsultasDeHoy, ...]
    pausas: tuple[PausaLeida, ...]
    configuracion: VersionConfiguracionLeida | None


# --- Registros de Jesús (T53) ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResultadoRealLeido:
    """Un ``opportunity_outcome`` con el canal que recomendó su evaluación (RN-018 §8;
    design.md §11 "Canal distinto"). ``canal_recomendado`` es el ``chosen_channel`` de la
    evaluación (``None`` si no eligió canal); ``canal_distinto`` es verdadero solo si hay canal
    recomendado y Jesús vendió por otro."""

    id: UUID
    evaluacion: UUID
    canal: Codigo
    canal_recomendado: Codigo | None
    canal_distinto: bool
    unidades: int
    precio_compra: Monto
    precio_venta: Monto
    costos_reales: Monto
    comprado: date
    vendido: date
    capturado: Momento


@dataclass(frozen=True, slots=True)
class RenglonDeVenta:
    """Un renglón de "de dónde sale la diferencia" de una venta (DEC-370). ``calculado`` es
    ``None`` si OIP no calculó el canal por el que se vendió."""

    concepto: str
    calculado: Monto | None
    real: Monto


@dataclass(frozen=True, slots=True)
class VentaLeida:
    """Una venta de una compra (TAB-34) y su comparación. ``ganancia``, ``calculada`` y
    ``diferencia`` (real menos calculada) son por todas sus piezas."""

    id: UUID
    canal: Codigo
    canal_distinto: bool
    unidades: int
    precio: Monto
    gastos: Monto
    costo: Monto
    vendida: date
    dias: int
    ganancia: Monto
    calculada: Monto | None
    diferencia: Monto | None
    renglones: tuple[RenglonDeVenta, ...]
    registrada: Momento


@dataclass(frozen=True, slots=True)
class CompraLeida:
    """Una compra de Jesús (TAB-33) con sus ventas, de la más antigua a la más nueva. ``oferta`` es
    la evaluación con la que se compara (``None`` si ya no se puede leer). ``invertido`` es lo
    pagado por las piezas sin vender; ``ganancia`` y ``diferencia`` son ``None`` sin ventas o, la
    segunda, sin ninguna comparable."""

    id: UUID
    evaluacion: UUID
    oferta: FilaEvaluacion | None
    unidades: int
    quedan: int
    total: Monto
    por_pieza: Monto
    comprada: date
    registrada: Momento
    invertido: Monto
    ventas: tuple[VentaLeida, ...]
    ganancia: Monto | None
    diferencia: Monto | None

    @property
    def producto(self) -> str:
        return self.oferta.producto if self.oferta is not None else "Artículo sin datos"


@dataclass(frozen=True, slots=True)
class Compras:
    """Las compras vigentes, la más reciente primero, y sus totales. ``calculada`` y ``diferencia``
    cuentan solo las ventas comparables; ``cumplieron`` son las que dejaron al menos lo
    calculado."""

    compras: tuple[CompraLeida, ...]
    sin_vender: int
    invertido: Monto
    ventas: int
    ganancia: Monto
    comparables: int
    calculada: Monto
    diferencia: Monto
    cumplieron: int


@dataclass(frozen=True, slots=True)
class TiendaLeida:
    """Una tienda con visitas o en PAR-03 (design.md §4 y §5; C14). ``zona`` es ``None`` en una
    tienda sin distancia (le falta un dato de distancia o no está en PAR-03); ``comercio`` es
    ``None`` si no está en PAR-03. ``visitas`` cuenta el historial efectivo (S-15);
    ``confianza_ajustada`` es la que el historial deja a un dato Alta (Alta, o Media si baja un
    nivel); ``precios_distintos`` es el aviso de C14 (a) sobre el historial completo."""

    codigo: str
    comercio: Codigo | None
    zona: Codigo | None
    sin_distancia: bool
    visitas: int
    confianza_ajustada: Codigo
    precios_distintos: bool
    ultima_visita: Momento | None


# --- Viajes y avisos (T60) ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OportunidadLeida:
    """Una oportunidad dentro de un viaje, una espera o un aviso: lo justo para reconocerla y
    abrir su detalle. ``ganancia`` es la ganancia total del canal elegido."""

    id: UUID
    producto: str
    comercio: Codigo
    sucursal: str | None
    nivel: Codigo | None
    canal_elegido: Codigo | None
    ganancia: Monto | None
    # DEC-360: como en ``FilaEvaluacion``.
    titulo: str | None = None
    categoria: Codigo | None = None


@dataclass(frozen=True, slots=True)
class ViajeLeido:
    """Un viaje ``IR`` (TAB-16) con sus oportunidades vigentes (design.md §4). Los montos ya
    vienen redondeados por ``oip.viajes``; km y horas, sin redondear. ``sin_confirmar`` es la
    marca "no se pudo confirmar" (RN-007 §11) de alguna de sus oportunidades; ``confianza``, la
    más baja de ellas (la que decide la llamada)."""

    id: UUID
    calculado: Momento
    tiendas: tuple[str, ...]
    zona: Codigo
    km: Decimal
    horas: Decimal
    costo: Monto
    ganancia_oportunidades: Monto
    ganancia: Monto
    llamar: bool
    confianza: Codigo | None
    sin_confirmar: bool
    oportunidades: tuple[OportunidadLeida, ...]


@dataclass(frozen=True, slots=True)
class EsperaLeida:
    """Una oportunidad ``EN_ESPERA`` (RN-008 §11): espera hasta ``espera_hasta`` a que se junte
    lo suficiente para un viaje que pague."""

    oportunidad: OportunidadLeida
    tienda: str
    desde: Momento | None
    espera_hasta: Momento
    confianza: Codigo | None
    sin_confirmar: bool


@dataclass(frozen=True, slots=True)
class Viajes:
    """Lo de la pantalla Viajes a ``al``: los viajes ``IR`` y las oportunidades en espera."""

    viajes: tuple[ViajeLeido, ...]
    en_espera: tuple[EsperaLeida, ...]


@dataclass(frozen=True, slots=True)
class AvisoNoEntregado:
    """Un mensaje que agotó sus reintentos (S-32; C11): sus oportunidades quedan en el tablero
    como "aviso no entregado"."""

    id: UUID
    clase: Codigo
    decidido: Momento
    primer_intento: Momento | None
    no_entregado: Momento
    intentos: int
    oportunidades: tuple[OportunidadLeida, ...]


@dataclass(frozen=True, slots=True)
class AvisoDeTiendaLeido:
    """Un aviso de tienda abierto a ``al`` (TAB-19; DEC-345 10): precios distintos (C14 a) o sin
    distancia (C14 b, "registra la distancia"). ``enviado`` dice si su mensaje ya se entregó
    (solo precios distintos se envía)."""

    tienda: str
    comercio: Codigo | None
    tipo: Codigo
    levantado: Momento
    enviado: bool
    que_hacer: str


@dataclass(frozen=True, slots=True)
class DescubiertoLeido:
    """Un producto del catálogo de descubiertos (TAB-29; DEC-355, T77): lo último que se vio en
    su página de ofertas, el descuento anunciado (sin redondear, mostrado con 1 decimal) y en
    qué va su seguimiento (``textos.SEGUIMIENTO_DESCUBIERTO``)."""

    comercio: Codigo
    tienda: str
    categoria: str  # la clave de la página (descubrimiento.toml)
    categoria_oip: Codigo | None
    item_id: str
    nombre: str
    modelo: str | None
    precio_anterior: Monto | None
    precio_actual: Monto
    descuento: Porcentaje | None
    visto: Momento
    primera_vez: Momento
    veces: int
    seguimiento: Codigo
    url: str


# --- Solicitudes (T74; parte D, CMP-79) ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FilaSolicitud:
    """Una búsqueda de una solicitud de cliente en la lista (TAB-30). ``alias`` es solo para el
    tablero de Jesús: la API y el CSV no lo llevan (d-busqueda-articulo design.md §9).
    ``recomendada`` es "comercio · sucursal" (o "en línea") y ``total`` su precio total."""

    numero: int
    alias: str
    articulos: tuple[str, ...]
    fecha: Momento
    estado: Codigo
    resultado: Codigo | None
    recomendada: str | None
    total: Monto | None
    terminada: Momento | None
    # DEC-360: cómo llama el comercio al artículo de la recomendada.
    titulo: str | None = None


@dataclass(frozen=True, slots=True)
class OpcionLeida:
    """Una opción de la lista de una búsqueda (TAB-31). En las dos partes de un par, ``total``,
    ``impuesto``, ``ahorro`` y ``ahorro_pct`` son los del par; ``piezas``, las de su parte.
    ``ahorro``, ``viaje`` y ``entrega`` van en la recomendada. ``articulo`` es el producto del
    catálogo de su observación (la ficha en Artículos), si se puede leer."""

    posicion: int
    grupo: str  # DISPONIBLE, OTRA o PAR
    recomendada: bool
    item: str | None
    comercio: Codigo
    cadena: Codigo
    sucursal: str | None
    vendedor: Codigo
    estado: Codigo
    modo_compra: Codigo
    precio: Monto
    envio: Monto
    piezas: int
    disponibles: int | None
    total: Monto
    impuesto: Monto
    disponibilidad: Codigo
    confianza: Codigo | None
    calidad: Codigo | None
    consultada: Momento
    url: str
    motivo: str | None
    marcas: tuple[str, ...]
    ahorro: Monto | None
    ahorro_pct: Porcentaje | None
    viaje: Monto | None
    entrega: Monto | None
    observaciones: tuple[UUID, ...]
    articulo: UUID | None
    # DEC-366: qué artículo es, para elegirlo cuando no es el que se escribió.
    titulo: str | None = None
    marca: str | None = None
    modelo: str | None = None
    gtin: str | None = None

    @property
    def se_puede_elegir(self) -> bool:
        """Lo dio el buscador, no es lo que se escribió y se puede pedir exacto."""
        return (
            self.item is None
            and self.articulo is not None
            and (self.modelo is not None or self.gtin is not None)
        )

    @property
    def existencia(self) -> Codigo:
        """Si hay, con la misma regla que decide qué se recomienda (RN-011 v2 §4.1): en línea,
        confirmada; en tienda, confianza Alta o Media. El código es el de la disponibilidad."""
        en_tienda = self.modo_compra.codigo == "tienda"
        codigo = self.disponibilidad.codigo
        if codigo == "out_of_stock" or self.disponibles == 0:
            return Codigo("out_of_stock", "Agotado")
        if en_tienda and self.confianza is not None and self.confianza.codigo in ("ALTA", "MEDIA"):
            return Codigo("in_stock", "Hay en tienda")
        if not en_tienda and codigo == "in_stock_confirmed":
            return Codigo("in_stock", "Hay en línea")
        return Codigo("unconfirmed", "Existencia sin confirmar")


@dataclass(frozen=True, slots=True)
class ComercioSinOpciones:
    """Un comercio de la búsqueda sin ninguna opción y por qué (DEC-351 19)."""

    comercio: Codigo
    texto: str
    tope_diario: bool = False  # no se consultó: se acabaron las consultas de ese día


@dataclass(frozen=True, slots=True)
class DetalleSolicitud:
    """El detalle de una búsqueda: la solicitud (``alias`` y ``codigo_postal`` solo en el
    tablero), las opciones disponibles (la primera es la recomendada), las otras con su motivo,
    las dos partes del par si hay, cada comercio sin opciones con su texto, el ahorro y los
    costos aparte de "Jesús compra y entrega" (``costos`` = viaje + entrega, sin distancia
    ``None``)."""

    numero: int
    alias: str
    articulos: tuple[str, ...]
    cantidad: int
    estados_aceptados: tuple[Codigo, ...]
    modalidad: Codigo
    modalidad_sugerida: Codigo | None
    codigo_postal: str | None
    estado: Codigo
    resultado: Codigo | None
    aviso: str | None
    iniciada: Momento
    terminada: Momento | None
    tasa_impuesto: Porcentaje | None
    disponibles: tuple[OpcionLeida, ...]
    otras: tuple[OpcionLeida, ...]
    par: tuple[OpcionLeida, ...]
    sin_opciones: tuple[ComercioSinOpciones, ...]
    ahorro: Monto | None
    viaje: Monto | None
    entrega: Monto | None
    costos: Monto | None
    # DEC-360: cómo llama el comercio al artículo de la primera opción.
    titulo: str | None = None

    @property
    def recomendada(self) -> OpcionLeida | None:
        return self.disponibles[0] if self.disponibles else None

    @property
    def por_elegir(self) -> tuple[OpcionLeida, ...]:
        """Una opción por cada artículo que Jesús puede elegir (DEC-366): primero lo que sí hay,
        luego lo que no se sabe y al final lo agotado; dentro de cada grupo, la más barata."""
        orden = ("in_stock", "unconfirmed", "out_of_stock")
        unicas: dict[UUID | None, OpcionLeida] = {}
        for o in sorted(self.otras, key=lambda o: orden.index(o.existencia.codigo)):
            if o.se_puede_elegir:
                unicas.setdefault(o.articulo, o)
        return tuple(unicas.values())

    @property
    def opciones(self) -> tuple[OpcionLeida, ...]:
        """Todas las filas de TAB-31, por posición (el CSV)."""
        return tuple(sorted((*self.disponibles, *self.otras, *self.par), key=lambda o: o.posicion))


# --- Artículos (T47) -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IdentificadorLeido:
    """Un identificador del producto: su clase (``Código de barras``, ...) y su valor."""

    clase: Codigo
    valor: str


@dataclass(frozen=True, slots=True)
class EvaluacionDeArticulo:
    """Una evaluación de un artículo, resumida: resultado, aviso y motivo."""

    id: UUID
    resultado: Codigo
    nivel: Codigo | None
    canal_del_nivel: Codigo | None
    motivo_principal: Codigo | None
    evaluada: Momento
    id_publicacion: UUID | None


@dataclass(frozen=True, slots=True)
class FilaArticulo:
    """Una fila de la lista de Artículos (mapa §4)."""

    id: UUID
    nombre: str
    categoria: Codigo | None
    identificadores: tuple[IdentificadorLeido, ...]
    comercios: int
    precio_mas_bajo: Monto | None
    comercio_mas_bajo: Codigo | None
    disponibilidad: Codigo | None
    ultima_evaluacion: EvaluacionDeArticulo | None
    visto: Momento
    # DEC-360: el título de su última publicación vista.
    titulo: str | None = None


@dataclass(frozen=True, slots=True)
class DisponibilidadLeida:
    """Una observación de disponibilidad de una publicación."""

    estado: Codigo
    cantidad: int | None
    alcance: Codigo | None
    agregar_al_carrito: bool | None
    sucursal: str | None
    observada: Momento


@dataclass(frozen=True, slots=True)
class PublicacionLeida:
    """Una publicación del artículo con lo último que se vio de ella a ``al``."""

    id: UUID
    comercio: Codigo
    sucursal: str | None
    plataforma: str | None
    recoger_en: str | None
    enlace: str | None
    vista_desde: Momento
    vendedor: Codigo | None
    condicion: Codigo | None
    precio: Monto
    antes: Monto | None
    liquidacion: bool | None
    envio: Monto | None
    disponibilidad: DisponibilidadLeida | None
    observada: Momento
    ultima_evaluacion: EvaluacionDeArticulo | None
    referencias: ReferenciasLeidas | None


@dataclass(frozen=True, slots=True)
class DetalleArticulo:
    """El detalle de un artículo (mapa §4): sus publicaciones y todas sus evaluaciones."""

    id: UUID
    nombre: str
    categoria: Codigo | None
    contenido: str | None
    identificadores: tuple[IdentificadorLeido, ...]
    identificacion: Codigo | None
    visto: Momento
    publicaciones: tuple[PublicacionLeida, ...]
    evaluaciones: tuple[EvaluacionDeArticulo, ...]
    # DEC-360: el título de su última publicación vista.
    titulo: str | None = None


@dataclass(frozen=True, slots=True)
class PuntoPrecio:
    """Una observación de precio, tal como se guardó."""

    id_observacion: UUID
    observada: Momento
    precio: Monto
    antes: Monto | None
    liquidacion: bool | None
    vendedor: Codigo | None
    condicion: Codigo | None


@dataclass(frozen=True, slots=True)
class SeriePrecios:
    id_publicacion: UUID
    comercio: Codigo
    sucursal: str | None
    puntos: tuple[PuntoPrecio, ...]


@dataclass(frozen=True, slots=True)
class SerieDisponibilidad:
    id_publicacion: UUID
    comercio: Codigo
    sucursal: str | None
    puntos: tuple[DisponibilidadLeida, ...]


@dataclass(frozen=True, slots=True)
class PuntoAmazon:
    """Una observación de la ficha de Amazon del artículo."""

    id_observacion: UUID
    id_publicacion: UUID
    observada: Momento
    precio_buy_box: Monto | None
    vendedores_nuevos: int | None
    ranking_principal: int | None
    ranking_secundario: int | None
    resenas: int | None
    comprados_ultimo_mes: int | None


@dataclass(frozen=True, slots=True)
class ComparableLeido:
    """Un comparable local. ``tipo_de_cambio`` y ``precio_usd.valor`` van sin redondear."""

    id: UUID
    condicion: Codigo
    precio_pedido: Monto
    moneda: str
    tipo_de_cambio: Decimal | None
    precio_usd: Monto
    ciudad: str
    fecha: date
    vendido: bool
    capturada: Momento
    # DEC-374: Jesús lo puso en el tablero (ahí se puede corregir o quitar), no llegó por archivo.
    del_tablero: bool = False


@dataclass(frozen=True, slots=True)
class EstimadoLeido:
    id: UUID
    condicion: Codigo | None
    precio: Monto
    fecha: date
    capturada: Momento
    del_tablero: bool = False  # DEC-374


@dataclass(frozen=True, slots=True)
class MsrpLeido:
    id: UUID
    valor: Monto
    fuente: str
    fecha: date
    capturada: Momento


@dataclass(frozen=True, slots=True)
class DemandaLeida:
    categoria: Codigo
    nivel: Codigo
    fecha: date
    capturada: Momento


@dataclass(frozen=True, slots=True)
class CapturasArticulo:
    """Las capturas de un artículo, por archivo o del tablero (sin carga, huella ni datos
    del renglón)."""

    comparables: tuple[ComparableLeido, ...]
    estimados: tuple[EstimadoLeido, ...]
    msrp: tuple[MsrpLeido, ...]
    demanda_local: DemandaLeida | None
    # DEC-374: el cambio más viejo hecho en el tablero que las ofertas todavía no usan, y los pesos
    # por dólar del último anuncio en pesos (de cualquier artículo), para no volver a escribirlos.
    por_recalcular: Momento | None = None
    ultimo_tipo_de_cambio: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Pagina[T]:
    """Una página de filas a un instante fijo. ``siguiente`` es el cursor opaco de la página
    que sigue, o ``None`` en la última."""

    filas: tuple[T, ...]
    al: Momento
    siguiente: str | None
