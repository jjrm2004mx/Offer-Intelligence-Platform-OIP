"""Gráfica de precio por publicación de un artículo (CMP-39; DEC-341; mapa de pantallas §4).

Funciones puras, sin I/O, sin Jinja y sin HTML: arman un **modelo** de la gráfica que la
plantilla ``_grafica.html`` pinta como SVG con escape automático (ningún texto llega sin escapar
y no hace falta ``|safe``). Las coordenadas son píxeles enteros calculados con ``Decimal`` e
``int()``: sin números de punto flotante y sin redondear montos (los textos salen de
``Monto.texto``, el único formato de montos es ``oip.dinero``). No recalcula ninguna referencia:
pinta las de la evaluación que recibe.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from oip.lectura.formato import Monto
from oip.lectura.modelos import ReferenciasLeidas, SeriePrecios

__all__ = [
    "ALTO",
    "ANCHO",
    "Grafica",
    "Marca",
    "Punto",
    "Referencia",
    "Serie",
    "grafica_de_precios",
]

ANCHO, ALTO = 720, 260
IZQUIERDA, DERECHA, ARRIBA, ABAJO = 72, 160, 16, 32
SERIES_DISTINTAS = 6
_SEPARACION = 12  # px entre dos textos vecinos de un eje o del margen derecho
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

# Campo de ``ReferenciasLeidas`` -> nombre completo (descripción y tabla) y corto (etiqueta en la
# gráfica, que tiene 160 px a la derecha).
_REFERENCIAS = (
    ("precio_habitual", "Precio habitual", "Habitual"),
    ("precio_mercado_hoy", "Precio de mercado hoy", "Mercado hoy"),
    ("minimo_60_dias_amazon", "Mínimo de 60 días en Amazon", "Mín. 60 días Amazon"),
)


@dataclass(frozen=True, slots=True)
class Punto:
    x: int
    y: int
    precio: str
    fecha: str
    liquidacion: bool

    @property
    def texto(self) -> str:
        """El ``<title>`` del punto: precio, fecha y, si aplica, la liquidación."""
        sufijo = " (liquidación)" if self.liquidacion else ""
        return f"{self.precio} · {self.fecha}{sufijo}"


@dataclass(frozen=True, slots=True)
class Serie:
    etiqueta: str
    clase: str
    puntos: tuple[Punto, ...]
    polilinea: str
    # Donde va la etiqueta: al final de la línea, en el margen derecho.
    etiqueta_x: int
    etiqueta_y: int


@dataclass(frozen=True, slots=True)
class Referencia:
    """Una línea punteada: una o más referencias con el mismo monto (``nombre`` y ``corto`` las
    juntan)."""

    nombre: str
    corto: str
    monto: str
    y: int
    texto_y: int


@dataclass(frozen=True, slots=True)
class Marca:
    """Una marca de un eje: su texto y su posición (``y`` en el eje vertical, ``x`` en el
    horizontal). ``texto_en`` es donde va el texto, separado de los vecinos."""

    texto: str
    posicion: int
    texto_en: int


@dataclass(frozen=True, slots=True)
class Grafica:
    titulo: str
    descripcion: str
    series: tuple[Serie, ...]
    referencias: tuple[Referencia, ...]
    marcas_y: tuple[Marca, ...]
    marcas_x: tuple[Marca, ...]
    ancho: int = ANCHO
    alto: int = ALTO
    izquierda: int = IZQUIERDA
    derecha: int = ANCHO - DERECHA
    arriba: int = ARRIBA
    abajo: int = ALTO - ABAJO

    @property
    def viewbox(self) -> str:
        return f"0 0 {self.ancho} {self.alto}"


def _microsegundos(intervalo: timedelta) -> int:
    return (intervalo.days * 86_400 + intervalo.seconds) * 1_000_000 + intervalo.microseconds


def _separar(posiciones: list[int], minimo: int, maximo: int) -> list[int]:
    """Las posiciones verticales de unos textos, en el mismo orden, movidas lo justo para que dos
    vecinos queden a ``_SEPARACION`` px o más dentro de ``[minimo, maximo]`` (si caben)."""
    orden = sorted(range(len(posiciones)), key=lambda i: posiciones[i])
    movidas = [max(minimo, min(maximo, y)) for y in posiciones]
    for anterior, actual in zip(orden, orden[1:], strict=False):
        movidas[actual] = max(movidas[actual], movidas[anterior] + _SEPARACION)
    # Si el último se pasó por abajo, sube el bloque, sin cruzar el mínimo.
    for siguiente, actual in zip(reversed(orden), list(reversed(orden))[1:], strict=False):
        movidas[siguiente] = min(movidas[siguiente], maximo)
        movidas[actual] = max(minimo, min(movidas[actual], movidas[siguiente] - _SEPARACION))
    if orden:
        movidas[orden[-1]] = min(movidas[orden[-1]], maximo)
    return movidas


def _fecha_corta(instante: datetime) -> str:
    return f"{instante.day} {_MESES[instante.month - 1]}"


def _etiqueta(serie: SeriePrecios) -> str:
    comercio = serie.comercio.texto
    return f"{comercio} · {serie.sucursal}" if serie.sucursal else comercio


def grafica_de_precios(
    series: tuple[SeriePrecios, ...],
    referencias: ReferenciasLeidas | None,
    desde: datetime,
    hasta: datetime,
) -> Grafica | None:
    """El modelo de la gráfica, o ``None`` si ninguna serie trae puntos.

    El eje x va de ``desde`` a ``hasta`` (lineal por su instante UTC; las fechas cortas de las
    marcas salen en la zona de ``desde`` y ``hasta``). El eje y va del menor al mayor de los
    precios de los puntos y de las referencias presentes, el mayor arriba; si son iguales, todo
    queda a media altura. Las marcas del eje y son esos valores reales, sin redondear a números
    "bonitos", con su ``Monto.texto``."""
    if not any(s.puntos for s in series):
        return None
    izquierda, derecha = IZQUIERDA, ANCHO - DERECHA
    arriba, abajo = ARRIBA, ALTO - ABAJO
    presentes: list[tuple[str, str, Monto]] = []
    if referencias is not None:
        for campo, nombre, corto in _REFERENCIAS:
            monto = getattr(referencias, campo)
            if monto is not None:
                presentes.append((nombre, corto, monto))

    montos = [p.precio for s in series for p in s.puntos] + [m for _, _, m in presentes]
    menor = min(montos, key=lambda m: m.valor)
    mayor = max(montos, key=lambda m: m.valor)
    tramo_y = mayor.valor - menor.valor
    # En UTC: restar dos instantes de la misma zona daría la diferencia de reloj (con un cambio
    # de horario, una hora de más o de menos).
    inicio, fin = desde.astimezone(UTC), hasta.astimezone(UTC)
    tramo_x = _microsegundos(fin - inicio)

    def x_de(instante: datetime) -> int:
        if tramo_x <= 0:
            return izquierda
        avance = Decimal(_microsegundos(instante.astimezone(UTC) - inicio)) * (derecha - izquierda)
        avance /= tramo_x
        return izquierda + int(avance)

    def y_de(valor: Decimal) -> int:
        if tramo_y == 0:
            return arriba + (abajo - arriba) // 2
        return arriba + int((mayor.valor - valor) * (abajo - arriba) / tramo_y)

    hechas: list[Serie] = []
    lineas: list[str] = []
    for n, serie in enumerate(series):
        if not serie.puntos:
            continue
        ordenados = sorted(serie.puntos, key=lambda p: p.observada.utc)
        puntos = tuple(
            Punto(
                x_de(p.observada.utc),
                y_de(p.precio.valor),
                p.precio.texto,
                p.observada.texto,
                p.liquidacion is True,
            )
            for p in ordenados
        )
        etiqueta = _etiqueta(serie)
        ultimo = puntos[-1]
        hechas.append(
            Serie(
                etiqueta=etiqueta,
                clase=f"serie-{n % SERIES_DISTINTAS + 1}",
                puntos=puntos,
                polilinea=" ".join(f"{p.x},{p.y}" for p in puntos),
                etiqueta_x=derecha + 6,
                etiqueta_y=ultimo.y + 4,
            )
        )
        precios = [p.precio for p in ordenados]
        bajo = min(precios, key=lambda m: m.valor)
        alto = max(precios, key=lambda m: m.valor)
        cuantos = "1 punto" if len(puntos) == 1 else f"{len(puntos)} puntos"
        lineas.append(
            f"{etiqueta}: {cuantos}; menor {bajo.texto}, mayor {alto.texto}; "
            f"último {ultimo.precio} el {ultimo.fecha}."
        )

    lineas.extend(f"{nombre} (última evaluación): {monto.texto}." for nombre, _, monto in presentes)
    # Referencias con el mismo monto: una sola línea con los nombres juntos.
    grupos: dict[Decimal, list[tuple[str, str, Monto]]] = {}
    for nombre, corto, monto in presentes:
        grupos.setdefault(monto.valor, []).append((nombre, corto, monto))
    lineas_ref = [
        (" y ".join(n for n, _, _ in g), " / ".join(c for _, c, _ in g), g[0][2])
        for g in grupos.values()
    ]

    # Margen derecho: etiquetas de las series y de las referencias, sin encimarse.
    derechas = _separar(
        [s.etiqueta_y for s in hechas] + [y_de(m.valor) + 4 for _, _, m in lineas_ref],
        arriba + 4,
        ALTO - 4,
    )
    hechas = [
        Serie(s.etiqueta, s.clase, s.puntos, s.polilinea, s.etiqueta_x, y)
        for s, y in zip(hechas, derechas, strict=False)
    ]
    hechas_ref = tuple(
        Referencia(nombre, corto, monto.texto, y_de(monto.valor), y)
        for (nombre, corto, monto), y in zip(lineas_ref, derechas[len(hechas) :], strict=True)
    )

    vistos: set[Decimal] = set()
    valores_y: list[tuple[str, int]] = []
    for monto in sorted([menor, mayor, *(m for _, _, m in presentes)], key=lambda m: -m.valor):
        if monto.valor not in vistos:
            vistos.add(monto.valor)
            valores_y.append((monto.texto, y_de(monto.valor)))
    textos_y = _separar([y + 4 for _, y in valores_y], arriba + 4, abajo + 4)
    marcas_y = [Marca(t, y, ty) for (t, y), ty in zip(valores_y, textos_y, strict=True)]

    dias = tramo_x // (86_400 * 1_000_000)
    return Grafica(
        titulo=f"Precio por comercio, {dias} días",
        descripcion=" ".join(lineas),
        series=tuple(hechas),
        referencias=hechas_ref,
        marcas_y=tuple(marcas_y),
        marcas_x=(
            Marca(_fecha_corta(desde), izquierda, izquierda),
            Marca(_fecha_corta(hasta), derecha, derecha),
        ),
    )
