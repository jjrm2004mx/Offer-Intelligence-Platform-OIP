"""Pruebas de T42 de req-2026-0001-c-tablero: columnas y CSV (CMP-31, CMP-37; CTR-10).

Datos sintéticos de ``lectura_datos``; nada consulta comercios.
"""

import csv
import dataclasses
import io
from decimal import Decimal

import pytest

from lectura_datos import AL, B1, B5
from oip.lectura import textos
from oip.lectura.columnas import (
    COLUMNAS_CARGAS,
    COLUMNAS_EVALUACIONES,
    COLUMNAS_RECHAZOS,
    COLUMNAS_REVISION,
    celdas_csv,
    encabezados_csv,
)
from oip.lectura.columnas import textos as textos_de_columnas
from oip.lectura.csv import BOM, a_csv
from oip.lectura.filtros import (
    ORDEN_EVALUACIONES,
    ORDEN_REVISION,
    FiltroEvaluaciones,
    FiltroRevision,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Monto
from test_lectura_contrato import _lectura_de

ENCABEZADOS_EVALUACIONES = [
    "Producto",
    "Comercio",
    "Sucursal",
    "Precio",
    "Descuento real",
    "Resultado",
    "Nivel",
    "Canal del nivel",
    "Canal elegido",
    "Amazon estado o nivel",
    "Amazon margen ajustado",
    "Amazon rendimiento mensual",
    "Amazon unidades",
    "Amazon ganancia total",
    "Venta local estado o nivel",
    "Venta local margen ajustado",
    "Venta local rendimiento mensual",
    "Venta local unidades",
    "Venta local ganancia total",
    "Calidad del precio",
    "Confianza",
    "Motivo principal",
    "Observada",
    "Evaluada",
    "Ya no recomendada",
    # T60 (CTR-19): estado de viaje y de aviso.
    "Viaje recomendación",
    "Viaje motivo",
    "Viaje espera hasta",
    "Aviso decisión",
    "Aviso estado",
]


@pytest.fixture(scope="module")
def lectura():
    generador = _lectura_de("memoria")
    yield next(generador)
    generador.close()


@pytest.fixture(scope="module")
def b1(lectura):
    pagina = lectura.consultas.evaluaciones(
        FiltroEvaluaciones(vista="historial"), ORDEN_EVALUACIONES, PedidoDePagina(50), AL
    )
    return next(f for f in pagina.filas if f.id == B1)


@pytest.fixture(scope="module")
def b5(lectura):
    pagina = lectura.consultas.revision_manual(
        FiltroRevision(), ORDEN_REVISION, PedidoDePagina(5), AL
    )
    return next(f for f in pagina.filas if f.id == B5)


def _leer(contenido: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(contenido.decode("utf-8-sig"), newline="")))


def _celda(fila, encabezado: str, columnas=COLUMNAS_EVALUACIONES) -> str:
    return celdas_csv(columnas, fila)[encabezados_csv(columnas).index(encabezado)]


def test_el_csv_lleva_bom_utf8_y_los_encabezados_aplanados(b1):
    contenido = a_csv(COLUMNAS_EVALUACIONES, [b1])
    assert contenido.startswith(BOM.encode("utf-8"))
    encabezados, *filas = _leer(contenido)
    assert encabezados == ENCABEZADOS_EVALUACIONES == encabezados_csv(COLUMNAS_EVALUACIONES)
    assert len(filas) == 1 and len(filas[0]) == len(encabezados)


def test_los_encabezados_de_las_demas_listas(b5):
    assert encabezados_csv(COLUMNAS_REVISION)[:4] == ["Producto", "Comercio", "Sucursal", "Precio"]
    assert "Qué la resolvería" in encabezados_csv(COLUMNAS_REVISION)
    assert encabezados_csv(COLUMNAS_CARGAS)[-1] == "Versión de la configuración"
    assert encabezados_csv(COLUMNAS_RECHAZOS) == [
        "Renglón",
        "Tipo de registro",
        "Motivo",
        "Campo",
        "Qué significa",
    ]
    assert len(celdas_csv(COLUMNAS_REVISION, b5)) == len(encabezados_csv(COLUMNAS_REVISION))


