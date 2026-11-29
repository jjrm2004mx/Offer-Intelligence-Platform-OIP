"""Pruebas de T16: precio de venta esperado en Amazon sin oferta nueva hoy (S-02,
``SIN OFERTA HOY``; DEC-282, DEC-283) y comercio = cadena en el mercado hoy con su excepción
en liquidación en sucursal (DEC-216), para el precio y para el mínimo de comercios de RN-012
(CMP-11, CMP-12, PAR-02, PAR-08; escenarios B14 y B32).

Fixtures sintéticos: comercios ficticios con dominios reservados (example.com, example.net);
ninguna prueba abre una URL. Instante explícito, sin reloj ni zona de la máquina.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_tienda_prueba import BASE, TIENDA_PRUEBA, con_tienda_prueba
from oip.catalogos import (
    CalidadPrecio,
    Canal,
    CausaCanalCerrado,
    EstadoCanal,
    Marca,
    Nivel,
    Resultado,
)
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import formatear_porcentaje
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor, referencias
from oip.evaluacion.contexto import ContextoEvaluacion, EvaluacionCanal, ObservacionRegistrada

D = Decimal

# --- Configuración y fixtures -------------------------------------------------------------

_EXTRA = (
    "  tienda-b: {chain: cadena-b, domains: [example.net], amazon_listing: false}\n"
    "  tienda-prueba-linea: {chain: tienda-prueba, domains: [linea.example.com], "
    "amazon_listing: false}\n"
)


def _config():
    texto = con_tienda_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace("\nretailers:\n", "\nretailers:\n" + _EXTRA, 1)
    return cargar_configuracion_texto(texto, origen="t16")


CONFIG = _config()
ZONA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 14, 13, 0, tzinfo=ZONA)  # fuera de temporada (S-10)
PRODUCTO = UUID(int=1600)
PUB_OFERTA = UUID(int=1601)
PUB_AMAZON = UUID(int=1602)
PUB_WALMART = UUID(int=1603)
PUB_HD_LINEA = UUID(int=1604)
PUB_HD_OTRA_SUCURSAL = UUID(int=1605)

_contador = iter(range(160_000, 16_000_000))
_URL = {
    TIENDA_PRUEBA: "https://tienda.example.com/p/1",
    "tienda-prueba-linea": "https://linea.example.com/p/1",
    "tienda-b": "https://example.net/p/1",
    "amazon": "https://amazon.example.com/dp/X",
}


def _momento(dias: int = 0, horas_antes: int = 0) -> dt.datetime:
    return INSTANTE + dt.timedelta(days=dias) - dt.timedelta(hours=horas_antes)


def _obs(precio: str, *, comercio: str, publicacion: UUID, momento: dt.datetime, **cambios):
    datos = {
        "retailerCode": comercio,
        "productUrl": _URL[comercio],
        "title": "Sierra circular de prueba",
        "brand": "MarcaP",
        "model": "SC-1",
        "category": "tools",
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": momento.isoformat(),
        "blocked": False,
    }
    datos.update(cambios)
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_contador)), publicacion, PRODUCTO
    )


def _oferta_b1(**cambios) -> ObservacionRegistrada:
    """B1: sucursal en liquidación, herramientas, 4 kg, $29.00 con tachado $129.00,
    "3 disponibles" hace 2 h, tienda a 7.75%."""
    datos = {
        "storeCode": "hd-chula-vista",
        "gtin": "036000291452",
        "weightKg": "4",
        "price": {"current": "29.00", "was": "129.00", "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": 3},
        "isClearance": True,
        "purchaseMode": "tienda",
        "taxLocation": "tienda_prueba",
    }
    datos.update(cambios)
    return _obs(
        "29.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        **datos,
    )


def _ficha(buy_box: str | None, momento: dt.datetime, *, otros=None, **listing):
    datos = {"buyBoxPrice": buy_box, **listing}
    otros = {} if otros is None else otros
    return _obs(
        "999.00",
        comercio="amazon",
        publicacion=PUB_AMAZON,
        momento=momento,
        amazonListing=datos,
        **otros,
    )


def _fichas_b1():
    """B1: ranking 6,000 los 7 días que terminan hoy y hace 30 días; botón de compra $119
    hoy y los 6 días anteriores; mínimo de 60 días $109 (hace 20 días)."""
    base = {"rankMain": 6000, "sellersNew": 5}
    fichas = [_ficha("119.00", _momento(horas_antes=2), boughtLastMonth=200, **base)]
    fichas += [_ficha("119.00", _momento(-d), **base) for d in range(1, 7)]
    fichas += [_ficha(None, _momento(-d), **base) for d in range(30, 37)]
    fichas.append(_ficha("109.00", _momento(-20), sellersNew=5))
    return fichas


def _fichas_b14():
    """B14: los datos de B1, pero la ficha de hoy (hace 2 h) no trae botón de compra (sin
    oferta nueva hoy, aunque la de ayer, hace 24 h, sí lo traía: DEC-282). Botón de compra de
    los días anteriores: −1 $140, −2 a −4 $125, −20 $109 → precio habitual en Amazon $125
    (mediana de 5 en 5 días) y mínimo de 60 días $109."""
    base = {"rankMain": 6000, "sellersNew": 5}
    fichas = [_ficha(None, _momento(horas_antes=2), boughtLastMonth=200, **base)]
    botones = {1: "140.00", 2: "125.00", 3: "125.00", 4: "125.00"}
    fichas += [_ficha(botones.get(d), _momento(-d), **base) for d in range(1, 7)]
    fichas += [_ficha(None, _momento(-d), **base) for d in range(30, 37)]
    fichas.append(_ficha("109.00", _momento(-20), sellersNew=5))
    return fichas


def _walmart(precio: str, momento: dt.datetime) -> ObservacionRegistrada:
    return _obs(precio, comercio="tienda-b", publicacion=PUB_WALMART, momento=momento)


def _historial_b1():
    """Walmart en línea: $124 hoy (hace 8 h) y $124 hace 60 días (60 días de historial)."""
    return [_walmart("124.00", _momento(-60)), _walmart("124.00", _momento(horas_antes=8))]


def _historial_b14():
    """Walmart: $124 hoy (hace 8 h) y, en días anteriores, $124 (−60), $110 (−50), $115
    (−45) y $119 (−40, −35, −30). Con las fichas de B14, el precio habitual del producto es
    $119 (mediana de 11) y el de Amazon, $125."""
    dias = {-60: "124.00", -50: "110.00", -45: "115.00", -40: "119.00", -35: "119.00"}
    dias[-30] = "119.00"
    return [
        *(_walmart(p, _momento(d)) for d, p in dias.items()),
        _walmart("124.00", _momento(horas_antes=8)),
    ]


def _hd_en_linea(precio: str = "115.00", **cambios) -> ObservacionRegistrada:
    """B32: la tienda en línea de la misma cadena, hoy, precio normal, disponible confirmada,
    vendida por el comercio."""
    return _obs(
        precio,
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_HD_LINEA,
        momento=_momento(horas_antes=3),
        **cambios,
    )


def _contexto(oferta=None, historial=None, fichas=None) -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=16),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=_oferta_b1() if oferta is None else oferta,
        historial=tuple(_historial_b1() if historial is None else historial),
        fichas_amazon=tuple(_fichas_b1() if fichas is None else fichas),
    )


def _contexto_b14(**otros) -> ContextoEvaluacion:
    return _contexto(historial=_historial_b14(), fichas=_fichas_b14(), **otros)


def _contexto_b32(oferta=None) -> ContextoEvaluacion:
    return _contexto(oferta=oferta, historial=[*_historial_b1(), _hd_en_linea()])


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


# =========================================================================================
# B14 — Sin oferta en Amazon hoy
# =========================================================================================


@pytest.mark.scenario("B14")
def test_b14_referencias():
    contexto = _contexto_b14()
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    assert referencias.precio_habitual_amazon(contexto) == D("125.00")
    assert referencias.sin_oferta_hoy_amazon(contexto) is True
    refs = referencias.calcular_referencias(contexto)
    assert refs.precio_venta_amazon == D("125.00")
    assert refs.precio_habitual == D("119.00")
    assert refs.minimo_60_dias_amazon == D("109.00")
    # Amazon sin oferta hoy no da mercado hoy: queda Walmart, 1 comercio.
    hoy = referencias.mercado_hoy(contexto)
    assert hoy is not None
    assert hoy.precio == D("124.00")
    assert hoy.otras_cadenas == frozenset({"cadena-b"})


@pytest.mark.scenario("B14")
def test_b14_de_punta_a_punta():
    registro = motor.evaluar(_contexto_b14())
    assert registro.referencias.precio_venta_amazon == D("125.00")
    assert registro.referencias.precio_mercado_hoy == D("124.00")
    assert formatear_porcentaje(registro.descuento_real) == "75.6 %"
    # S-28: con precio habitual el anunciado se considera comparado; 1 comercio → no pasa
    # de Precio competitivo.
    assert registro.calidad_precio is CalidadPrecio.PRECIO_COMPETITIVO

    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.precio_venta == D("125.00")
    assert Marca.SIN_OFERTA_HOY.value in amazon.marcas
    assert amazon.costo_venta == D("34.75")  # comisión 18.75 + 14 + 2 + 0
    assert amazon.margen_neto == D("59.00")
    assert amazon.costo_devoluciones == D("4.38")
    assert amazon.castigo == D("8.00")
    assert amazon.margen_ajustado == D("46.62")
    assert formatear_porcentaje(amazon.margen_ajustado_pct) == "149.2 %"
    assert formatear_porcentaje(amazon.rendimiento_mensual_pct) == "121.0 %"
    assert amazon.ganancia_total == D("139.86")
    assert amazon.nivel is Nivel.MUY_RECOMENDABLE

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("94.86")  # 124 × 85% × 90%
    assert local.ganancia_total == D("108.22")
    assert Marca.SIN_OFERTA_HOY.value not in local.marcas

    diferencia = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert formatear_porcentaje(diferencia) == "22.6 %"
    assert registro.canal_elegido is Canal.AMAZON
    # Ya no va a revisión (RN-002 · P5).
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.motivos == ()
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert registro.canal_aviso is Canal.AMAZON


@pytest.mark.scenario("B14")
def test_b14_la_ficha_mas_reciente_sin_boton_aunque_una_anterior_lo_tenga_dec_282():
    """Caso del tester de T25 (T25-1): ficha de hace 30 h con botón $119 y ficha de hace 2 h
    sin botón → sin oferta nueva hoy, para la venta esperada y para el mercado hoy."""
    fichas = [
        _ficha("119.00", _momento(horas_antes=30), sellersNew=5),
        _ficha(None, _momento(horas_antes=2), sellersNew=5),
    ]
    contexto = _contexto(historial=[], fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    assert referencias.mercado_hoy(contexto) is None
    # Una sola observación del botón de compra: sin historial suficiente en Amazon.
    assert referencias.precio_habitual_amazon(contexto) is None
    assert referencias.precio_venta_amazon(contexto) is None
    assert referencias.sin_oferta_hoy_amazon(contexto) is False


@pytest.mark.scenario("B14")
def test_b14_una_ficha_bloqueada_no_es_la_mas_reciente_dec_283():
    fichas = [
        _ficha("119.00", _momento(horas_antes=30), sellersNew=5),
        _ficha(None, _momento(horas_antes=2), sellersNew=5, otros={"blocked": True}),
    ]
    contexto = _contexto(historial=[], fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) == D("119.00")
    assert referencias.precio_venta_amazon(contexto) == D("119.00")
    assert referencias.sin_oferta_hoy_amazon(contexto) is False


@pytest.mark.scenario("B14")
def test_b14_con_oferta_nueva_hoy_no_hay_marca():
    registro = motor.evaluar(_contexto())  # B1: botón de compra $119 hace 2 h
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.precio_venta == D("119.00")
    assert Marca.SIN_OFERTA_HOY.value not in amazon.marcas
    assert referencias.sin_oferta_hoy_amazon(_contexto()) is False


@pytest.mark.scenario("B14")
def test_b14_ficha_fuera_de_las_48_horas_no_es_oferta_nueva_hoy():
    fichas = [_ficha("119.00", _momento(horas_antes=49), sellersNew=5)]
    assert referencias.oferta_nueva_hoy_amazon(_contexto(historial=[], fichas=fichas)) is None
    justo = [_ficha("119.00", _momento(horas_antes=48), sellersNew=5)]
    assert referencias.oferta_nueva_hoy_amazon(_contexto(historial=[], fichas=justo)) == D("119")


@pytest.mark.scenario("B14")
def test_b14_habitual_en_amazon_sin_el_dia_evaluado_y_solo_con_fichas():
    """S-02 con la regla del precio habitual (design.md §10.1, DEC-224 b): un botón de compra
    de hoy anterior a la ficha sin botón no entra en la mediana; Walmart tampoco."""
    fichas = [
        *_fichas_b14(),
        _ficha("200.00", _momento(horas_antes=5), sellersNew=5),
    ]
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    assert referencias.precio_habitual_amazon(contexto) == D("125.00")


@pytest.mark.scenario("B14")
def test_b14_sin_oferta_hoy_ni_habitual_en_amazon_no_hay_venta_ni_marca():
    """Sin historial suficiente en Amazon no hay precio de venta: Amazon cerrado con
    ``SIN PRECIO DE VENTA EN AMAZON`` (su prueba completa es de T15) y sin ``SIN OFERTA HOY``."""
    base = {"rankMain": 6000, "sellersNew": 5}
    fichas = [
        _ficha(None, _momento(horas_antes=2), boughtLastMonth=200, **base),
        *(_ficha(None, _momento(-d), **base) for d in range(1, 7)),
        _ficha("125.00", _momento(-3), **base),
        _ficha("125.00", _momento(-4), **base),
    ]
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.precio_venta_amazon(contexto) is None
    assert referencias.sin_oferta_hoy_amazon(contexto) is False
    amazon = _canal(motor.evaluar(contexto), Canal.AMAZON)
    assert CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON in amazon.causas_cerrado
    assert Marca.SIN_OFERTA_HOY.value not in amazon.marcas


@pytest.mark.scenario("B14")
def test_b14_sin_redondear_y_en_decimal():
    """El precio habitual en Amazon no está en la lista cerrada de montos (DEC-207): con un
    número par, el promedio de las dos centrales sin redondear."""
    base = {"sellersNew": 5}
    fichas = [
        _ficha(None, _momento(horas_antes=2), **base),
        _ficha("100.00", _momento(-1), **base),
        _ficha("100.00", _momento(-2), **base),
        _ficha("100.01", _momento(-3), **base),
        _ficha("100.02", _momento(-4), **base),
        _ficha("100.03", _momento(-5), **base),
        _ficha("100.04", _momento(-6), **base),
    ]
    venta = referencias.precio_venta_amazon(_contexto(historial=[], fichas=fichas))
    assert isinstance(venta, Decimal)
    assert venta == D("100.015")


# =========================================================================================
# B32 — Liquidación en sucursal: cuenta el precio en línea de la misma cadena
# =========================================================================================


@pytest.mark.scenario("B32")
def test_b32_referencias_y_mercado_hoy():
    contexto = _contexto_b32()
    assert referencias.liquidacion_en_sucursal(contexto.oferta.observacion) is True
    hoy = referencias.mercado_hoy(contexto)
    assert hoy is not None
    # mín(Amazon $119, Walmart $124, en línea de la misma cadena $115) = $115.
    assert hoy.precio == D("115.00")
    # Para el mínimo de 2 comercios de RN-012 la misma cadena no cuenta.
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})
    assert referencias.calcular_referencias(contexto).precio_habitual == D("119.00")


@pytest.mark.scenario("B32")
def test_b32_de_punta_a_punta():
    registro = motor.evaluar(_contexto_b32())
    assert registro.referencias.precio_mercado_hoy == D("115.00")
    # Competencia más barata: no (115 ≥ 101.15).
    todas = set(registro.marcas).union(*(c.marcas for c in registro.canales))
    assert Marca.COMPETENCIA_MAS_BARATA.value not in todas
    # Buena oferta: 2 comercios (Amazon y Walmart) y 29 ≤ 115 × 1.02 = 117.30.
    assert registro.calidad_precio is CalidadPrecio.BUENA_OFERTA

    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.margen_ajustado == D("44.73")
    assert amazon.unidades == 3
    assert amazon.ganancia_total == D("134.19")

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("87.98")  # 115 × 85% × 90% = 87.975
    assert local.margen_neto == D("47.23")
    assert formatear_porcentaje(local.margen_neto_pct) == "151.1 %"
    assert local.castigo == D("0.00")
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "151.1 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("94.46")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas

    diferencia = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert formatear_porcentaje(diferencia) == "29.6 %"
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert registro.canal_aviso is Canal.AMAZON


@pytest.mark.scenario("B32")
def test_b32_sin_liquidacion_el_precio_en_linea_no_cuenta():
    """Si la oferta de la sucursal no fuera liquidación, el mercado hoy sigue en $119 (D1)."""
    contexto = _contexto_b32(oferta=_oferta_b1(isClearance=False))
    assert referencias.liquidacion_en_sucursal(contexto.oferta.observacion) is False
    hoy = referencias.mercado_hoy(contexto)
    assert hoy.precio == D("119.00")
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})


@pytest.mark.scenario("B32")
def test_b32_otra_sucursal_de_la_cadena_no_cuenta_aunque_sea_liquidacion():
    """La excepción es del precio en línea; otra sucursal de la misma cadena no cuenta."""
    otra = _obs(
        "100.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_HD_OTRA_SUCURSAL,
        momento=_momento(horas_antes=1),
        storeCode="hd-national-city",
        purchaseMode="tienda",
        availability={"state": "in_stock", "quantity": 4},
        isClearance=True,
    )
    hoy = referencias.mercado_hoy(_contexto(historial=[*_historial_b1(), otra]))
    assert hoy.precio == D("119.00")


@pytest.mark.scenario("B32")
def test_b32_otro_codigo_de_la_misma_cadena_y_recoger_en_tienda_cuentan_como_en_linea():
    linea = _obs(
        "112.00",
        comercio="tienda-prueba-linea",
        publicacion=PUB_HD_LINEA,
        momento=_momento(horas_antes=1),
        purchaseMode="recoleccion",
    )
    hoy = referencias.mercado_hoy(_contexto(historial=[*_historial_b1(), linea]))
    assert hoy.precio == D("112.00")
    assert hoy.otras_cadenas == frozenset({"amazon", "cadena-b"})


@pytest.mark.scenario("B32")
def test_b32_liquidacion_en_linea_no_es_liquidacion_en_sucursal():
    oferta = _oferta_b1(purchaseMode="envio", availability={"state": "in_stock_confirmed"})
    contexto = _contexto_b32(oferta=oferta)
    assert referencias.liquidacion_en_sucursal(contexto.oferta.observacion) is False
    assert referencias.mercado_hoy(contexto).precio == D("119.00")


@pytest.mark.scenario("B32")
def test_b32_el_en_linea_de_la_cadena_sigue_el_filtro_del_mercado_hoy():
    """La excepción no salta S-03: un agotado reciente de la tienda en línea no da precio."""
    agotado = _hd_en_linea(availability={"state": "out_of_stock"})
    hoy = referencias.mercado_hoy(_contexto(historial=[*_historial_b1(), agotado]))
    assert hoy.precio == D("119.00")
