"""T52: tope levantado y demanda recalibrada en el motor (C10; CMP-48; RNF-4).

Datos sintéticos: sin red, sin base de datos. Reutiliza los contextos de B1 y B2.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

import test_t11_canales as t11
import test_t12_canales as t12
import test_t49_configuracion_v2 as t49
from oip.catalogos import Canal, Categoria, DemandaLocal, EstadoCanal, TipoRegistro
from oip.configuracion import cargar_configuracion_texto
from oip.entradas.capturas import leer_captura
from oip.evaluacion import canales, motor
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.ensamblador import _resultados_reales
from oip.registros.ventas import (
    dias_de_venta,
    dias_por_unidad_recalibrados,
    nivel_recalibrado,
)

D = Decimal
CONFIG = cargar_configuracion_texto(t49._texto_v2(), origen="t52")
RECORDS = CONFIG.contenido.records
DIAS_C10 = (5, 8, 10, 12, 20)


def _resultado(dias: int, *, canal: str = "local", vendido_el: str = "2026-10-10"):
    vendido = dt.date.fromisoformat(vendido_el)
    datos = {
        "evaluationId": str(UUID(int=7)),
        "channel": canal,
        "units": 1,
        "purchasePrice": "80.00",
        "salePrice": "116.10",
        "actualCosts": "9.50",
        "purchasedOn": (vendido - dt.timedelta(days=dias)).isoformat(),
        "soldOn": vendido_el,
    }
    return leer_captura("actual_result", datos, zona=t12.ZONA)


def _b1_con_disponibles(cantidad: int, **cambios) -> ContextoEvaluacion:
    contexto = dataclasses.replace(t11._contexto(), configuracion=CONFIG)
    observacion = contexto.oferta.observacion
    observacion = observacion.model_copy(
        update={"availability": observacion.availability.model_copy(update={"quantity": cantidad})}
    )
    oferta = dataclasses.replace(contexto.oferta, observacion=observacion)
    return dataclasses.replace(contexto, oferta=oferta, **cambios)


def _b2(comparables=None) -> ContextoEvaluacion:
    contexto = t12._contexto_b2(comparables=comparables)
    return dataclasses.replace(contexto, configuracion=CONFIG)


def _unidades(registro, canal: Canal) -> int:
    return next(c for c in registro.canales if c.canal is canal).unidades


# --- CMP-48: funciones puras --------------------------------------------------------------


@pytest.mark.scenario("C10")
@pytest.mark.parametrize(
    ("dias", "esperado"),
    [
        (DIAS_C10, 10),  # mediana de 5, 8, 10, 12, 20
        ((20, 5, 12, 10, 8), 10),  # el orden no importa
        ((5, 8, 10, 12), None),  # menos de 5 ventas: sin cambio
    ],
)
def test_c10_dias_por_unidad_recalibrados_con_5_ventas(dias, esperado):
    assert dias_por_unidad_recalibrados(dias, RECORDS) == esperado


@pytest.mark.parametrize(
    ("dias", "esperado"),
    [
        ((5, 8, 10, 12, 13, 14), 11),  # promedio 11.0
        ((5, 8, 10, 11, 12, 20), 11),  # promedio 10.5 → 11 (mitad hacia arriba)
        ((1, 1, 1, 1, 2, 3), 1),  # promedio 1.0
        ((0, 0, 0, 0, 0), 1),  # mínimo 1
    ],
)
def test_la_mediana_con_numero_par_y_el_redondeo_mitad_hacia_arriba(dias, esperado):
    assert dias_por_unidad_recalibrados(dias, RECORDS) == esperado


def test_la_mediana_se_calcula_con_los_dos_del_medio_de_un_par():
    # Con el mínimo de ventas en 4 el caso de (5, 8, 10, 12) → 9 y (5, 8, 11, 12) → 10 (9.5).
    config = RECORDS.model_copy(
        update={
            "local_recalibration": RECORDS.local_recalibration.model_copy(update={"min_sales": 4})
        }
    )
    assert dias_por_unidad_recalibrados((5, 8, 10, 12), config) == 9
    assert dias_por_unidad_recalibrados((5, 8, 11, 12), config) == 10


@pytest.mark.scenario("C10")
@pytest.mark.parametrize(
    ("dias", "nivel"),
    [
        (1, DemandaLocal.HIGH),
        (10, DemandaLocal.HIGH),
        (11, DemandaLocal.MEDIUM),
        (21, DemandaLocal.MEDIUM),
        (22, DemandaLocal.LOW),
    ],
)
def test_c10_nivel_recalibrado_s26(dias, nivel):
    assert nivel_recalibrado(dias, RECORDS) is nivel


def test_dias_de_venta_es_la_resta_de_fechas():
    assert dias_de_venta(_resultado(12)) == 12


# --- Tope de primera compra ---------------------------------------------------------------


@pytest.mark.scenario("C10")
def test_c10_producto_vendido_levanta_el_tope_de_primera_compra():
    con_tope = motor.evaluar(_b1_con_disponibles(10))
    sin_tope = motor.evaluar(_b1_con_disponibles(10, producto_vendido=True))
    # Con tope: 5 (boosted_units de B1). Levantado: lo que permiten ventas, disponibles y
    # límite por cliente.
    assert _unidades(con_tope, Canal.AMAZON) == 5
    assert _unidades(sin_tope, Canal.AMAZON) == 10
    assert next(c for c in sin_tope.canales if c.canal is Canal.AMAZON).ganancia_total == D(
        "447.30"
    )


@pytest.mark.scenario("C10")
def test_c10_sin_producto_vendido_el_motor_es_el_de_hoy():
    contexto = dataclasses.replace(t11._contexto(), configuracion=CONFIG)
    base = motor.evaluar(contexto)
    explicito = motor.evaluar(dataclasses.replace(contexto, producto_vendido=False))
    assert explicito == base
    assert _unidades(base, Canal.AMAZON) == 3


def test_el_tope_levantado_sigue_limitado_por_los_disponibles():
    registro = motor.evaluar(_b1_con_disponibles(4, producto_vendido=True))
    assert _unidades(registro, Canal.AMAZON) == 4


# --- Demanda local recalibrada ------------------------------------------------------------


@pytest.mark.scenario("C10")
def test_c10_cinco_ventas_locales_dan_10_dias_y_3_ventas_al_mes():
    contexto = _b2()
    assert canales.demanda_y_dias(contexto) == (DemandaLocal.MEDIUM, 14)  # sin recalibrar

    recalibrado = dataclasses.replace(contexto, dias_ventas_locales=DIAS_C10)
    assert canales.demanda_y_dias(recalibrado) == (DemandaLocal.HIGH, 10)

    registro = motor.evaluar(recalibrado)
    local = next(c for c in registro.canales if c.canal is Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.unidades == 3  # 30 ÷ 10 = 3 ventas al mes (antes 2)
    assert local.dias_para_recuperar == 30
    assert local.ganancia_total == D("64.44")


@pytest.mark.scenario("C10")
def test_c10_la_competencia_sigue_bajando_un_nivel():
    muchos = tuple(t12._comparable("135", ciudad="san_diego") for _ in range(12))
    contexto = dataclasses.replace(_b2(comparables=muchos), dias_ventas_locales=DIAS_C10)
    demanda, dias = canales.demanda_y_dias(contexto)
    assert (demanda, dias) == (DemandaLocal.MEDIUM, 10)


def test_con_menos_de_5_ventas_la_demanda_no_cambia():
    contexto = dataclasses.replace(_b2(), dias_ventas_locales=(5, 8, 10, 12))
    assert canales.demanda_y_dias(contexto) == canales.demanda_y_dias(_b2())


def test_ventas_lentas_dejan_la_demanda_en_baja_y_sin_dias():
    contexto = dataclasses.replace(_b2(), dias_ventas_locales=(30,) * 5)
    assert canales.demanda_y_dias(contexto) == (DemandaLocal.LOW, None)
    local = next(c for c in motor.evaluar(contexto).canales if c.canal is Canal.LOCAL)
    assert local.estado is EstadoCanal.CERRADO


# --- Entrada canónica y reproducibilidad (RNF-4) ------------------------------------------


@pytest.mark.scenario("C10")
def test_c10_la_entrada_canonica_sin_resultados_reales_no_cambia():
    texto = _b2().a_json()
    assert "producto_vendido" not in texto
    assert "dias_ventas_locales" not in texto
    assert ContextoEvaluacion.desde_json(texto).a_json() == texto


@pytest.mark.scenario("C10")
def test_c10_con_resultados_reales_la_entrada_los_guarda_y_se_recalcula_igual():
    contexto = dataclasses.replace(_b2(), producto_vendido=True, dias_ventas_locales=DIAS_C10)
    texto = contexto.a_json()
    assert '"producto_vendido":true' in texto
    assert '"dias_ventas_locales":[5,8,10,12,20]' in texto
    releido = ContextoEvaluacion.desde_json(texto)
    assert releido == contexto
    assert motor.evaluar(releido) == motor.evaluar(contexto)


# --- Ensamblador --------------------------------------------------------------------------


class _Repo:
    """Repositorio mínimo: solo lo que lee ``_resultados_reales``."""

    def __init__(self, resultados, evaluaciones, productos):
        self._resultados = resultados
        self._evaluaciones = evaluaciones
        self._productos = productos

    def capturas(self, tipo, *, instante, id_producto=None):
        assert tipo is TipoRegistro.ACTUAL_RESULT
        return tuple(SimpleNamespace(captura=r) for r in self._resultados)

    def leer_evaluacion(self, id_):
        return self._evaluaciones.get(id_)

    def leer_producto(self, id_):
        return self._productos.get(id_)


def _repo_de(resultados):
    # Todas las ventas son de evaluaciones del producto de la oferta, categoría herramientas.
    evaluacion = SimpleNamespace(id_producto=t12.PRODUCTO)
    producto = SimpleNamespace(categoria=Categoria("tools"))
    return _Repo(resultados, {UUID(int=7): evaluacion}, {t12.PRODUCTO: producto})


def _leer(resultados, oferta=None):
    contexto = _b2()
    return _resultados_reales(
        _repo_de(resultados),
        contexto.oferta if oferta is None else oferta,
        t12.INSTANTE,
        SimpleNamespace(configuracion=CONFIG),
    )


@pytest.mark.scenario("C10")
def test_c10_el_ensamblador_llena_los_dos_campos_desde_los_resultados():
    resultados = [_resultado(d, vendido_el=f"2026-10-0{n + 1}") for n, d in enumerate(DIAS_C10)]
    assert _leer(resultados) == (True, DIAS_C10)


def test_el_ensamblador_ignora_ventas_posteriores_al_dia_local_y_de_otros_canales():
    resultados = [
        _resultado(5),
        _resultado(8, canal="amazon"),  # vende por Amazon: cuenta para vendido, no para días
        _resultado(10, vendido_el="2026-10-15"),  # día local posterior al instante (14)
        _resultado(12, vendido_el="2026-10-14"),  # el mismo día local sí cuenta
    ]
    assert _leer(resultados) == (True, (5, 12))


def test_el_ensamblador_sin_resultados_deja_los_valores_por_omision():
    assert _leer([]) == (False, ())


def test_el_ensamblador_no_cuenta_otra_categoria_ni_otro_producto():
    repo = _repo_de([_resultado(5)])
    repo._productos[t12.PRODUCTO] = SimpleNamespace(categoria=Categoria("toys"))
    contexto = _b2()
    leido = _resultados_reales(
        repo, contexto.oferta, t12.INSTANTE, SimpleNamespace(configuracion=CONFIG)
    )
    assert leido == (True, ())  # el producto sí se vendió; los días son de otra categoría

    repo._evaluaciones[UUID(int=7)] = SimpleNamespace(id_producto=UUID(int=99))
    leido = _resultados_reales(
        repo, contexto.oferta, t12.INSTANTE, SimpleNamespace(configuracion=CONFIG)
    )
    assert leido == (False, ())
