"""T51: confianza del viaje, llamada, historial de la tienda y re-consulta (RN-007 v2; S-15).

Datos sintéticos; ninguna prueba abre la red.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from oip.catalogos import Confianza, EstadoDisponibilidad, ModoCompra
from oip.configuracion import cargar_configuracion
from oip.entradas.capturas import ResultadoVisita
from oip.entradas.contrato import leer_observacion
from oip.registros import (
    Visita,
    ajustar_por_historial,
    confirmada_por_llamada,
    historial_efectivo,
    precios_distintos,
)
from oip.viajes import (
    Candidata,
    MotivoNoIr,
    Recomendacion,
    ReConsultaSinParteA,
    ResultadoReConsulta,
    SucursalViaje,
    armar_viajes,
    confianza_del_viaje,
    llamar,
)

RAIZ = Path(__file__).resolve().parents[1]
CONFIG = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
TRIPS = CONFIG.trips
RECORDS = CONFIG.records
AHORA = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
D = Decimal
F, NF, DP, LL = (
    ResultadoVisita.FOUND,
    ResultadoVisita.NOT_FOUND,
    ResultadoVisita.DIFFERENT_PRICE,
    ResultadoVisita.CONFIRMED_BY_CALL,
)
TIENDA = "hd-z1"
PRODUCTO = "gtin-sierra"


def oferta(horas=3, estado="in_stock", cantidad=4, modo="tienda"):
    disponibilidad = {"state": estado}
    if cantidad is not None:
        disponibilidad["quantity"] = cantidad
    return leer_observacion(
        {
            "retailerCode": "hd",
            "storeCode": TIENDA,
            "productUrl": "https://tienda.example.com/p/sierra",
            "title": "Sierra sintetica T51",
            "brand": "MarcaS",
            "model": "SC-11",
            "gtin": "012345678905",
            "category": "tools",
            "condition": "new",
            "price": {"current": "100.00", "currency": "USD"},
            "seller": "comercio",
            "availability": disponibilidad,
            "purchaseMode": modo,
            "isClearance": False,
            "extractedAt": (AHORA - timedelta(hours=horas)).isoformat(),
            "blocked": False,
        }
    )


def visitas(*resultados, tienda=TIENDA):
    return [
        Visita(tienda, PRODUCTO, None, r, AHORA - timedelta(days=len(resultados) - i), i)
        for i, r in enumerate(resultados)
    ]


def confianza(observacion=None, reconsulta=None, historial=(), instante=AHORA):
    return confianza_del_viaje(
        observacion or oferta(), reconsulta, historial, instante, CONFIG, producto=PRODUCTO
    )


# --- C9: bajada por historial (S-15) -------------------------------------------------------


@pytest.mark.scenario("C9")
def test_c9_dos_fallas_en_cuatro_visitas_bajan_a_media():
    assert confianza().confianza is Confianza.ALTA
    assert confianza(historial=visitas(NF, NF, F, F)).confianza is Confianza.MEDIA


@pytest.mark.scenario("C9")
def test_c9_tres_found_seguidos_vacian_el_historial_y_vuelve_alta():
    historial = visitas(NF, NF, F, F, F)
    assert historial_efectivo(historial, RECORDS) == ()
    assert confianza(historial=historial).confianza is Confianza.ALTA


@pytest.mark.scenario("C9")
def test_c9_con_dos_visitas_no_baja():
    assert confianza(historial=visitas(NF, NF)).confianza is Confianza.ALTA


@pytest.mark.scenario("C9")
def test_c9_desde_baja_se_queda_en_baja():
    assert ajustar_por_historial(Confianza.BAJA, visitas(NF, NF, F), RECORDS) is Confianza.BAJA
    assert ajustar_por_historial(None, visitas(NF, NF, F), RECORDS) is None


@pytest.mark.scenario("C9")
def test_historial_ordena_por_fecha_e_id_y_no_cuenta_llamadas():
    ahora = AHORA
    desordenadas = [
        Visita(TIENDA, PRODUCTO, None, F, ahora, 2),
        Visita(TIENDA, PRODUCTO, None, NF, ahora, 1),
        Visita(TIENDA, PRODUCTO, None, LL, ahora, 3),
        Visita("otra", PRODUCTO, None, NF, ahora, 4),
    ]
    efectivo = historial_efectivo(desordenadas, RECORDS, TIENDA)
    assert [v.id for v in efectivo] == [1, 2]


def test_el_historial_no_baja_las_ofertas_que_no_son_de_tienda():
    en_linea = oferta(modo="envio", estado="in_stock_confirmed", cantidad=None)
    assert confianza(en_linea, historial=visitas(NF, NF, F, F)).confianza is Confianza.ALTA


# --- C1 / C2: llamada confirmada -----------------------------------------------------------


def llamada(hace):
    return [Visita(TIENDA, PRODUCTO, None, LL, AHORA - hace, 1)]


@pytest.mark.scenario("C1")
def test_c1_llamada_de_hace_1h59_da_alta_y_de_2h01_vuelve_a_la_base():
    vieja = oferta(horas=100)  # dato muy viejo: Baja de base
    assert confianza(vieja).confianza is Confianza.BAJA
    assert confianza(vieja, historial=llamada(timedelta(hours=1, minutes=59))).confianza is (
        Confianza.ALTA
    )
    assert confianza(vieja, historial=llamada(timedelta(hours=2, minutes=1))).confianza is (
        Confianza.BAJA
    )


@pytest.mark.scenario("C1")
def test_llamada_en_el_limite_de_dos_horas_y_otros_productos():
    visitas_llamada = llamada(timedelta(hours=2))
    assert confirmada_por_llamada(visitas_llamada, TIENDA, PRODUCTO, AHORA, TRIPS)
    assert not confirmada_por_llamada(visitas_llamada, TIENDA, "otro", AHORA, TRIPS)
    assert not confirmada_por_llamada(visitas_llamada, "otra", PRODUCTO, AHORA, TRIPS)
    assert confirmada_por_llamada(visitas_llamada, TIENDA, None, AHORA, TRIPS, evaluacion=None) is (
        False
    )
    futura = llamada(timedelta(hours=-1))
    assert not confirmada_por_llamada(futura, TIENDA, PRODUCTO, AHORA, TRIPS)


@pytest.mark.scenario("C2")
def test_c2_llamar_segun_ganancia_y_confianza():
    assert llamar(D("79.19"), Confianza.ALTA, TRIPS) is False
    assert llamar(D("79.19"), Confianza.MEDIA, TRIPS) is True
    assert llamar(D("122.15"), Confianza.ALTA, TRIPS) is True
    assert llamar(D("49.99"), Confianza.MEDIA, TRIPS) is False


# --- C8: re-consulta -----------------------------------------------------------------------


def reconsulta(estado, cantidad=None, horas=0):
    return ResultadoReConsulta(
        ok=True,
        estado=estado,
        cantidad=cantidad,
        extraida_en=AHORA - timedelta(hours=horas),
        es_liquidacion=False,
        modo_compra=ModoCompra.TIENDA,
    )


@pytest.mark.scenario("C8")
def test_c8_limited_stock_da_media_y_ahora_si_se_llama():
    base = confianza().confianza
    assert base is Confianza.ALTA and llamar(D("79.19"), base, TRIPS) is False
    nueva = confianza(reconsulta=reconsulta(EstadoDisponibilidad.LIMITED_STOCK)).confianza
    assert nueva is Confianza.MEDIA
    assert llamar(D("79.19"), nueva, TRIPS) is True


@pytest.mark.scenario("C8")
def test_c8_out_of_stock_da_baja_y_la_candidata_sale_del_viaje():
    nueva = confianza(reconsulta=reconsulta(EstadoDisponibilidad.OUT_OF_STOCK)).confianza
    assert nueva is Confianza.BAJA
    sucursal = SucursalViaje(TIENDA, D("12"), D("50"), D("1"))
    candidata = Candidata("ev-1", "pub-1", TIENDA, D("134.19"), nueva)
    plan = armar_viajes([candidata], {TIENDA: sucursal}, TRIPS, CONFIG.local_sale.transport, AHORA)
    assert plan.viajes == ()
    assert plan.estados[0].recomendacion is Recomendacion.NO_IR
    assert plan.estados[0].motivo is MotivoNoIr.CONFIANZA_BAJA


@pytest.mark.scenario("C8")
def test_c8_reconsulta_fallida_conserva_la_confianza_y_marca_no_se_pudo_confirmar():
    falla = ReConsultaSinParteA().consultar(TIENDA, "pub-1")
    assert falla.ok is False and falla.codigo == "SIN_PARTE_A"
    resultado = confianza(reconsulta=falla)
    assert resultado.confianza is Confianza.ALTA
    assert resultado.no_se_pudo_confirmar is True
    assert confianza().no_se_pudo_confirmar is False


@pytest.mark.scenario("C8")
def test_c8_falla_posterior_no_borra_la_exitosa_anterior():
    exitosa = reconsulta(EstadoDisponibilidad.OUT_OF_STOCK, horas=1)
    falla = ReConsultaSinParteA().consultar(TIENDA, "pub-1")
    resultado = confianza_del_viaje(
        oferta(), falla, (), AHORA, CONFIG, producto=PRODUCTO, ultima_exitosa=exitosa
    )
    assert resultado.confianza is Confianza.BAJA
    assert resultado.no_se_pudo_confirmar is True


@pytest.mark.scenario("C8")
def test_ultima_exitosa_con_falla_es_un_error():
    falla = ReConsultaSinParteA().consultar(TIENDA, "pub-1")
    with pytest.raises(ValueError):
        confianza_del_viaje(
            oferta(), None, (), AHORA, CONFIG, producto=PRODUCTO, ultima_exitosa=falla
        )


@pytest.mark.scenario("C1")
def test_la_llamada_sin_producto_ni_evaluacion_no_se_ignora_en_silencio():
    with pytest.raises(ValueError, match="falta producto o evaluacion"):
        confianza_del_viaje(oferta(), None, llamada(timedelta(hours=1)), AHORA, CONFIG)


@pytest.mark.scenario("C8")
def test_c8_la_reconsulta_mas_vieja_que_la_observacion_no_la_reemplaza():
    vieja = reconsulta(EstadoDisponibilidad.OUT_OF_STOCK, horas=10)
    assert confianza(reconsulta=vieja).confianza is Confianza.ALTA


# --- C14 (a): precios distintos ------------------------------------------------------------


@pytest.mark.scenario("C14 (a)")
def test_c14a_dos_different_price_en_las_ultimas_cinco_avisan():
    assert precios_distintos(visitas(F, DP, F, DP, F), RECORDS) is True


@pytest.mark.scenario("C14 (a)")
def test_c14a_uno_solo_no_avisa():
    assert precios_distintos(visitas(F, DP, F, F, F), RECORDS) is False


@pytest.mark.scenario("C14 (a)")
def test_c14a_dos_pero_una_fuera_de_las_ultimas_cinco_no_avisa():
    assert precios_distintos(visitas(DP, F, DP, F, F, F), RECORDS) is False


@pytest.mark.scenario("C14 (a)")
def test_c14a_usa_el_historial_completo_aunque_el_efectivo_este_vacio():
    historial = visitas(DP, DP, F, F, F)
    assert historial_efectivo(historial, RECORDS) == ()
    assert precios_distintos(historial, RECORDS) is True
