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
import test_t21_ensamblador as t21
import test_t49_configuracion_v2 as t49
from oip.catalogos import Canal, DemandaLocal, EstadoCanal, TipoRegistro
from oip.configuracion import cargar_configuracion_texto
from oip.entradas.capturas import leer_captura
from oip.entradas.cargador import cargar
from oip.evaluacion import canales, motor
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.ensamblador import _resultados_reales, evaluar_observacion, recalcular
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

    def __init__(self, resultados, evaluaciones):
        self._resultados = resultados
        self._evaluaciones = evaluaciones

    def capturas(self, tipo, *, instante, id_producto=None):
        assert tipo is TipoRegistro.ACTUAL_RESULT
        return tuple(SimpleNamespace(id=n, captura=r) for n, r in self._resultados)

    def leer_evaluacion(self, id_):
        return self._evaluaciones.get(id_)


def _registro(categoria: str = "tools"):
    """Una evaluación con la forma real (``RegistroEvaluacion``) del producto de la oferta."""
    return motor.evaluar(t12._contexto_b2(categoria=categoria))


def _leer(resultados, evaluaciones=None):
    evaluaciones = {UUID(int=7): _registro()} if evaluaciones is None else evaluaciones
    resultados = [(n, r) for n, r in enumerate(resultados, start=1)]
    return _resultados_reales(
        _Repo(resultados, evaluaciones),
        _b2().oferta,
        t12.INSTANTE,
        SimpleNamespace(configuracion=CONFIG),
    )


def test_el_ensamblador_llena_los_dos_campos_en_orden_de_sold_on():
    resultados = [_resultado(d, vendido_el=f"2026-10-{10 - n:02d}") for n, d in enumerate(DIAS_C10)]
    assert _leer(resultados) == (True, tuple(reversed(DIAS_C10)))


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


def test_el_ensamblador_no_cuenta_otra_categoria_ni_evaluaciones_ajenas():
    de_toys = {UUID(int=7): _registro("toys")}
    assert _leer([_resultado(5)], de_toys) == (True, ())  # se vendió; días de otra categoría
    otro_producto = dataclasses.replace(_registro(), id_producto=UUID(int=99))
    # Otro producto de la misma categoría: no es "producto vendido", pero sus días cuentan.
    assert _leer([_resultado(5)], {UUID(int=7): otro_producto}) == (False, (5,))
    assert _leer([_resultado(5)], {}) == (False, ())  # evaluación inexistente


# --- De punta a punta con el repositorio real ----------------------------------------------

repo = t21.repo

_CABECERA = "evaluationId,channel,units,purchasePrice,salePrice,actualCosts,purchasedOn,soldOn\n"


def _csv_c10(eid) -> bytes:
    filas = []
    for dias, dia in zip(DIAS_C10, (20, 19, 18, 17, 16), strict=True):  # soldOn descendente
        vendido = dt.date(2026, 11, dia)
        compra = vendido - dt.timedelta(days=dias)
        filas.append(f"{eid},local,1,80.00,116.10,9.50,{compra},{vendido}\n")
    filas.append(f"{eid},amazon,1,80.00,149.00,36.35,2026-11-01,2026-11-19\n")
    return (_CABECERA + "".join(filas)).encode()


@pytest.mark.scenario("C10")
def test_c10_con_el_repositorio_real_el_ensamblador_recalibra_y_recalcula(repo):
    ids = t21.Ids()
    eid = t21._cargar_b34a(repo, ids).evaluaciones[0]
    registro = repo.leer_evaluacion(eid)
    instante = dt.datetime(2026, 11, 21, 12, 0, tzinfo=t21.ZONA)
    version = t21._version(repo)
    reporte = cargar("actual_result.csv", _csv_c10(eid), repo, version, instante, nuevo_id=ids)
    assert (reporte.cargados, reporte.rechazados) == (6, 0)

    nueva = evaluar_observacion(
        repo, registro.id_observacion_oferta, instante, version, nuevo_id=ids
    )
    assert nueva.entrada.producto_vendido is True
    # Orden de sold_on (16 a 20 de noviembre): 20, 12, 10, 8, 5 días.
    assert nueva.entrada.dias_ventas_locales == tuple(reversed(DIAS_C10))
    assert recalcular(repo, nueva.id).coincide
    assert recalcular(repo, eid).coincide
