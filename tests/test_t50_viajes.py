"""T50: zona, costo, ganancia y rutas del viaje (RN-008 §4; DEC-344). Datos sintéticos."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from oip.catalogos import Confianza, Zona
from oip.configuracion import cargar_configuracion
from oip.viajes import (
    Candidata,
    MotivoNoIr,
    Recomendacion,
    SucursalViaje,
    armar_viajes,
    costo_viaje,
    ganancia_viaje,
    llamar,
    zona,
)

RAIZ = Path(__file__).resolve().parents[1]
CONTENIDO = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
TRIPS = CONTENIDO.trips
TRASLADOS = CONTENIDO.local_sale.transport
AHORA = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
D = Decimal


def tienda(codigo, garita, km, horas):
    return SucursalViaje(codigo, D(garita), D(km), D(horas))


ZONA1 = tienda("hd-z1", "12", "50", "1")
LA = tienda("hd-la", "200", "400", "6")
SUCURSALES = {"hd-z1": ZONA1, "hd-la": LA}


def cand(tienda_codigo, monto, confianza=Confianza.ALTA, **kw):
    return Candidata(
        evaluacion=f"ev-{monto}",
        publicacion=f"pub-{monto}",
        tienda=tienda_codigo,
        total_profit=D(monto),
        confianza=confianza,
        **kw,
    )


def plan(candidatas, sucursales=SUCURSALES, ahora=AHORA):
    return armar_viajes(candidatas, sucursales, TRIPS, TRASLADOS, ahora)


# --- zona, costo y ganancia ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("km", "esperada"),
    [
        ("20", Zona.ZONA_1),
        ("20.01", Zona.ZONA_2),
        ("40", Zona.ZONA_2),
        ("40.01", Zona.LEJOS),
    ],
)
def test_zona_en_sus_limites(km, esperada):
    assert zona(D(km), TRIPS) is esperada


def test_costo_de_zona_1_es_55():
    assert costo_viaje([ZONA1], TRIPS, TRASLADOS) == D("55.00")


@pytest.mark.scenario("C4")
def test_costo_de_los_angeles_es_200():
    assert costo_viaje([LA], TRIPS, TRASLADOS) == D("200.00")


def test_costo_de_dos_tiendas_es_73_25():
    dos = [tienda("a", "10", "50", "1"), tienda("b", "10", "60", "1.2")]
    assert costo_viaje(dos, TRIPS, TRASLADOS) == D("73.25")


def test_ganancia_de_c1():
    assert ganancia_viaje([D("134.19")], D("55.00")) == D("79.19")


@pytest.mark.scenario("C2")
def test_c2_ganancia_con_dos_oportunidades():
    assert ganancia_viaje([D("134.19"), D("42.96")], D("55.00")) == D("122.15")


@pytest.mark.scenario("C3")
def test_c3_ganancias_que_no_pagan():
    assert ganancia_viaje([D("100.58")], D("55.00")) == D("45.58")
    assert ganancia_viaje([D("42.96")], D("55.00")) == D("-12.04")


@pytest.mark.scenario("C4")
def test_c4_ganancias_de_la_tienda_lejana():
    assert ganancia_viaje([D("380")], D("200.00")) == D("180.00")
    assert ganancia_viaje([D("300")], D("200.00")) == D("100.00")


def test_el_costo_se_redondea_una_sola_vez_half_up():
    traslados = TRASLADOS.model_copy(update={"cost_per_km": D("0.201")})
    # 50 × 0.201 + 3 × 15 = 55.05
    assert costo_viaje([ZONA1], TRIPS, traslados) == D("55.05")
    traslados = TRASLADOS.model_copy(update={"fixed_costs": D("0.005")})
    assert costo_viaje([ZONA1], TRIPS, traslados) == D("55.01")


def test_float_levanta_type_error():
    with pytest.raises(TypeError):
        zona(20.0, TRIPS)
    with pytest.raises(TypeError):
        ganancia_viaje([134.19], D("55"))
    with pytest.raises(TypeError):
        ganancia_viaje([D("134.19")], 55.0)
    with pytest.raises(TypeError):
        SucursalViaje("x", 1.0, D(1), D(1))
    with pytest.raises(TypeError):
        Candidata("e", "p", "hd-z1", 10.5, Confianza.ALTA)
    with pytest.raises(TypeError):
        llamar(79.19, Confianza.ALTA, TRIPS)


def test_un_viaje_sin_tiendas_no_tiene_costo():
    with pytest.raises(ValueError, match="al menos una tienda"):
        costo_viaje([], TRIPS, TRASLADOS)


def test_un_instante_sin_zona_levanta_type_error():
    with pytest.raises(TypeError):
        plan([cand("hd-z1", "100")], ahora=datetime(2026, 12, 6, 12, 0))  # noqa: DTZ001
    with pytest.raises(TypeError):
        cand("hd-z1", "100", primera_espera=datetime(2026, 12, 6))  # noqa: DTZ001


# --- llamar -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ganancia", "confianza", "esperado"),
    [
        ("79.19", Confianza.ALTA, False),
        ("79.19", Confianza.MEDIA, True),
        ("122.15", Confianza.ALTA, True),
        ("49.99", Confianza.MEDIA, False),
        ("50.00", Confianza.MEDIA, True),
        ("100.00", Confianza.ALTA, True),
        ("500", Confianza.BAJA, False),
    ],
)
def test_llamar(ganancia, confianza, esperado):
    assert llamar(D(ganancia), confianza, TRIPS) is esperado


# --- armar_viajes -------------------------------------------------------------------------


@pytest.mark.scenario("C2")
def test_c2_un_viaje_ir_con_las_dos_oportunidades():
    b1, b2 = cand("hd-z1", "134.19"), cand("hd-z1", "42.96")
    resultado = plan([b1, b2])
    assert len(resultado.viajes) == 1
    viaje = resultado.viajes[0]
    assert (viaje.costo, viaje.ganancia, viaje.zona) == (D("55.00"), D("122.15"), Zona.ZONA_1)
    assert [e.recomendacion for e in resultado.estados] == [Recomendacion.IR] * 2
    assert llamar(viaje.ganancia, viaje.confianza, TRIPS) is True


@pytest.mark.scenario("C3")
def test_c3_liquidacion_en_espera_un_dia():
    b10 = cand("hd-z1", "100.58", is_clearance=True)
    (estado,) = plan([b10]).estados
    assert estado.recomendacion is Recomendacion.EN_ESPERA
    assert estado.espera_hasta == AHORA + timedelta(days=1)


@pytest.mark.scenario("C3")
def test_c3_b2_sola_en_espera_dos_dias():
    (estado,) = plan([cand("hd-z1", "42.96")]).estados
    assert estado.recomendacion is Recomendacion.EN_ESPERA
    assert estado.espera_hasta == AHORA + timedelta(days=2)


@pytest.mark.scenario("C4")
def test_c4_tienda_lejana_380_va_y_300_espera():
    con_380 = plan([cand("hd-la", "380")])
    assert con_380.viajes[0].ganancia == D("180.00")
    assert con_380.viajes[0].zona is Zona.LEJOS
    assert con_380.estados[0].recomendacion is Recomendacion.IR
    con_300 = plan([cand("hd-la", "300")])
    assert con_300.viajes == ()
    assert con_300.estados[0].recomendacion is Recomendacion.EN_ESPERA


@pytest.mark.scenario("C14 (b)")
def test_c14b_tienda_sin_distancia_no_se_recomienda():
    for sucursales in ({}, {"hd-nueva": None}):
        resultado = plan([cand("hd-nueva", "500")], sucursales)
        (estado,) = resultado.estados
        assert resultado.viajes == ()
        assert estado.recomendacion is Recomendacion.NO_IR
        assert estado.motivo is MotivoNoIr.SIN_DISTANCIA


def test_la_sucursal_de_la_configuracion_sin_distancia_es_none():
    from oip.configuracion import Sucursal

    assert SucursalViaje.desde_configuracion("x", Sucursal(retailer="tienda")) is None
    completa = Sucursal(
        retailer="tienda", garita_km=D("12"), trip_km=D("50"), trip_drive_hours=D("1")
    )
    assert SucursalViaje.desde_configuracion("x", completa) == tienda("x", "12", "50", "1")


def test_ganancia_exactamente_igual_al_minimo_va():
    # 55 + 50 = 105: la ganancia del viaje es exactamente el mínimo de Zona 1
    resultado = plan([cand("hd-z1", "105.00")])
    assert resultado.viajes[0].ganancia == D("50.00")
    assert resultado.estados[0].recomendacion is Recomendacion.IR


def test_un_centavo_menos_que_el_minimo_espera():
    assert plan([cand("hd-z1", "104.99")]).estados[0].recomendacion is Recomendacion.EN_ESPERA


def test_espera_vencida_no_ir():
    c = cand("hd-z1", "42.96", primera_espera=AHORA - timedelta(days=2, minutes=1))
    (estado,) = plan([c]).estados
    assert (estado.recomendacion, estado.motivo) == (Recomendacion.NO_IR, MotivoNoIr.ESPERA_VENCIDA)
    vigente = cand("hd-z1", "42.96", primera_espera=AHORA - timedelta(days=1, hours=23))
    assert plan([vigente]).estados[0].recomendacion is Recomendacion.EN_ESPERA


def test_confianza_baja_sale_de_la_ruta_y_el_viaje_se_rearma_sin_ella():
    buena, baja = cand("hd-z1", "134.19"), cand("hd-z1", "300", Confianza.BAJA)
    resultado = plan([buena, baja])
    assert resultado.estados[1].motivo is MotivoNoIr.CONFIANZA_BAJA
    assert resultado.viajes[0].ganancia == D("79.19")
    assert resultado.estados[0].recomendacion is Recomendacion.IR


def test_la_confianza_del_viaje_es_la_mas_baja():
    resultado = plan([cand("hd-z1", "134.19"), cand("hd-z1", "42.96", Confianza.MEDIA)])
    assert resultado.viajes[0].confianza is Confianza.MEDIA


def test_una_tienda_lejos_que_no_paga_no_arruina_un_viaje_de_zona_1():
    resultado = plan([cand("hd-z1", "134.19"), cand("hd-la", "100")])
    assert [v.tiendas for v in resultado.viajes] == [("hd-z1",)]
    assert resultado.estados[0].recomendacion is Recomendacion.IR
    assert resultado.estados[1].recomendacion is Recomendacion.EN_ESPERA


def test_dos_tiendas_comparten_viaje_cuando_conviene():
    sucursales = {"a": tienda("a", "10", "50", "1"), "b": tienda("b", "10", "60", "1.2")}
    resultado = plan([cand("a", "50"), cand("b", "60")], sucursales)
    # solas: 50 − 55 < 50 y 60 − 61.5 < 50; juntas: 110 − 73.25 = 36.75 < 50; con más ganancia sí
    assert resultado.viajes == ()
    resultado = plan([cand("a", "100"), cand("b", "60")], sucursales)
    assert len(resultado.viajes) == 1
    assert resultado.viajes[0].tiendas == ("a", "b")
    assert resultado.viajes[0].costo == D("73.25")
    assert resultado.viajes[0].ganancia == D("86.75")


def test_cinco_tiendas_que_pagan_dan_dos_viajes():
    sucursales = {f"t{i}": tienda(f"t{i}", "10", "50", "1") for i in range(5)}
    candidatas = [cand(f"t{i}", str(200 + i)) for i in range(5)]
    resultado = plan(candidatas, sucursales)
    assert len(resultado.viajes) == 2
    assert sorted(len(v.tiendas) for v in resultado.viajes) == [1, 4]
    assert all(e.recomendacion is Recomendacion.IR for e in resultado.estados)


def test_empate_de_ganancia_gana_la_de_menos_km_y_luego_el_codigo():
    una_tienda = TRIPS.model_copy(update={"max_stores": 1})
    iguales = {"b": tienda("b", "10", "50", "1"), "a": tienda("a", "10", "50", "1")}
    candidatas = [cand("b", "200"), cand("a", "200")]
    ganador = armar_viajes(candidatas, iguales, una_tienda, TRASLADOS, AHORA).viajes[0]
    assert ganador.tiendas == ("a",)
    # con las mismas ganancias, la de menos km va primero aunque su código sea mayor
    sucursales = {"a": tienda("a", "10", "50", "1"), "b": tienda("b", "10", "50", "1")}
    mas_lejos = {**sucursales, "a": tienda("a", "10", "50.5", "1")}
    candidatas = [cand("a", "200.10"), cand("b", "200")]
    ganador = armar_viajes(candidatas, mas_lejos, una_tienda, TRASLADOS, AHORA).viajes[0]
    assert (ganador.tiendas, ganador.ganancia) == (("b",), D("145.00"))


def test_sin_candidatas_no_hay_viajes():
    assert plan([]) == plan([]) and plan([]).viajes == () and plan([]).estados == ()
