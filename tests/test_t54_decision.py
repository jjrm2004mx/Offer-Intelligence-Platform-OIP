"""T54: decisión del aviso (CMP-49; RN-009 §4.3 y §4.4; S-17; DEC-345 1, 17 y 18).

Una prueba por fila de la tabla de design.md §6, y los escenarios C4, C5 y C6.
Datos sintéticos; ninguna prueba abre la red.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from oip.avisos import (
    AvisoPrevio,
    ClaveAviso,
    OportunidadParaAviso,
    SucursalAviso,
    TipoDecision,
    decidir_aviso,
)
from oip.catalogos import Canal, Confianza, EstadoDisponibilidad, ModoCompra, Nivel, Resultado
from oip.configuracion import cargar_configuracion, cargar_configuracion_texto
from oip.viajes import Candidata, Recomendacion, SucursalViaje, armar_viajes

RAIZ = Path(__file__).resolve().parents[1]
RUTA_CONFIG = RAIZ / "config" / "oip-config.yaml"
CONFIG = cargar_configuracion(RUTA_CONFIG).contenido
TIJUANA = ZoneInfo("America/Tijuana")
D = Decimal
T = TipoDecision


def hora(h, m=0, dia=7):
    return datetime(2026, 12, dia, h, m, tzinfo=TIJUANA)


def oportunidad(**cambios):
    """B1: la sierra en Home Depot Chula Vista, Muy recomendable, viaje IR, $29."""
    base = {
        "evaluacion": "ev-b1",
        "producto": "gtin-sierra",
        "cadena": "homedepot",
        "resultado": Resultado.NIVEL_ASIGNADO,
        "alert_level": Nivel.MUY_RECOMENDABLE,
        "purchase_mode": ModoCompra.TIENDA,
        "disponibilidad": EstadoDisponibilidad.IN_STOCK,
        "precio": D("29.00"),
        "chosen_channel": Canal.LOCAL,
        "canales": ((Canal.LOCAL, Nivel.MUY_RECOMENDABLE), (Canal.AMAZON, None)),
        "viaje": Recomendacion.IR,
        "tienda": "hd-chula-vista",
        "garita_km": D("12"),
        "confianza": Confianza.ALTA,
    }
    base.update(cambios)
    return OportunidadParaAviso(**base)


def decidir(o, previo=None, ahora=None, configuracion=CONFIG, **kw):
    return decidir_aviso(o, previo, configuracion, ahora=ahora or hora(10), **kw)


def tipo(o, previo=None, ahora=None, configuracion=CONFIG):
    return decidir(o, previo, ahora, configuracion).tipo


def en_linea(**cambios):
    datos = {
        "purchase_mode": ModoCompra.ENVIO,
        "disponibilidad": EstadoDisponibilidad.IN_STOCK_CONFIRMED,
        "viaje": None,
        "tienda": None,
        "garita_km": None,
        "confianza": None,
    }
    datos.update(cambios)
    return oportunidad(**datos)


# --- La tabla de design.md §6, una prueba por fila, en su orden -----------------------------


def test_fila_1_ya_no_recomendado_con_aviso_anterior_entregado():
    o = oportunidad(
        resultado=Resultado.SIN_NIVEL,
        alert_level=None,
        no_longer_recommended=True,
        anterior_con_aviso_entregado=True,
    )
    assert tipo(o) is T.YA_NO_RECOMENDADO
    # Gana sobre las filas siguientes aunque siga con nivel (p. ej. bajó a Vigilar).
    vigilar = replace(o, resultado=Resultado.NIVEL_ASIGNADO, alert_level=Nivel.VIGILAR)
    assert tipo(vigilar) is T.YA_NO_RECOMENDADO


def test_fila_1_sin_aviso_anterior_va_solo_al_tablero():
    o = oportunidad(resultado=Resultado.SIN_NIVEL, alert_level=None, no_longer_recommended=True)
    assert tipo(o) is T.SOLO_TABLERO
    vigilar = replace(o, resultado=Resultado.NIVEL_ASIGNADO, alert_level=Nivel.VIGILAR)
    assert tipo(vigilar) is T.SOLO_TABLERO


@pytest.mark.parametrize(
    "resultado",
    [r for r in Resultado if r is not Resultado.NIVEL_ASIGNADO],
)
def test_fila_2_sin_nivel_asignado_va_solo_al_tablero(resultado):
    assert tipo(oportunidad(resultado=resultado, alert_level=None)) is T.SOLO_TABLERO


def test_fila_2_nivel_asignado_sin_alert_level_va_solo_al_tablero():
    assert tipo(oportunidad(alert_level=None)) is T.SOLO_TABLERO


def test_fila_3_vigilar_va_solo_al_tablero():
    assert tipo(oportunidad(alert_level=Nivel.VIGILAR)) is T.SOLO_TABLERO
    assert tipo(en_linea(alert_level=Nivel.VIGILAR)) is T.SOLO_TABLERO


@pytest.mark.parametrize(
    "estado",
    [e for e in EstadoDisponibilidad if e is not EstadoDisponibilidad.IN_STOCK_CONFIRMED],
)
def test_fila_4_envio_sin_disponible_confirmada_no_avisa(estado):
    assert tipo(en_linea(disponibilidad=estado)) is T.NO_AVISA_DISPONIBILIDAD


def test_fila_4_envio_con_out_of_stock_no_avisa_y_no_es_final():
    decision = decidir(en_linea(disponibilidad=EstadoDisponibilidad.OUT_OF_STOCK))
    assert decision.tipo is T.NO_AVISA_DISPONIBILIDAD
    assert decision.tipo.es_final is False


def test_fila_4_recoger_en_tienda_sin_disponible_confirmada_no_avisa_aunque_el_viaje_sea_ir():
    o = oportunidad(
        purchase_mode=ModoCompra.RECOLECCION, disponibilidad=EstadoDisponibilidad.IN_STOCK
    )
    assert tipo(o) is T.NO_AVISA_DISPONIBILIDAD


def test_fila_4_no_aplica_a_tienda_fisica():
    o = oportunidad(disponibilidad=EstadoDisponibilidad.LIMITED_STOCK)
    assert tipo(o) is T.INMEDIATO


def test_fila_5_tienda_fisica_en_espera_y_no_ir_van_solo_al_tablero():
    en_espera = decidir(oportunidad(viaje=Recomendacion.EN_ESPERA))
    assert en_espera.tipo is T.EN_ESPERA
    assert en_espera.tipo.es_final is False
    no_ir = decidir(oportunidad(viaje=Recomendacion.NO_IR))
    assert no_ir.tipo is T.NO_IR
    assert no_ir.tipo.es_final is True


def test_fila_5_recoger_en_tienda_confirmada_necesita_viaje_ir():
    o = oportunidad(
        purchase_mode=ModoCompra.RECOLECCION,
        disponibilidad=EstadoDisponibilidad.IN_STOCK_CONFIRMED,
        viaje=Recomendacion.EN_ESPERA,
    )
    assert tipo(o) is T.EN_ESPERA
    assert tipo(replace(o, viaje=Recomendacion.IR)) is T.INMEDIATO


def test_fila_5_sin_recomendacion_del_viaje_levanta_value_error():
    with pytest.raises(ValueError, match="recomendación del viaje"):
        decidir(oportunidad(viaje=None))


def test_fila_6_repetido_dentro_de_24_h():
    previo = AvisoPrevio(hora(10), Nivel.MUY_RECOMENDABLE, D("29.00"))
    assert tipo(oportunidad(), previo, hora(14)) is T.REPETIDO


def test_fila_7_inmediato_por_el_tipo_de_aviso_del_nivel():
    assert tipo(oportunidad(alert_level=Nivel.COMPRAR_YA)) is T.INMEDIATO
    assert tipo(oportunidad(alert_level=Nivel.MUY_RECOMENDABLE)) is T.INMEDIATO
    assert tipo(en_linea()) is T.INMEDIATO


def test_fila_8_recomendable_va_al_resumen():
    assert tipo(oportunidad(alert_level=Nivel.RECOMENDABLE)) is T.RESUMEN
    assert tipo(en_linea(alert_level=Nivel.RECOMENDABLE)) is T.RESUMEN


def test_el_tipo_de_aviso_sale_de_par_13_y_no_del_codigo():
    texto = RUTA_CONFIG.read_text(encoding="utf-8")
    original = (
        "RECOMENDABLE: {min_real_discount_pct: 50, min_adjusted_margin_pct: 30, alert: digest}"
    )
    assert original in texto
    cambiado = texto.replace(original, original.replace("digest", "immediate"))
    configuracion = cargar_configuracion_texto(cambiado).contenido
    o = oportunidad(alert_level=Nivel.RECOMENDABLE)
    assert tipo(o, configuracion=configuracion) is T.INMEDIATO


def test_las_decisiones_finales():
    finales = {t for t in T if t.es_final}
    assert finales == set(T) - {T.EN_ESPERA, T.NO_AVISA_DISPONIBILIDAD}


# --- C5: no repetir ---------------------------------------------------------------------------

PREVIO_10 = AvisoPrevio(hora(10), Nivel.MUY_RECOMENDABLE, D("29.00"))


@pytest.mark.scenario("C5")
def test_c5_a_las_14_igual_no_se_avisa():
    assert tipo(oportunidad(), PREVIO_10, hora(14)) is T.REPETIDO


@pytest.mark.scenario("C5")
def test_c5_a_las_16_con_27_baja_6_9_y_se_avisa():
    assert tipo(oportunidad(precio=D("27.00")), PREVIO_10, hora(16)) is T.INMEDIATO


@pytest.mark.scenario("C5")
def test_c5_con_27_56_baja_4_97_y_no_se_avisa():
    assert tipo(oportunidad(precio=D("27.56")), PREVIO_10, hora(16)) is T.REPETIDO


@pytest.mark.scenario("C5")
def test_c5_justo_en_el_5_por_ciento_se_avisa():
    # 29 × 0.95 = 27.55: la baja es exactamente 5% (≥ 5%), sin redondear.
    assert tipo(oportunidad(precio=D("27.55")), PREVIO_10, hora(16)) is T.INMEDIATO


@pytest.mark.scenario("C5")
def test_c5_a_las_10_del_dia_siguiente_se_avisa():
    siguiente = hora(10, dia=8)
    assert tipo(oportunidad(), PREVIO_10, siguiente) is T.INMEDIATO
    un_minuto_antes = siguiente - timedelta(minutes=1)
    assert tipo(oportunidad(), PREVIO_10, un_minuto_antes) is T.REPETIDO


@pytest.mark.scenario("C5")
def test_c5_mismo_precio_con_nivel_mas_alto_se_avisa():
    o = oportunidad(alert_level=Nivel.COMPRAR_YA)
    assert tipo(o, PREVIO_10, hora(14)) is T.INMEDIATO


def test_c5_nivel_mas_bajo_dentro_de_24_h_es_repetido():
    o = oportunidad(alert_level=Nivel.RECOMENDABLE)
    assert tipo(o, PREVIO_10, hora(14)) is T.REPETIDO


def test_c5_un_aviso_previo_posterior_a_ahora_levanta_value_error():
    with pytest.raises(ValueError, match="posterior"):
        decidir(oportunidad(), PREVIO_10, hora(9))


def test_c5_las_filas_anteriores_ganan_sobre_la_repeticion():
    o = oportunidad(viaje=Recomendacion.EN_ESPERA)
    assert tipo(o, PREVIO_10, hora(14)) is T.EN_ESPERA


# --- C6: un aviso por cadena ------------------------------------------------------------------


def national_city(**cambios):
    datos = {
        "evaluacion": "ev-b1-nc",
        "tienda": "hd-national-city",
        "garita_km": D("18"),
        "confianza": Confianza.MEDIA,
    }
    datos.update(cambios)
    return oportunidad(**datos)


@pytest.mark.scenario("C6")
def test_c6_un_solo_aviso_con_las_dos_sucursales_por_cercania():
    chula_vista = oportunidad()
    nc = national_city()
    # Se decide primero la de National City: el orden del aviso sigue la garita.
    decision = decidir(nc, misma_clave=[chula_vista, nc])
    assert decision.tipo is T.INMEDIATO
    assert decision.clave == ClaveAviso("gtin-sierra", "homedepot")
    assert decision.evaluaciones == ("ev-b1", "ev-b1-nc")
    assert decision.sucursales == (
        SucursalAviso("hd-chula-vista", D("12"), Confianza.ALTA),
        SucursalAviso("hd-national-city", D("18"), Confianza.MEDIA),
    )
    # Desde la otra sucursal, la misma decisión y el mismo aviso.
    otra = decidir(chula_vista, misma_clave=[nc])
    assert otra.tipo is T.INMEDIATO
    assert otra.sucursales == decision.sucursales


def test_c6_la_sucursal_que_no_seria_inmediata_queda_fuera():
    decision = decidir(oportunidad(), misma_clave=[national_city(viaje=Recomendacion.EN_ESPERA)])
    assert decision.evaluaciones == ("ev-b1",)


def test_c6_sin_distancia_va_al_final_y_el_resumen_tambien_agrupa():
    en_linea_b1 = en_linea(evaluacion="ev-b1-web", alert_level=Nivel.RECOMENDABLE)
    tienda = oportunidad(alert_level=Nivel.RECOMENDABLE)
    decision = decidir(en_linea_b1, misma_clave=[tienda])
    assert decision.tipo is T.RESUMEN
    assert decision.evaluaciones == ("ev-b1", "ev-b1-web")
    assert decision.sucursales[-1] == SucursalAviso(None, None, None)


def test_c6_las_decisiones_que_no_avisan_no_agrupan():
    decision = decidir(oportunidad(viaje=Recomendacion.NO_IR), misma_clave=[national_city()])
    assert decision.tipo is T.NO_IR
    assert decision.evaluaciones == ("ev-b1",)


def test_c6_otra_clave_levanta_value_error():
    with pytest.raises(ValueError, match="otra clave"):
        decidir(oportunidad(), misma_clave=[national_city(cadena="walmart")])
    with pytest.raises(ValueError, match="otra clave"):
        decidir(oportunidad(), misma_clave=[national_city(producto="otro")])


# --- C4: tienda lejana (con el armado del viaje de T50) --------------------------------------

LA = SucursalViaje("hd-la", D("200"), D("400"), D("6"))


def viaje_lejano(monto):
    candidata = Candidata("ev-la", "pub-la", "hd-la", D(monto), Confianza.ALTA)
    plan = armar_viajes(
        [candidata], {"hd-la": LA}, CONFIG.trips, CONFIG.local_sale.transport, hora(10)
    )
    return plan


@pytest.mark.scenario("C4")
def test_c4_con_380_el_viaje_paga_y_se_avisa():
    plan = viaje_lejano("380")
    assert plan.viajes[0].ganancia == D("180.00")
    o = oportunidad(tienda="hd-la", garita_km=D("200"), viaje=plan.estados[0].recomendacion)
    assert tipo(o) is T.INMEDIATO


@pytest.mark.scenario("C4")
def test_c4_con_300_queda_en_espera_solo_en_el_tablero():
    plan = viaje_lejano("300")
    assert plan.viajes == ()
    o = oportunidad(tienda="hd-la", garita_km=D("200"), viaje=plan.estados[0].recomendacion)
    decision = decidir(o)
    assert decision.tipo is T.EN_ESPERA
    assert decision.tipo not in (T.INMEDIATO, T.RESUMEN)


# --- Contratos de entrada ---------------------------------------------------------------------


def test_instantes_sin_zona_levantan_type_error():
    sin_zona = hora(10).replace(tzinfo=None)
    with pytest.raises(TypeError):
        decidir(oportunidad(), ahora=sin_zona)
    with pytest.raises(TypeError):
        AvisoPrevio(sin_zona, Nivel.COMPRAR_YA, D("29"))


def test_float_en_montos_levanta_type_error():
    with pytest.raises(TypeError):
        oportunidad(precio=29.0)
    with pytest.raises(TypeError):
        oportunidad(garita_km=12.0)
    with pytest.raises(TypeError):
        AvisoPrevio(hora(10), Nivel.COMPRAR_YA, 29.0)


def test_sin_producto_o_cadena_levanta_value_error():
    with pytest.raises(ValueError, match="producto"):
        oportunidad(producto=None)
    with pytest.raises(ValueError, match="cadena"):
        oportunidad(cadena="")


def test_configuracion_de_esquema_1_levanta_value_error():
    base = cargar_configuracion(RAIZ / "tests" / "fixtures" / "config" / "base.yaml").contenido
    with pytest.raises(ValueError, match="alerts"):
        decidir(oportunidad(), configuracion=base)


def test_la_decision_no_importa_base_red_ni_reloj():
    import ast

    import oip.avisos.decision as modulo

    arbol = ast.parse(Path(modulo.__file__).read_text(encoding="utf-8"))
    importados = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            importados.update(a.name.split(".")[0] for a in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            importados.add(nodo.module.split(".")[0])
    assert importados.isdisjoint({"sqlalchemy", "urllib", "fastapi", "http", "socket"})
    llamadas = {
        nodo.func.attr
        for nodo in ast.walk(arbol)
        if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute)
    }
    assert llamadas.isdisjoint({"now", "utcnow", "today"})
