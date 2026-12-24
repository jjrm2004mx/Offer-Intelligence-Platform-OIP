"""Columnas de las listas de la parte C (CMP-31; design.md CTR-10).

Cada lista se define **una vez**: el CSV (``oip.lectura.csv``) y la plantilla de la pantalla
(T43) usan las mismas columnas, en el mismo orden. Una columna con ``subcolumnas`` es un grupo
(Amazon, Venta local) que el CSV aplana en una columna por subcolumna; una hoja sabe sacar su
valor de la fila (``extraer``). Sin ``fastapi``, ``jinja2`` ni ``sqlalchemy``.

Reglas de celda. CSV: ``Monto`` y ``Porcentaje`` con ``str`` del ``Decimal`` guardado, sin
formato; ``Codigo``, su texto; ``Momento``, ISO 8601 en UTC con ``Z``; ``bool``, ``sí``/``no``;
``None``, celda vacía. Una celda de **texto** que empieza con ``=``, ``+``, ``-``, ``@``,
tabulador o retorno lleva un apóstrofo delante (inyección de fórmulas); una cifra no. Pantalla:
el texto ya formateado de cada envoltorio y ``—`` si falta el dato.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from oip.lectura import textos as _textos
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import (
    CanalLeido,
    CompraLeida,
    DetalleSolicitud,
    FilaArticulo,
    FilaRevision,
    OpcionLeida,
    VentaLeida,
)

__all__ = [
    "COLUMNAS_ARTICULOS",
    "COLUMNAS_CARGAS",
    "COLUMNAS_COMPRAS",
    "COLUMNAS_EVALUACIONES",
    "COLUMNAS_RECHAZOS",
    "COLUMNAS_REVISION",
    "COLUMNAS_SOLICITUDES",
    "COLUMNAS_SOLICITUDES_OPCIONES",
    "Columna",
    "celdas_csv",
    "encabezados_csv",
    "iso_utc",
    "neutralizar",
    "textos",
]

_PELIGROSOS = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True, slots=True)
class Columna:
    """Una columna: ``clave`` estable, ``encabezado`` en español y, si es un grupo, sus
    ``subcolumnas``. Una hoja lleva ``extraer`` (fila → valor)."""

    clave: str
    encabezado: str
    subcolumnas: tuple["Columna", ...] = ()
    extraer: Callable[[Any], Any] | None = None

    def hojas(self) -> tuple["Columna", ...]:
        return self.subcolumnas if self.subcolumnas else (self,)


def iso_utc(momento: Momento) -> str:
    """El instante en ISO 8601 UTC con ``Z`` (``2026-11-18T17:00:00Z``)."""
    return momento.utc.astimezone(UTC).isoformat().replace("+00:00", "Z")


def neutralizar(texto: str) -> str:
    """Antepone un apóstrofo a un texto que una hoja de cálculo leería como fórmula."""
    return "'" + texto if texto.startswith(_PELIGROSOS) else texto


def _celda_csv(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, Monto | Porcentaje):
        return str(valor.valor)
    if isinstance(valor, Codigo):
        return neutralizar(valor.texto)
    if isinstance(valor, Momento):
        return iso_utc(valor)
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, tuple):
        return neutralizar("; ".join(c.texto if isinstance(c, Codigo) else str(c) for c in valor))
    return neutralizar(str(valor))


def _celda_pantalla(valor: Any) -> str:
    if valor is None:
        return _textos.AUSENTE
    if isinstance(valor, Monto | Porcentaje | Codigo | Momento):
        return valor.texto
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, tuple):
        return ", ".join(c.texto if isinstance(c, Codigo) else str(c) for c in valor) or (
            _textos.AUSENTE
        )
    return str(valor)


def _hojas(columnas: tuple[Columna, ...]) -> list[Columna]:
    return [hoja for columna in columnas for hoja in columna.hojas()]


def _valor(hoja: Columna, fila: Any) -> Any:
    if hoja.extraer is None:
        raise TypeError(f"la columna {hoja.clave} no sabe sacar su valor")
    return hoja.extraer(fila)


def encabezados_csv(columnas: tuple[Columna, ...]) -> list[str]:
    """Los encabezados del CSV, con las subcolumnas aplanadas."""
    return [hoja.encabezado for hoja in _hojas(columnas)]


def celdas_csv(columnas: tuple[Columna, ...], fila: Any) -> list[str]:
    """Las celdas del CSV de ``fila``, una por hoja, con su valor guardado."""
    return [_celda_csv(_valor(hoja, fila)) for hoja in _hojas(columnas)]


def textos(columnas: tuple[Columna, ...], fila: Any) -> list[str]:
    """Los textos de pantalla de ``fila``, una por hoja; ``—`` donde falta el dato."""
    return [_celda_pantalla(_valor(hoja, fila)) for hoja in _hojas(columnas)]


def _atributo(nombre: str) -> Callable[[Any], Any]:
    return lambda fila: getattr(fila, nombre)


def _hoja(clave: str, encabezado: str, extraer: Callable[[Any], Any] | None = None) -> Columna:
    return Columna(clave, encabezado, extraer=extraer or _atributo(clave))


def _de_canal(atributo: str) -> Callable[[CanalLeido | None], Any]:
    def extraer(canal: CanalLeido | None) -> Any:
        if canal is None:
            return None
        if atributo == "estado_o_nivel":
            return canal.nivel if canal.nivel is not None else canal.estado
        return getattr(canal, atributo)

    return extraer


def _grupo_de_canal(clave: str, encabezado: str) -> Columna:
    def sub(atributo: str, texto: str) -> Columna:
        extraer = _de_canal(atributo)
        return Columna(
            f"{clave}_{atributo}",
            f"{encabezado} {texto}",
            extraer=lambda fila: extraer(getattr(fila, clave)),
        )

    return Columna(
        clave,
        encabezado,
        (
            sub("estado_o_nivel", "estado o nivel"),
            sub("margen_ajustado", "margen ajustado"),
            sub("rendimiento_mensual", "rendimiento mensual"),
            sub("unidades", "unidades"),
            sub("ganancia_total", "ganancia total"),
        ),
    )


def _estado_del_canal(canal: CanalLeido | None) -> tuple[Codigo, ...] | None:
    return None if canal is None else (canal.estado, *canal.causas)


def _grupo_de_revision(clave: str, encabezado: str) -> Columna:
    """El estado y el nivel calculado de un canal de una fila de revisión manual (S-30)."""

    def sub(atributo: str, texto: str, extraer: Callable[[CanalLeido | None], Any]) -> Columna:
        return Columna(
            f"{clave}_{atributo}",
            f"{encabezado} {texto}",
            extraer=lambda fila: extraer(getattr(fila, clave)),
        )

    return Columna(
        clave,
        encabezado,
        (
            sub("estado", "estado", _estado_del_canal),
            sub("nivel_calculado", "nivel calculado", _de_canal("nivel_calculado")),
        ),
    )


def _grupo_de(clave: str, encabezado: str, subs: tuple[tuple[str, str], ...]) -> Columna:
    """Un grupo que saca sus hojas de un atributo opcional de la fila (``viaje``, ``aviso``,
    T60): sin él, todas sus celdas quedan vacías."""

    def sub(atributo: str, texto: str) -> Columna:
        def extraer(fila: Any) -> Any:
            valor = getattr(fila, clave)
            return None if valor is None else getattr(valor, atributo)

        return Columna(f"{clave}_{atributo}", f"{encabezado} {texto}", extraer=extraer)

    return Columna(clave, encabezado, tuple(sub(a, t) for a, t in subs))


def _otros_motivos(fila: FilaRevision) -> tuple[Codigo, ...]:
    return tuple(m for m in fila.motivos if m != fila.motivo_principal)


#: Evaluaciones: Oportunidades, Historial, Solo referencia y Ya no recomendadas.
COLUMNAS_EVALUACIONES: tuple[Columna, ...] = (
    _hoja("producto", "Producto"),
    _hoja("comercio", "Comercio"),
    _hoja("sucursal", "Sucursal"),
    _hoja("precio", "Precio"),
    _hoja("descuento_real", "Descuento real"),
    _hoja("resultado", "Resultado"),
    _hoja("nivel", "Nivel"),
    _hoja("canal_del_nivel", "Canal del nivel"),
    _hoja("canal_elegido", "Canal elegido"),
    _grupo_de_canal("amazon", "Amazon"),
    _grupo_de_canal("local", "Venta local"),
    _hoja("calidad_precio", "Calidad del precio"),
    _hoja("confianza", "Confianza"),
    _hoja("motivo_principal", "Motivo principal"),
    _hoja("observada", "Observada"),
    _hoja("evaluada", "Evaluada"),
    _hoja("ya_no_recomendada", "Ya no recomendada"),
    # T60 (CTR-19): estado de viaje y de aviso.
    _grupo_de(
        "viaje",
        "Viaje",
        (
            ("recomendacion", "recomendación"),
            ("motivo", "motivo"),
            ("espera_hasta", "espera hasta"),
        ),
    ),
    _grupo_de("aviso", "Aviso", (("decision", "decisión"), ("estado", "estado"))),
)

COLUMNAS_REVISION: tuple[Columna, ...] = (
    _hoja("producto", "Producto"),
    _hoja("comercio", "Comercio"),
    _hoja("sucursal", "Sucursal"),
    _hoja("precio", "Precio"),
    _hoja("motivo_principal", "Motivo principal"),
    _hoja("otros_motivos", "Otros motivos", _otros_motivos),
    _hoja("nivel_calculado", "Nivel calculado"),
    _grupo_de_revision("amazon", "Amazon"),
    _grupo_de_revision("local", "Venta local"),
    _hoja("canales_por_revisar", "Canales por revisar"),
    _hoja("desde", "Desde"),
    _hoja("que_la_resolveria", "Qué la resolvería"),
    _hoja("evaluada", "Evaluada"),
)

COLUMNAS_CARGAS: tuple[Columna, ...] = (
    _hoja("archivo", "Archivo"),
    _hoja("formato", "Formato"),
    _hoja("tipo_registro", "Tipo de registro"),
    _hoja("inicio", "Inicio"),
    _hoja("fin", "Fin"),
    _hoja("duracion_segundos", "Duración (s)"),
    _hoja("cargados", "Cargados"),
    _hoja("rechazados", "Rechazados"),
    _hoja("duplicados", "Duplicados"),
    _hoja("version_configuracion", "Versión de la configuración"),
)


def _de_evaluacion(atributo: str) -> Callable[[FilaArticulo], Any]:
    def extraer(fila: FilaArticulo) -> Any:
        ultima = fila.ultima_evaluacion
        return None if ultima is None else getattr(ultima, atributo)

    return extraer


def _identificadores(fila: FilaArticulo) -> str | None:
    return " · ".join(i.valor for i in fila.identificadores) or None


#: Artículos (mapa §4): una fila por producto con alguna observación a ``al``.
COLUMNAS_ARTICULOS: tuple[Columna, ...] = (
    _hoja("nombre", "Artículo"),
    _hoja("categoria", "Categoría"),
    _hoja("identificadores", "Identificadores", _identificadores),
    _hoja("comercios", "Comercios"),
    _hoja("precio_mas_bajo", "Precio más bajo"),
    _hoja("comercio_mas_bajo", "Comercio del precio más bajo"),
    _hoja("disponibilidad", "Disponibilidad"),
    _hoja("ultima_resultado", "Última evaluación (resultado)", _de_evaluacion("resultado")),
    _hoja("ultima_nivel", "Nivel", _de_evaluacion("nivel")),
    _hoja("visto", "Visto"),
)

COLUMNAS_RECHAZOS: tuple[Columna, ...] = (
    _hoja("renglon", "Renglón"),
    _hoja("tipo", "Tipo de registro"),
    _hoja("motivo", "Motivo"),
    _hoja("campo", "Campo"),
    _hoja("que_significa", "Qué significa"),
)


# --- Solicitudes (T74; parte D, CTR-34) ------------------------------------------------------


def _articulos(fila: Any) -> str:
    return " · ".join(fila.articulos)


#: La lista de la pantalla Solicitudes: una fila por búsqueda (``FilaSolicitud``).
COLUMNAS_SOLICITUDES: tuple[Columna, ...] = (
    _hoja("numero", "Número"),
    _hoja("alias", "Cliente"),
    _hoja("articulos", "Artículos", _articulos),
    _hoja("fecha", "Fecha"),
    _hoja("estado", "Estado"),
    _hoja("resultado", "Resultado"),
    _hoja("recomendada", "Recomendada"),
    _hoja("total", "Total"),
)

_GRUPOS = {"DISPONIBLE": "Disponible", "OTRA": "Otra opción", "PAR": "Juntar piezas"}

FilaOpcionCsv = tuple[DetalleSolicitud, OpcionLeida]


def _de_busqueda(atributo: str) -> Callable[[FilaOpcionCsv], Any]:
    return lambda fila: getattr(fila[0], atributo)


def _de_opcion(atributo: str) -> Callable[[FilaOpcionCsv], Any]:
    return lambda fila: getattr(fila[1], atributo)


def _hoja_opcion(clave: str, encabezado: str) -> Columna:
    return Columna(clave, encabezado, extraer=_de_opcion(clave))


#: El CSV de Solicitudes: una fila por opción de TAB-31 (``client_search_option``), con su
#: búsqueda delante. Sin el alias del cliente ni su código postal (design.md §9).
COLUMNAS_SOLICITUDES_OPCIONES: tuple[Columna, ...] = (
    Columna("busqueda", "Búsqueda", extraer=_de_busqueda("numero")),
    Columna("estado_busqueda", "Estado de la búsqueda", extraer=_de_busqueda("estado")),
    Columna("iniciada", "Iniciada", extraer=_de_busqueda("iniciada")),
    _hoja_opcion("posicion", "Posición"),
    Columna("grupo", "Grupo", extraer=lambda fila: _GRUPOS.get(fila[1].grupo, fila[1].grupo)),
    _hoja_opcion("recomendada", "Recomendada"),
    _hoja_opcion("item", "Artículo de la solicitud"),
    _hoja_opcion("comercio", "Comercio"),
    _hoja_opcion("cadena", "Cadena"),
    _hoja_opcion("sucursal", "Sucursal"),
    _hoja_opcion("vendedor", "Vendedor"),
    _hoja_opcion("estado", "Estado"),
    _hoja_opcion("modo_compra", "Modo de compra"),
    _hoja_opcion("precio", "Precio"),
    _hoja_opcion("envio", "Envío"),
    _hoja_opcion("piezas", "Piezas"),
    _hoja_opcion("disponibles", "Piezas disponibles"),
    _hoja_opcion("total", "Total"),
    _hoja_opcion("impuesto", "Impuesto estimado"),
    _hoja_opcion("disponibilidad", "Disponibilidad"),
    _hoja_opcion("confianza", "Confianza"),
    _hoja_opcion("calidad", "Calidad del precio"),
    _hoja_opcion("consultada", "Consultada"),
    _hoja_opcion("url", "Enlace"),
    _hoja_opcion("motivo", "Motivo"),
    _hoja_opcion("marcas", "Marcas"),
    _hoja_opcion("ahorro", "Ahorro"),
    _hoja_opcion("ahorro_pct", "Ahorro (%)"),
    _hoja_opcion("viaje", "Viaje"),
    _hoja_opcion("entrega", "Entrega"),
    _hoja_opcion("observaciones", "Observaciones"),
)


# --- Compras y ventas (T85; DEC-370) ---------------------------------------------------------

#: Una fila por venta; una compra sin ventas da una fila con las columnas de la venta vacías.
FilaCompraCsv = tuple[CompraLeida, VentaLeida | None]


def _de_compra(atributo: str) -> Callable[[FilaCompraCsv], Any]:
    return lambda fila: getattr(fila[0], atributo)


def _de_venta(atributo: str) -> Callable[[FilaCompraCsv], Any]:
    return lambda fila: None if fila[1] is None else getattr(fila[1], atributo)


def _comercio_de_compra(fila: FilaCompraCsv) -> Any:
    return None if fila[0].oferta is None else fila[0].oferta.comercio


COLUMNAS_COMPRAS: tuple[Columna, ...] = (
    Columna("producto", "Artículo", extraer=_de_compra("producto")),
    Columna("comercio", "Comercio", extraer=_comercio_de_compra),
    Columna("comprada", "Comprada", extraer=_de_compra("comprada")),
    Columna("piezas", "Piezas compradas", extraer=_de_compra("unidades")),
    Columna("total", "Pagado en total", extraer=_de_compra("total")),
    Columna("quedan", "Sin vender", extraer=_de_compra("quedan")),
    Columna("vendida", "Vendida", extraer=_de_venta("vendida")),
    Columna("canal", "Canal", extraer=_de_venta("canal")),
    Columna("piezas_vendidas", "Piezas vendidas", extraer=_de_venta("unidades")),
    Columna("precio", "Precio de cada una", extraer=_de_venta("precio")),
    Columna("costo", "Lo que costaron", extraer=_de_venta("costo")),
    Columna("gastos", "Gastos de vender", extraer=_de_venta("gastos")),
    Columna("ganancia", "Ganancia real", extraer=_de_venta("ganancia")),
    Columna("calculada", "Ganancia calculada", extraer=_de_venta("calculada")),
    Columna("diferencia", "Diferencia", extraer=_de_venta("diferencia")),
    Columna("dias", "Días en venderse", extraer=_de_venta("dias")),
)
