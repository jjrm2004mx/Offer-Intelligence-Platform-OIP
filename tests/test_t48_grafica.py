"""Pruebas de T48 (48.1) de req-2026-0001-c-tablero: el modelo de la gráfica de precio (CMP-39).

Series y referencias armadas a mano con datos sintéticos; nada consulta comercios.
"""

import ast
import datetime as dt
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import PuntoPrecio, ReferenciasLeidas, SeriePrecios
from oip.web import grafica as modulo
from oip.web.grafica import ALTO, ANCHO, grafica_de_precios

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


def _todas_las_coordenadas(g):
    for s in g.series:
        yield s.etiqueta_x
        yield s.etiqueta_y
        for p in s.puntos:
            yield p.x
            yield p.y
    for r in g.referencias:
        yield r.y
        yield r.texto_y
    for m in (*g.marcas_x, *g.marcas_y):
        yield m.posicion
        yield m.texto_en
    yield from (g.izquierda, g.derecha, g.arriba, g.abajo, g.ancho, g.alto)


def test_sin_puntos_no_hay_grafica():
    assert grafica_de_precios((), TRES, DESDE, HASTA) is None
    assert grafica_de_precios((_serie(1),), TRES, DESDE, HASTA) is None


def test_los_x_crecen_con_el_tiempo_y_quedan_dentro_del_lienzo():
    serie = _serie(1, _punto(1, "30.00"), _punto(50, "40.00"), _punto(20, "35.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    xs = [p.x for p in g.series[0].puntos]
    assert xs == sorted(xs) and len(set(xs)) == 3
    assert all(g.izquierda <= x <= g.derecha for x in xs)
    assert all(g.arriba <= p.y <= g.abajo for p in g.series[0].puntos)
    assert [p.precio for p in g.series[0].puntos] == ["$40.00", "$35.00", "$30.00"]
    assert g.series[0].polilinea == " ".join(f"{p.x},{p.y}" for p in g.series[0].puntos)
    assert g.viewbox == f"0 0 {ANCHO} {ALTO}" == "0 0 720 260"
    assert (g.izquierda, g.derecha, g.arriba, g.abajo) == (72, 560, 16, 228)


def test_los_extremos_del_rango_van_a_los_bordes():
    serie = _serie(1, _punto(60, "10.00"), _punto(0, "20.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    primero, ultimo = g.series[0].puntos
    assert (primero.x, primero.y) == (g.izquierda, g.abajo)
    assert (ultimo.x, ultimo.y) == (g.derecha, g.arriba)


def test_el_precio_menor_va_abajo_y_el_mayor_arriba():
    serie = _serie(1, _punto(3, "50.00"), _punto(2, "20.00"), _punto(1, "35.00"))
    g = grafica_de_precios((serie,), None, DESDE, HASTA)
    por_precio = {p.precio: p.y for p in g.series[0].puntos}
    assert por_precio["$20.00"] == g.abajo and por_precio["$50.00"] == g.arriba
    assert por_precio["$50.00"] < por_precio["$35.00"] < por_precio["$20.00"]


def test_todas_las_coordenadas_son_int():
    serie = _serie(1, _punto(1.37, "29.99"), _punto(7.71, "33.33", True))
    g = grafica_de_precios((serie,), TRES, DESDE, HASTA)
    assert all(type(v) is int for v in _todas_las_coordenadas(g))


def test_las_marcas_del_eje_y_son_los_valores_reales_sin_repetir():
    serie = _serie(1, _punto(2, "22.00"), _punto(1, "119.00"))
    g = grafica_de_precios((serie,), TRES, DESDE, HASTA)
    # Mayor ($119.00, también precio habitual), las otras dos referencias y el menor.
    assert [m.texto for m in g.marcas_y] == ["$119.00", "$112.50", "$109.00", "$22.00"]
    assert g.marcas_y[0].posicion == g.arriba and g.marcas_y[-1].posicion == g.abajo
    assert [m.texto for m in g.marcas_x] == ["19 sep", "18 nov"]


def test_tres_referencias_dan_tres_lineas_con_su_nombre():
    serie = _serie(1, _punto(2, "22.00"))
    g = grafica_de_precios((serie,), TRES, DESDE, HASTA)
    assert [r.nombre for r in g.referencias] == [
        "Precio habitual",
        "Precio de mercado hoy",
        "Mínimo de 60 días en Amazon",
    ]
    assert [r.monto for r in g.referencias] == ["$119.00", "$112.50", "$109.00"]
    assert g.referencias[0].y == g.arriba
    assert g.referencias[0].y < g.referencias[1].y < g.referencias[2].y


def test_referencias_con_el_mismo_monto_comparten_linea():
    refs = _referencias(precio_habitual="119.00", precio_mercado_hoy="119.00")
    g = grafica_de_precios((_serie(1, _punto(1, "20.00")),), refs, DESDE, HASTA)
    assert len(g.referencias) == 1
    assert g.referencias[0].nombre == "Precio habitual y Precio de mercado hoy"
    assert "Precio habitual (última evaluación): $119.00." in g.descripcion
    assert "Precio de mercado hoy (última evaluación): $119.00." in g.descripcion


def test_sin_referencias_no_hay_lineas_y_la_msrp_no_se_pinta():
    g = grafica_de_precios((_serie(1, _punto(1, "20.00")),), None, DESDE, HASTA)
    assert g.referencias == ()
    solo_msrp = grafica_de_precios(
        (_serie(1, _punto(1, "20.00")),), _referencias(msrp="149.00"), DESDE, HASTA
    )
    assert solo_msrp.referencias == () and [m.texto for m in solo_msrp.marcas_y] == ["$20.00"]


@pytest.mark.parametrize(
    "puntos",
    [
        (_punto(1, "25.00"),),
        (_punto(3, "25.00"), _punto(2, "25.00"), _punto(1, "25.00")),
    ],
)
def test_un_solo_punto_o_precios_iguales_no_dividen_entre_cero(puntos):
    g = grafica_de_precios((_serie(1, *puntos),), None, DESDE, HASTA)
    medio = g.arriba + (g.abajo - g.arriba) // 2
    assert all(p.y == medio for p in g.series[0].puntos)
    assert [m.texto for m in g.marcas_y] == ["$25.00"]


def test_un_rango_vacio_no_divide_entre_cero():
    g = grafica_de_precios((_serie(1, _punto(0, "25.00")),), None, HASTA, HASTA)
    assert g.series[0].puntos[0].x == g.izquierda and g.titulo == "Precio por comercio, 0 días"


def test_la_serie_siete_vuelve_a_la_clase_uno_y_la_etiqueta_lleva_la_sucursal():
    series = tuple(_serie(n, _punto(1, f"{10 + n}.00"), sucursal=f"s{n}") for n in range(7))
    g = grafica_de_precios(series, None, DESDE, HASTA)
    assert [s.clase for s in g.series] == [f"serie-{n}" for n in (1, 2, 3, 4, 5, 6, 1)]
    assert g.series[0].etiqueta == "tienda-prueba · s0"
    sin_sucursal = grafica_de_precios(
        (_serie(1, _punto(1, "9.00"), comercio="homedepot", sucursal=None),), None, DESDE, HASTA
    )
    assert sin_sucursal.series[0].etiqueta == "Home Depot"


def test_las_etiquetas_del_margen_derecho_no_se_enciman():
    series = tuple(_serie(n, _punto(1, "20.00"), sucursal=f"s{n}") for n in range(3))
    g = grafica_de_precios(series, _referencias(precio_habitual="20.01"), DESDE, HASTA)
    ys = sorted([s.etiqueta_y for s in g.series] + [r.texto_y for r in g.referencias])
    assert all(b - a >= 12 for a, b in zip(ys, ys[1:], strict=False))
    assert all(0 < y <= ALTO for y in ys)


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
    assert [p.x for p in g.series[0].puntos] == [g.izquierda, g.derecha]
    assert [m.texto for m in g.marcas_x] == ["19 sep", "18 nov"]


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
