"""Pruebas de T48 (48.1) de req-2026-0001-c-tablero con la forma de DEC-360: el modelo de las
gráficas de la ficha (CMP-39), el precio por publicación y la disponibilidad en el tiempo.

Series y referencias armadas a mano con datos sintéticos; nada consulta comercios.
"""

import ast
import datetime as dt
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from oip.catalogos import EstadoDisponibilidad
from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import (
    DisponibilidadLeida,
    PuntoPrecio,
    ReferenciasLeidas,
    SerieDisponibilidad,
    SeriePrecios,
)
from oip.web import grafica as modulo
from oip.web.grafica import (
    ABAJO,
    ALTO,
    ARRIBA,
    LARGO,
    PUNTOS_A_LA_VISTA,
    franjas_de_disponibilidad,
    grafica_de_precios,
)

UTC = dt.UTC
HASTA = dt.datetime(2026, 11, 18, 17, 0, tzinfo=UTC)
DESDE = HASTA - dt.timedelta(days=60)
ZONA = "America/Tijuana"
FUENTE = Path(modulo.__file__)


def _punto(dias_antes: float, precio: str, liquidacion: bool | None = None) -> PuntoPrecio:
    cuando = HASTA - dt.timedelta(days=dias_antes)
    return PuntoPrecio(
        id_observacion=UUID(int=int(dias_antes * 1000) + 1),
        observada=Momento.desde(cuando, ZONA, HASTA),
        precio=Monto.de(Decimal(precio)),
        antes=None,
        liquidacion=liquidacion,
        vendedor=None,
        condicion=None,
    )


def _serie(n: int, *puntos: PuntoPrecio, comercio="tienda-prueba", sucursal="tp-01"):
    return SeriePrecios(UUID(int=n), Codigo.de_comercio(comercio), sucursal, tuple(puntos))


def _referencias(**montos: str) -> ReferenciasLeidas:
    campos = {
        "precio_habitual": None,
        "fuente_precio_habitual": None,
        "episodio_inicio": None,
        "episodio_valor_congelado": None,
        "precio_mercado_hoy": None,
        "msrp": None,
        "minimo_60_dias_amazon": None,
        "precio_venta_amazon": None,
        "valor_referencia_usados": None,
    }
    campos.update({k: Monto.de(Decimal(v)) for k, v in montos.items()})
    return ReferenciasLeidas(**campos)


TRES = _referencias(
    precio_habitual="119.00", precio_mercado_hoy="112.50", minimo_60_dias_amazon="109.00"
)


def _todos_los_numeros(g):
    for s in g.series:
        yield s.etiqueta_y
        for p in s.puntos:
            yield from (p.x, p.y, p.largo_del_globo)
    for r in g.referencias:
        yield from (r.y, r.texto_y)
    for m in g.marcas_y:
        yield m.y
    yield from (g.largo, g.alto)


def test_sin_puntos_no_hay_grafica():
    assert grafica_de_precios((), TRES, DESDE, HASTA) is None
    assert grafica_de_precios((_serie(1),), TRES, DESDE, HASTA) is None