def test_las_cifras_van_con_su_valor_guardado_sin_formato(b1):
    assert _celda(b1, "Amazon ganancia total") == "134.19"
    assert _celda(b1, "Precio") == "29.00"
    assert _celda(b1, "Descuento real") == str(b1.descuento_real.valor)
    assert "%" not in _celda(b1, "Descuento real")
    assert _celda(b1, "Amazon unidades") == "3"
    assert _celda(b1, "Ya no recomendada") == "no"
    assert _celda(b1, "Evaluada").endswith("Z") and _celda(b1, "Evaluada").startswith("2026-")


def test_un_negativo_va_sin_apostrofo(b1):
    fila = dataclasses.replace(b1, precio=Monto(Decimal("-9.21"), "−$9.21"))
    assert _celda(fila, "Precio") == "-9.21"
    assert _leer(a_csv(COLUMNAS_EVALUACIONES, [fila]))[1][3] == "-9.21"


@pytest.mark.parametrize("inicio", ["=", "+", "-", "@", "\t", "\r"])
def test_un_texto_que_parece_formula_lleva_apostrofo(b1, inicio):
    fila = dataclasses.replace(b1, producto=f"{inicio}SUMA(A1)", sucursal=f"{inicio}x")
    celdas = _leer(a_csv(COLUMNAS_EVALUACIONES, [fila]))[1]
    assert celdas[0] == f"'{inicio}SUMA(A1)"
    assert celdas[2] == f"'{inicio}x"


def test_un_texto_normal_no_cambia(b1):
    assert _celda(b1, "Producto") == b1.producto and not b1.producto.startswith("'")


def test_none_es_celda_vacia_y_una_tupla_une_los_textos_con_punto_y_coma(b1, b5):
    sin_datos = dataclasses.replace(b1, sucursal=None, precio=None, amazon=None, confianza=None)
    assert _celda(sin_datos, "Sucursal") == ""
    assert _celda(sin_datos, "Precio") == ""
    assert _celda(sin_datos, "Amazon ganancia total") == ""
    assert _celda(sin_datos, "Amazon estado o nivel") == ""
    doble = dataclasses.replace(b5, motivos=(b5.motivo_principal, b5.motivo_principal))
    assert _celda(b5, "Canales por revisar", COLUMNAS_REVISION) == "; ".join(
        c.texto for c in b5.canales_por_revisar
    )
    assert _celda(doble, "Otros motivos", COLUMNAS_REVISION) == ""


def test_estado_o_nivel_usa_el_nivel_y_si_no_el_estado(b1):
    assert _celda(b1, "Amazon estado o nivel") == b1.amazon.nivel.texto
    sin_nivel = dataclasses.replace(b1.amazon, nivel=None)
    assert _celda(dataclasses.replace(b1, amazon=sin_nivel), "Amazon estado o nivel") == (
        b1.amazon.estado.texto
    )


def test_los_textos_de_pantalla_dan_raya_cuando_falta_el_dato(b1, b5):
    sin_precio = dataclasses.replace(b1, precio=None, sucursal=None)
    celdas = textos_de_columnas(COLUMNAS_EVALUACIONES, sin_precio)
    assert celdas[3] == celdas[2] == textos.AUSENTE == "—"
    sin_resolucion = dataclasses.replace(b5, que_la_resolveria=None, precio=None)
    pantalla = textos_de_columnas(COLUMNAS_REVISION, sin_resolucion)
    assert pantalla[encabezados_csv(COLUMNAS_REVISION).index("Qué la resolvería")] == "—"
    assert pantalla[3] == "—"


def test_los_textos_de_pantalla_son_los_ya_formateados(b1):
    celdas = textos_de_columnas(COLUMNAS_EVALUACIONES, b1)
    assert celdas[3] == "$29.00" and celdas[4] == "75.6 %"
    assert celdas[ENCABEZADOS_EVALUACIONES.index("Amazon ganancia total")] == "$134.19"
    assert celdas[ENCABEZADOS_EVALUACIONES.index("Ya no recomendada")] == "no"
    assert all(isinstance(c, str) for c in celdas)
