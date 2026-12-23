"""Gráficas de la ficha de un artículo (CMP-39; DEC-341, DEC-360; mapa de pantallas §4): el precio
por publicación y la disponibilidad en el tiempo.

Funciones puras, sin I/O, sin Jinja y sin HTML: arman un **modelo** que las plantillas pintan como
SVG con escape automático (ningún texto llega sin escapar y no hace falta ``|safe``). El eje
horizontal va en diezmilésimos del ancho (``Punto.lugar`` lo da en porcentaje), para que la gráfica
ocupe el ancho que haya sin encoger los textos; el vertical, en píxeles enteros. Todo con
``Decimal`` e ``int()``: sin números de punto flotante y sin redondear montos (los textos salen de
``Monto.texto``). No recalcula ninguna referencia: pinta las de la evaluación que recibe.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import ReferenciasLeidas, SerieDisponibilidad, SeriePrecios

__all__ = [
    "ABAJO",
    "ALTO",
    "ARRIBA",
    "LARGO",
    "Franja",
    "Grafica",
    "MarcaX",
    "MarcaY",
    "Punto",
    "Referencia",
    "Serie",
    "Tramo",
    "franjas_de_disponibilidad",
    "grafica_de_precios",
]

LARGO = 10_000  # diezmilésimos del ancho
ALTO, ARRIBA, ABAJO = 256, 14, 242  # px: alto del lienzo y orillas del trazo
SERIES_DISTINTAS = 6
PUNTOS_A_LA_VISTA = 24  # con más, los puntos solo salen al señalarlos
_SEPARACION = 16  # px entre dos textos vecinos del margen derecho
_MARCAS_X = 4  # tramos del eje del tiempo
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

# Campo de ``ReferenciasLeidas`` -> nombre completo (descripción y tabla) y corto (etiqueta junto
# a la línea).
_REFERENCIAS = (
    ("precio_habitual", "Precio habitual", "Habitual"),
    ("precio_mercado_hoy", "Precio de mercado hoy", "Mercado hoy"),
    ("minimo_60_dias_amazon", "Mínimo de 60 días en Amazon", "Mín. 60 días Amazon"),
)


def _lugar(x: int) -> str:
    """``x`` como porcentaje del ancho: ``4250`` → ``42.50%``."""
    return f"{x // 100}.{x % 100:02d}%"


@dataclass(frozen=True, slots=True)
class Punto:
    x: int
    y: int
    precio: str
    fecha: str
    liquidacion: bool

    @property
    def lugar(self) -> str:
        return _lugar(self.x)

    @property
    def texto(self) -> str:
        """Lo que dice el punto al señalarlo: precio, fecha y, si aplica, la liquidación."""
        sufijo = " (liquidación)" if self.liquidacion else ""
        return f"{self.precio} · {self.fecha}{sufijo}"

    @property
    def largo_del_globo(self) -> int:
        """Ancho en px del recuadro con ``texto``, a 12 px de letra."""
        return len(self.texto) * 7 + 18


@dataclass(frozen=True, slots=True)
class Serie:
    etiqueta: str
    clase: str
    puntos: tuple[Punto, ...]
    #: Escalones: cada precio vale hasta la siguiente observación (no hay precios intermedios).
    trazo: str
    ultimo: str
    #: Muchos puntos: solo se ven al señalarlos; el último y las liquidaciones, siempre.
    densa: bool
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
class MarcaY:
    texto: str
    y: int


@dataclass(frozen=True, slots=True)
class MarcaX:
    """Una fecha del eje del tiempo; ``principal`` si también cabe en una pantalla angosta."""

    texto: str
    lugar: str
    ancla: str
    principal: bool


@dataclass(frozen=True, slots=True)
class Grafica:
    titulo: str
    descripcion: str
    series: tuple[Serie, ...]
    referencias: tuple[Referencia, ...]
    marcas_y: tuple[MarcaY, ...]
    marcas_x: tuple[MarcaX, ...]
    largo: int = LARGO
    alto: int = ALTO


@dataclass(frozen=True, slots=True)
class Tramo:
    """Lecturas seguidas con el mismo estado, de ``desde`` a ``hasta``."""

    estado: Codigo
    desde: Momento
    hasta: Momento
    lecturas: int
    lugar: str
    largo: str


@dataclass(frozen=True, slots=True)
class Franja:
    """La disponibilidad de una publicación en el rango, en tramos del más viejo al más nuevo."""

    etiqueta: str
    tramos: tuple[Tramo, ...]

    @property
    def ultimo(self) -> Tramo:
        return self.tramos[-1]


def _microsegundos(intervalo: timedelta) -> int:
    return (intervalo.days * 86_400 + intervalo.seconds) * 1_000_000 + intervalo.microseconds


class _EjeDelTiempo:
    """Del instante a su lugar entre 0 y ``LARGO``. En UTC: restar dos instantes de la misma zona
    daría la diferencia de reloj (con un cambio de horario, una hora de más o de menos)."""

    def __init__(self, desde: datetime, hasta: datetime) -> None:
        self.inicio = desde.astimezone(UTC)
        self.tramo = _microsegundos(hasta.astimezone(UTC) - self.inicio)

    def x(self, instante: datetime) -> int:
        if self.tramo <= 0:
            return 0
        avance = _microsegundos(instante.astimezone(UTC) - self.inicio) * LARGO // self.tramo
        return max(0, min(LARGO, avance))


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


def _etiqueta(serie: SeriePrecios | SerieDisponibilidad) -> str:
    comercio = serie.comercio.texto
    return f"{comercio} · {serie.sucursal}" if serie.sucursal else comercio


# --- Eje de los precios --------------------------------------------------------------------------


def _paso(tramo: Decimal) -> Decimal:
    """El paso cómodo de leer (1, 2, 2.5 o 5 por una potencia de diez) que parte ``tramo`` en
    cinco o menos."""
    crudo = tramo / 5
    unidad = Decimal(1).scaleb(crudo.adjusted())
    return next(
        m * unidad
        for m in (Decimal(1), Decimal(2), Decimal("2.5"), Decimal(5), Decimal(10))
        if crudo <= m * unidad
    )


def _marcas_de_precio(menor: Decimal, mayor: Decimal) -> list[Decimal]:
    """Las marcas del eje, de abajo a arriba. Arranca en cero si algún precio baja a la mitad del
    mayor o más, para que la baja se vea de su tamaño; si no, cerca del menor."""
    piso = Decimal(0) if menor == mayor or menor * 2 <= mayor else menor
    if mayor - piso <= 0:
        return [Decimal(0), Decimal(1)]
    paso = _paso(mayor - piso)
    marcas = [piso // paso * paso]
    while marcas[-1] < mayor:
        marcas.append(marcas[-1] + paso)
    return marcas


def _textos_de_precio(marcas: list[Decimal]) -> list[str]:
    """``$50`` si ninguna marca lleva centavos; si no, todas con ellos."""
    textos = [Monto.de(m).texto for m in marcas]
    if all(t.endswith(".00") for t in textos):
        return [t.removesuffix(".00") for t in textos]
    return textos


# --- Precio por publicación ----------------------------------------------------------------------


def _trazo(puntos: tuple[Punto, ...]) -> str:
    primero, *resto = puntos
    return f"M{primero.x},{primero.y}" + "".join(f"H{p.x}V{p.y}" for p in resto)


def grafica_de_precios(
    series: tuple[SeriePrecios, ...],
    referencias: ReferenciasLeidas | None,
    desde: datetime,
    hasta: datetime,
) -> Grafica | None:
    """El modelo de la gráfica, o ``None`` si ninguna serie trae puntos.

    El eje horizontal va de ``desde`` a ``hasta`` (lineal por su instante UTC; las fechas cortas
    salen en la zona de ``desde`` y ``hasta``). El vertical abarca los precios de los puntos y las
    referencias presentes, el mayor arriba, con marcas cómodas de leer (``_marcas_de_precio``)."""
    if not any(s.puntos for s in series):
        return None
    presentes: list[tuple[str, str, Monto]] = []
    if referencias is not None:
        for campo, nombre, corto in _REFERENCIAS:
            monto = getattr(referencias, campo)
            if monto is not None:
                presentes.append((nombre, corto, monto))

    valores = [p.precio.valor for s in series for p in s.puntos] + [
        m.valor for _, _, m in presentes
    ]
    marcas = _marcas_de_precio(min(valores), max(valores))
    base, tope = marcas[0], marcas[-1]
    eje = _EjeDelTiempo(desde, hasta)

    def y_de(valor: Decimal) -> int:
        return ARRIBA + int((tope - valor) * (ABAJO - ARRIBA) / (tope - base))

    hechas: list[Serie] = []
    lineas: list[str] = []
    for n, serie in enumerate(series):
        if not serie.puntos:
            continue
        ordenados = sorted(serie.puntos, key=lambda p: p.observada.utc)
        puntos = tuple(
            Punto(
                eje.x(p.observada.utc),
                y_de(p.precio.valor),
                p.precio.texto,
                p.observada.texto,
                p.liquidacion is True,
            )
            for p in ordenados
        )
        etiqueta, ultimo = _etiqueta(serie), puntos[-1]
        hechas.append(
            Serie(
                etiqueta=etiqueta,
                clase=f"serie-{n % SERIES_DISTINTAS + 1}",
                puntos=puntos,
                trazo=_trazo(puntos),
                ultimo=ultimo.precio,
                densa=len(puntos) > PUNTOS_A_LA_VISTA,
                etiqueta_y=ultimo.y,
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
        [s.etiqueta_y for s in hechas] + [y_de(m.valor) for _, _, m in lineas_ref], ARRIBA, ABAJO
    )
    hechas = [
        Serie(s.etiqueta, s.clase, s.puntos, s.trazo, s.ultimo, s.densa, y)
        for s, y in zip(hechas, derechas, strict=False)
    ]
    hechas_ref = tuple(
        Referencia(nombre, corto, monto.texto, y_de(monto.valor), y)
        for (nombre, corto, monto), y in zip(lineas_ref, derechas[len(hechas) :], strict=True)
    )
    dias = eje.tramo // (86_400 * 1_000_000)
    return Grafica(
        titulo=f"Precio por comercio, {dias} días",
        descripcion=" ".join(lineas),
        series=tuple(hechas),
        referencias=hechas_ref,
        marcas_y=tuple(
            MarcaY(t, y_de(m)) for t, m in zip(_textos_de_precio(marcas), marcas, strict=True)
        ),
        marcas_x=_marcas_de_fecha(desde, hasta),
    )


def _marcas_de_fecha(desde: datetime, hasta: datetime) -> tuple[MarcaX, ...]:
    """El principio, el fin y los cuartos del rango, sin repetir una fecha."""
    marcas: list[MarcaX] = []
    vistas: set[str] = set()
    paso = (hasta.astimezone(UTC) - desde.astimezone(UTC)) / _MARCAS_X
    for n in range(_MARCAS_X + 1):
        cuando = hasta if n == _MARCAS_X else (desde.astimezone(UTC) + paso * n)
        texto = _fecha_corta(cuando.astimezone(desde.tzinfo))
        if texto in vistas:
            continue
        vistas.add(texto)
        ancla = {0: "inicio", _MARCAS_X: "fin"}.get(n, "medio")
        marcas.append(MarcaX(texto, _lugar(LARGO * n // _MARCAS_X), ancla, n % 2 == 0))
    return tuple(marcas)


# --- Disponibilidad en el tiempo -----------------------------------------------------------------


def franjas_de_disponibilidad(
    series: tuple[SerieDisponibilidad, ...], desde: datetime, hasta: datetime
) -> tuple[Franja, ...]:
    """Una franja por publicación con puntos: las lecturas seguidas con el mismo estado son un
    tramo, que llega hasta la primera lectura del siguiente. El último acaba en su última
    lectura: lo de después no se sabe."""
    eje = _EjeDelTiempo(desde, hasta)
    franjas = []
    for serie in series:
        puntos = sorted(serie.puntos, key=lambda d: d.observada.utc)
        if not puntos:
            continue
        grupos: list[list] = []
        for punto in puntos:
            if grupos and grupos[-1][-1].estado == punto.estado:
                grupos[-1].append(punto)
            else:
                grupos.append([punto])
        tramos = []
        for n, grupo in enumerate(grupos):
            fin = grupos[n + 1][0] if n + 1 < len(grupos) else grupo[-1]
            x = eje.x(grupo[0].observada.utc)
            largo = max(eje.x(fin.observada.utc) - x, LARGO // 100)  # una sola lectura se ve
            x = min(x, LARGO - largo)
            tramos.append(
                Tramo(
                    estado=grupo[0].estado,
                    desde=grupo[0].observada,
                    hasta=grupo[-1].observada,
                    lecturas=len(grupo),
                    lugar=_lugar(x),
                    largo=_lugar(largo),
                )
            )
        franjas.append(Franja(_etiqueta(serie), tuple(tramos)))
    return tuple(franjas)