def test_los_puntos_van_en_orden_de_tiempo_y_dentro_del_lienzo():
    serie = _serie(1, _punto(1, "30.00"), _punto(50, "40.00"), _punto(20, "35.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    puntos = g.series[0].puntos
    xs = [p.x for p in puntos]
    assert xs == sorted(xs) and len(set(xs)) == 3
    assert all(0 <= p.x <= LARGO and ARRIBA <= p.y <= ABAJO for p in puntos)
    assert [p.precio for p in puntos] == ["$40.00", "$35.00", "$30.00"]
    # El lugar es el mismo x, en porcentaje del ancho: 10 de 60 días.
    assert (puntos[0].x, puntos[0].lugar) == (1666, "16.66%")
    assert g.series[0].ultimo == "$30.00"


def test_el_trazo_va_en_escalones_porque_el_precio_vale_hasta_la_siguiente_lectura():
    serie = _serie(1, _punto(50, "40.00"), _punto(20, "35.00"), _punto(1, "30.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    a, b, c = g.series[0].puntos
    assert g.series[0].trazo == f"M{a.x},{a.y}H{b.x}V{b.y}H{c.x}V{c.y}"


def test_los_extremos_del_rango_van_a_los_bordes():
    serie = _serie(1, _punto(60, "10.00"), _punto(0, "20.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    primero, ultimo = g.series[0].puntos
    assert (primero.lugar, ultimo.lugar) == ("0.00%", "100.00%")
    assert ultimo.y == ARRIBA  # $20 es la marca más alta


def test_el_precio_menor_va_abajo_y_el_mayor_arriba():
    serie = _serie(1, _punto(3, "50.00"), _punto(2, "20.00"), _punto(1, "35.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    por_precio = {p.precio: p.y for p in g.series[0].puntos}
    assert por_precio["$50.00"] < por_precio["$35.00"] < por_precio["$20.00"]


def test_todos_los_numeros_del_modelo_son_int():
    serie = _serie(1, _punto(1.37, "29.99"), _punto(7.71, "33.33", True))
    g = grafica_de_precios((serie,), TRES, DESDE, HASTA)
    assert all(type(v) is int for v in _todos_los_numeros(g))


@pytest.mark.parametrize(
    ("precios", "marcas"),
    [
        # Una baja grande se ve de su tamaño: el eje arranca en cero.
        (("22.00", "119.00"), ["$0", "$25", "$50", "$75", "$100", "$125"]),
        (("99.00", "1499.00"), ["$0", "$500", "$1,000", "$1,500"]),
        # Precios parecidos: el eje se acerca a ellos.
        (("101.00", "119.00"), ["$100", "$105", "$110", "$115", "$120"]),
        (("10.10", "10.60"), ["$10.10", "$10.20", "$10.30", "$10.40", "$10.50", "$10.60"]),
    ],
)
def test_las_marcas_del_eje_son_montos_comodos_de_leer(precios, marcas):
    puntos = [_punto(n + 1, p) for n, p in enumerate(precios)]
    g = grafica_de_precios((_serie(1, *puntos),), None, DESDE, HASTA)
    assert [m.texto for m in g.marcas_y] == marcas
    assert g.marcas_y[0].y == ABAJO and g.marcas_y[-1].y == ARRIBA
    ys = [m.y for m in g.marcas_y]
    assert ys == sorted(ys, reverse=True)


def test_las_fechas_del_eje_van_en_los_cuartos_del_rango():
    g = grafica_de_precios((_serie(1, _punto(1, "20.00")),), None, DESDE, HASTA)
    assert [(m.texto, m.lugar, m.ancla, m.principal) for m in g.marcas_x] == [
        ("19 sep", "0.00%", "inicio", True),
        ("4 oct", "25.00%", "medio", False),
        ("19 oct", "50.00%", "medio", True),
        ("3 nov", "75.00%", "medio", False),
        ("18 nov", "100.00%", "fin", True),
    ]
    # Un rango de un día no repite la fecha.
    corto = grafica_de_precios(
        (_serie(1, _punto(0, "20.00")),), None, HASTA - dt.timedelta(hours=8), HASTA
    )
    assert [m.texto for m in corto.marcas_x] == ["18 nov"]


def test_tres_referencias_dan_tres_lineas_con_su_nombre():
    serie = _serie(1, _punto(2, "22.00"))
    g = grafica_de_precios((serie,), TRES, DESDE, HASTA)
    assert [(r.nombre, r.corto, r.monto) for r in g.referencias] == [
        ("Precio habitual", "Habitual", "$119.00"),
        ("Precio de mercado hoy", "Mercado hoy", "$112.50"),
        ("Mínimo de 60 días en Amazon", "Mín. 60 días Amazon", "$109.00"),
    ]
    assert g.referencias[0].y < g.referencias[1].y < g.referencias[2].y


def test_referencias_con_el_mismo_monto_comparten_linea():
    refs = _referencias(precio_habitual="119.00", precio_mercado_hoy="119.00")
    g = grafica_de_precios((_serie(1, _punto(1, "20.00")),), refs, DESDE, HASTA)
    (linea,) = g.referencias
    assert linea.nombre == "Precio habitual y Precio de mercado hoy"
    assert linea.corto == "Habitual / Mercado hoy"
    assert "Precio habitual (última evaluación): $119.00." in g.descripcion
    assert "Precio de mercado hoy (última evaluación): $119.00." in g.descripcion


def test_sin_referencias_no_hay_lineas_y_la_msrp_no_se_pinta():
    g = grafica_de_precios((_serie(1, _punto(1, "20.00")),), None, DESDE, HASTA)
    assert g.referencias == ()
    solo_msrp = grafica_de_precios(
        (_serie(1, _punto(1, "20.00")),), _referencias(msrp="149.00"), DESDE, HASTA
    )
    assert solo_msrp.referencias == () and solo_msrp.marcas_y == g.marcas_y


@pytest.mark.parametrize(
    "puntos",
    [
        (_punto(1, "25.00"),),
        (_punto(3, "25.00"), _punto(2, "25.00"), _punto(1, "25.00")),
        (_punto(1, "0.00"),),
    ],
)
def test_un_solo_punto_o_precios_iguales_no_dividen_entre_cero(puntos):
    g = grafica_de_precios((_serie(1, *puntos),), None, DESDE, HASTA)
    assert len({p.y for p in g.series[0].puntos}) == 1
    assert g.marcas_y[0].texto == "$0" and all(ARRIBA <= p.y <= ABAJO for p in g.series[0].puntos)


def test_un_rango_vacio_no_divide_entre_cero():
    g = grafica_de_precios((_serie(1, _punto(0, "25.00")),), None, HASTA, HASTA)
    assert g.series[0].puntos[0].x == 0 and g.titulo == "Precio por comercio, 0 días"


def test_la_serie_siete_vuelve_a_la_clase_uno_y_la_etiqueta_lleva_la_sucursal():
    series = tuple(_serie(n, _punto(1, f"{10 + n}.00"), sucursal=f"s{n}") for n in range(7))
    g = grafica_de_precios(series, None, DESDE, HASTA)
    assert [s.clase for s in g.series] == [f"serie-{n}" for n in (1, 2, 3, 4, 5, 6, 1)]
    assert g.series[0].etiqueta == "tienda-prueba · s0"
    sin_sucursal = grafica_de_precios(
        (_serie(1, _punto(1, "9.00"), comercio="homedepot", sucursal=None),), None, DESDE, HASTA
    )
    assert sin_sucursal.series[0].etiqueta == "Home Depot"


def test_una_serie_sin_puntos_no_se_pinta_y_las_demas_conservan_su_color():
    vacia = _serie(1)
    g = grafica_de_precios((vacia, _serie(2, _punto(1, "20.00"))), None, DESDE, HASTA)
    assert [s.clase for s in g.series] == ["serie-2"]


def test_las_etiquetas_del_margen_derecho_no_se_enciman():
    for precio in ("20.00", "0.10", "99.00"):
        series = tuple(_serie(n, _punto(1, precio), sucursal=f"s{n}") for n in range(3))
        refs = _referencias(precio_habitual="20.01", precio_mercado_hoy="100.00")
        g = grafica_de_precios(series, refs, DESDE, HASTA)
        ys = sorted([s.etiqueta_y for s in g.series] + [r.texto_y for r in g.referencias])
        assert all(b - a >= 16 for a, b in zip(ys, ys[1:], strict=False)), precio
        assert all(ARRIBA <= y <= ABAJO for y in ys), precio


def test_con_muchos_puntos_solo_se_ven_al_senalarlos():
    pocos = _serie(1, *(_punto(n, "20.00") for n in range(PUNTOS_A_LA_VISTA)))
    muchos = _serie(2, *(_punto(n, "30.00") for n in range(PUNTOS_A_LA_VISTA + 1)))
    g = grafica_de_precios((pocos, muchos), None, DESDE, HASTA)
    assert [s.densa for s in g.series] == [False, True]


def test_la_liquidacion_se_marca_por_punto():
    serie = _serie(1, _punto(2, "35.00", False), _punto(1, "27.00", True), _punto(0, "28.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    assert [p.liquidacion for p in g.series[0].puntos] == [False, True, False]
    assert g.series[0].puntos[1].texto.endswith("(liquidación)")
    assert "$27.00 · " in g.series[0].puntos[1].texto


def test_el_titulo_y_la_descripcion_traen_los_valores():
    a = _serie(1, _punto(10, "35.00"), _punto(5, "27.00"), _punto(1, "30.00"))
    b = _serie(2, _punto(3, "105.00"), comercio="tienda-prueba-2", sucursal=None)
    g = grafica_de_precios((a, b), TRES, DESDE, HASTA)
    assert g.titulo == "Precio por comercio, 60 días"
    ultimo = a.puntos[-1].observada.texto
    assert (
        f"tienda-prueba · tp-01: 3 puntos; menor $27.00, mayor $35.00; último $30.00 el {ultimo}."
        in g.descripcion
    )
    assert "tienda-prueba-2: 1 punto; menor $105.00, mayor $105.00; último $105.00" in g.descripcion
    for texto in ("Precio habitual", "$119.00", "$112.50", "Mínimo de 60 días en Amazon"):
        assert texto in g.descripcion


def test_con_cambio_de_horario_el_rango_sigue_siendo_de_60_dias():
    from zoneinfo import ZoneInfo

    zona = ZoneInfo(ZONA)  # 1 nov 2026: termina el horario de verano en Tijuana
    g = grafica_de_precios(
        (_serie(1, _punto(60, "10.00"), _punto(0, "20.00")),),
        None,
        DESDE.astimezone(zona),
        HASTA.astimezone(zona),
    )
    assert g.titulo == "Precio por comercio, 60 días"
    assert [p.x for p in g.series[0].puntos] == [0, LARGO]
    assert (g.marcas_x[0].texto, g.marcas_x[-1].texto) == ("19 sep", "18 nov")
    assert g.alto == ALTO


# --- Disponibilidad en el tiempo -----------------------------------------------------------------


def _lectura(dias_antes: float, estado: EstadoDisponibilidad) -> DisponibilidadLeida:
    cuando = HASTA - dt.timedelta(days=dias_antes)
    return DisponibilidadLeida(
        estado=Codigo.de(estado.value),
        cantidad=None,
        alcance=None,
        agregar_al_carrito=None,
        sucursal=None,
        observada=Momento.desde(cuando, ZONA, HASTA),
    )


def _disponibilidad(n: int, *puntos: DisponibilidadLeida) -> SerieDisponibilidad:
    return SerieDisponibilidad(UUID(int=n), Codigo.de_comercio("tienda-prueba"), "tp-01", puntos)


HAY, SE_AGOTO = EstadoDisponibilidad.IN_STOCK, EstadoDisponibilidad.OUT_OF_STOCK


def test_las_lecturas_seguidas_con_el_mismo_estado_son_un_tramo():
    serie = _disponibilidad(
        1,
        _lectura(6, SE_AGOTO),  # desordenadas a propósito
        _lectura(60, HAY),
        _lectura(30, HAY),
        _lectura(12, SE_AGOTO),
    )
    (franja,) = franjas_de_disponibilidad((serie,), DESDE, HASTA)
    assert franja.etiqueta == "tienda-prueba · tp-01"
    hay, agotado = franja.tramos
    assert (hay.estado.codigo, hay.lecturas) == ("in_stock", 2)
    assert (agotado.estado.codigo, agotado.lecturas) == ("out_of_stock", 2)
    # Cada tramo llega hasta la primera lectura del siguiente; el último, a su última lectura.
    assert (hay.lugar, hay.largo) == ("0.00%", "80.00%")
    assert (agotado.lugar, agotado.largo) == ("80.00%", "10.00%")
    assert franja.ultimo is agotado


def test_una_sola_lectura_se_ve_y_no_se_sale_por_la_derecha():
    (franja,) = franjas_de_disponibilidad((_disponibilidad(1, _lectura(0, HAY)),), DESDE, HASTA)
    (tramo,) = franja.tramos
    assert (tramo.lugar, tramo.largo, tramo.lecturas) == ("99.00%", "1.00%", 1)


def test_una_publicacion_sin_lecturas_no_lleva_franja():
    assert franjas_de_disponibilidad((_disponibilidad(1),), DESDE, HASTA) == ()


# --- El módulo -----------------------------------------------------------------------------------


def test_grafica_py_no_usa_float_round_ni_quantize_ni_importa_la_web():
    arbol = ast.parse(FUENTE.read_text("utf-8"))
    nombres = {n.id for n in ast.walk(arbol) if isinstance(n, ast.Name)}
    atributos = {n.attr for n in ast.walk(arbol) if isinstance(n, ast.Attribute)}
    assert not {"float", "round"} & nombres
    assert "quantize" not in atributos and "quantize" not in nombres
    constantes = [n.value for n in ast.walk(arbol) if isinstance(n, ast.Constant)]
    assert not any(isinstance(c, float) for c in constantes)
    importados = set()
    for n in ast.walk(arbol):
        if isinstance(n, ast.Import):
            importados |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            importados.add(n.module.split(".")[0])
    assert not importados & {"jinja2", "fastapi", "starlette", "markupsafe"}
