"""Pruebas independientes de oip-tester para T16: precio de venta esperado en Amazon sin oferta
nueva hoy (S-02, ``SIN OFERTA HOY``) y comercio = cadena con su excepción en liquidación en
sucursal (DEC-216), para el precio de mercado hoy y para el mínimo de comercios de RN-012.

Fuentes: REQ-2026-0001 §3.2 paso 3 (comercio = cadena; precio de venta esperado en Amazon),
§3.2.1, §5 (B1, B14, B28, B32) y §13 S-02, S-05 y S-28; RN-002 v2 §4.1 y §4.2; design.md §10
puntos 1, 3 y 4; DEC-216, DEC-224 b, DEC-261, DEC-282, DEC-283, DEC-286 y DEC-287.

Los datos y los resultados esperados se copian del REQ. El fixture es propio: otra historia de
precios que la del developer, con los mismos valores de referencia que fija el "Dado" (precio
habitual $119, habitual en Amazon $125, mínimo de 60 días $109, mercado hoy $124 / $115).

Fixtures sintéticos (DEC-194): comercios ficticios con subdominios de example.com; ninguna
prueba abre una URL. Instante explícito en ``America/Tijuana`` (PAR-01), sin reloj, sin red,
sin aleatoriedad y sin depender de la zona de la máquina.
"""

from __future__ import annotations

import datetime as dt
import itertools
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_tienda_prueba import (
    BASE,
    SUCURSAL_PRUEBA,
    TIENDA_PRUEBA,
    TIENDA_PRUEBA_2,
    con_sucursales_prueba,
)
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

# --- Configuración -------------------------------------------------------------------------
# tienda-prueba hace de Home Depot (cadena de la oferta; su sucursal es tp-cv); tienda-prueba-2
# hace de Walmart. tp-web es otro código de comercio de la cadena tienda-prueba (la tienda en
# línea con su propio código): la cadena sale de PAR-02, no del código.
_WEB = "tp-web"
_EXTRA = (
    f"  {_WEB}: {{chain: {TIENDA_PRUEBA}, domains: [web.example.com], amazon_listing: false}}\n"
)


def _config():
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace("\nretailers:\n", "\nretailers:\n" + _EXTRA, 1)
    return cargar_configuracion_texto(texto, origen="t16-tester")


CONFIG = _config()
TIJUANA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 14, 13, 0, tzinfo=TIJUANA)  # fuera de temporada (S-10)
PRODUCTO = UUID(int=0x1616_0000)
PUB_OFERTA = UUID(int=0x1616_0001)
PUB_AMAZON = UUID(int=0x1616_0002)
PUB_WALMART = UUID(int=0x1616_0003)
PUB_HD_LINEA = UUID(int=0x1616_0004)
PUB_HD_OTRA = UUID(int=0x1616_0005)
PUB_WEB = UUID(int=0x1616_0006)

_DOMINIO = {
    TIENDA_PRUEBA: "example.com",
    TIENDA_PRUEBA_2: "otra.example.com",
    _WEB: "web.example.com",
    "amazon": "amazon.example.com",
}
_ids = itertools.count(0x1616_1000)


def _hace(*, dias: int = 0, horas: float = 0) -> dt.datetime:
    return INSTANTE - dt.timedelta(days=dias, hours=horas)


def _obs(
    precio: str, comercio: str, *, publicacion: UUID, momento: dt.datetime, **cambios
) -> ObservacionRegistrada:
    datos = {
        "retailerCode": comercio,
        "productUrl": f"https://{_DOMINIO[comercio]}/p/t16t",
        "title": "Sierra circular sintética T16",
        "brand": "MarcaT",
        "model": "SCT-16",
        "category": "tools",
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "isClearance": False,
        "extractedAt": momento.isoformat(),
        "blocked": False,
    }
    datos.update(cambios)
    ident = UUID(int=next(_ids))
    return ObservacionRegistrada(leer_observacion(datos), ident, publicacion, PRODUCTO)


def _oferta(**cambios) -> ObservacionRegistrada:
    """B1: sucursal de Home Depot Chula Vista en **liquidación**, herramientas, 4 kg, código
    confirmado, vendida por el comercio, $29.00 con tachado $129.00, "3 disponibles" hace
    2 h; impuesto de la tienda 7.75% (REQ §5)."""
    datos = {
        "storeCode": SUCURSAL_PRUEBA,
        "gtin": "036000291452",
        "weightKg": "4",
        "price": {"current": "29.00", "was": "129.00", "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": 3},
        "isClearance": True,
        "purchaseMode": "tienda",
        "taxLocation": "tienda_prueba",
    }
    datos.update(cambios)
    return _obs("29.00", TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_hace(horas=2), **datos)


def _ficha(boton: str | None, momento: dt.datetime, **otros) -> ObservacionRegistrada:
    """Ficha de Amazon con ranking 6,000, 5 vendedores y 200 comprados (B1)."""
    listing = {"buyBoxPrice": boton, "rankMain": 6000, "sellersNew": 5, "boughtLastMonth": 200}
    return _obs(
        "1.00", "amazon", publicacion=PUB_AMAZON, momento=momento, amazonListing=listing, **otros
    )


def _rangos_sin_boton() -> list[ObservacionRegistrada]:
    """Ranking de los 7 días que terminan hoy y de los 7 que terminan hace 30 días, sin botón
    de compra (no aportan precio)."""
    dias = [*range(0, 7), *range(30, 37)]
    return [_ficha(None, _hace(dias=d, horas=4)) for d in dias]


def _walmart(precio: str, momento: dt.datetime, **cambios) -> ObservacionRegistrada:
    return _obs(precio, TIENDA_PRUEBA_2, publicacion=PUB_WALMART, momento=momento, **cambios)


# --- B14: fixture propio -------------------------------------------------------------------
# Botón de compra de Amazon en días anteriores: −1 (hace 20 h, dentro de las 48 h) $125,
# −3 $125, −5 $130, −10 $109, −15 $125 → habitual en Amazon = mediana(109, 125, 125, 125, 130)
# = $125 (5 observaciones en 5 días: historial suficiente). Mínimo de 60 días $109.
# Hoy, hace 1 h, la ficha más reciente **no** trae botón de compra (DEC-282).
# Walmart: −60 $100, −45 $110, −30 $119, −20 $119, −8 $119, −2 $124; hoy $124 hace 8 h.
# Precio habitual del producto: mediana de 11 = (100, 109, 110, 119, 119, 119, 124, 125, 125,
# 125, 130) → $119.


def _fichas_b14() -> list[ObservacionRegistrada]:
    botones = {10: "109.00", 15: "125.00", 5: "130.00", 3: "125.00"}
    fichas = [_ficha(p, _hace(dias=d, horas=1)) for d, p in botones.items()]
    fichas.append(_ficha("125.00", _hace(horas=20)))
    fichas.append(_ficha(None, _hace(horas=1)))
    return [*_rangos_sin_boton(), *fichas]


def _historial_b14() -> list[ObservacionRegistrada]:
    dias = {60: "100.00", 45: "110.00", 30: "119.00", 20: "119.00", 8: "119.00", 2: "124.00"}
    return [
        *(_walmart(p, _hace(dias=d, horas=3)) for d, p in dias.items()),
        _walmart("124.00", _hace(horas=8)),
    ]


# --- B32: fixture propio -------------------------------------------------------------------
# B1: hoy Amazon (botón) $119 hace 3 h y Walmart $124 hace 8 h; mínimo de 60 días $109 (−40);
# precio habitual $119 = mediana de 8 observaciones en 6 días:
# Amazon −1 $119, −2 $119, −5 $119, −40 $109; Walmart −1 $124, −2 $115, −6 $130, −60 $119.
# Además, homedepot.com (misma cadena, en línea) hoy $115, precio normal, disponible
# confirmada, vendido por el comercio.


def _fichas_b1() -> list[ObservacionRegistrada]:
    botones = {1: "119.00", 2: "119.00", 5: "119.00", 40: "109.00"}
    fichas = [_ficha(p, _hace(dias=d, horas=2)) for d, p in botones.items()]
    fichas.append(_ficha("119.00", _hace(horas=3)))
    return [*_rangos_sin_boton(), *fichas]


def _historial_b1() -> list[ObservacionRegistrada]:
    dias = {1: "124.00", 2: "115.00", 6: "130.00", 60: "119.00"}
    return [
        *(_walmart(p, _hace(dias=d, horas=5)) for d, p in dias.items()),
        _walmart("124.00", _hace(horas=8)),
    ]


def _hd_linea(precio: str = "115.00", **cambios) -> ObservacionRegistrada:
    return _obs(precio, TIENDA_PRUEBA, publicacion=PUB_HD_LINEA, momento=_hace(horas=5), **cambios)


def _contexto(oferta=None, historial=(), fichas=()) -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=0x1616),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=_oferta() if oferta is None else oferta,
        historial=tuple(historial),
        fichas_amazon=tuple(fichas),
    )


def _b14(**kw) -> ContextoEvaluacion:
    return _contexto(historial=_historial_b14(), fichas=_fichas_b14(), **kw)


def _b32(oferta=None, extra=None) -> ContextoEvaluacion:
    historial = [*_historial_b1(), _hd_linea()] if extra is None else [*_historial_b1(), *extra]
    return _contexto(oferta=oferta, historial=historial, fichas=_fichas_b1())


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


def _todas_las_marcas(registro) -> set[str]:
    return set(registro.marcas).union(*(c.marcas for c in registro.canales))


# =========================================================================================
# B14 — Sin oferta en Amazon hoy
# =========================================================================================


@pytest.mark.scenario("B14")
def test_b14_referencias_del_dado():
    contexto = _b14()
    refs = referencias.calcular_referencias(contexto)
    assert refs.precio_habitual == D("119")
    assert refs.minimo_60_dias_amazon == D("109.00")
    # Sin oferta nueva hoy: la ficha de hace 1 h no trae botón (la de hace 20 h sí, DEC-282).
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    assert referencias.precio_habitual_amazon(contexto) == D("125")
    assert refs.precio_venta_amazon == D("125")
    # Mercado hoy $124 (Walmart, 1 comercio): Amazon sin oferta hoy no cuenta.
    hoy = referencias.mercado_hoy(contexto)
    assert hoy is not None
    assert hoy.precio == D("124.00")
    assert hoy.otras_cadenas == frozenset({TIENDA_PRUEBA_2})


@pytest.mark.scenario("B14")
def test_b14_entonces_completo():
    registro = motor.evaluar(_b14())
    assert registro.referencias.precio_venta_amazon == D("125")
    assert registro.referencias.precio_mercado_hoy == D("124.00")
    assert registro.calidad_precio is CalidadPrecio.PRECIO_COMPETITIVO  # S-28, 1 comercio

    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.precio_venta == D("125.00")
    assert Marca.SIN_OFERTA_HOY.value in amazon.marcas
    assert amazon.costo_venta == D("34.75")  # comisión 18.75 + envío 14 + empaque 2
    assert amazon.margen_neto == D("59.00")
    assert amazon.costo_devoluciones == D("4.38")
    assert amazon.castigo == D("8.00")
    assert amazon.margen_ajustado == D("46.62")
    assert formatear_porcentaje(amazon.margen_ajustado_pct) == "149.2 %"
    assert formatear_porcentaje(amazon.rendimiento_mensual_pct) == "121.0 %"
    assert amazon.ganancia_total == D("139.86")
    assert amazon.nivel is Nivel.MUY_RECOMENDABLE

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("94.86")
    assert local.ganancia_total == D("108.22")

    dif = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert formatear_porcentaje(dif) == "22.6 %"
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    # Ya no va a revisión (RN-002 · P5): sin motivos.
    assert registro.motivos == ()
    # La marca es del canal Amazon; no aparece en venta local.
    assert Marca.SIN_OFERTA_HOY.value not in local.marcas


@pytest.mark.scenario("B14")
def test_b14_caso_t25_ficha_de_30h_con_boton_y_de_2h_sin_boton():
    """T25-4 / DEC-282: ficha hace 30 h con $119 y hace 2 h sin botón → sin oferta nueva hoy,
    igual para la venta esperada que para el mercado hoy. Con historial en Amazon, la venta
    sale del habitual en Amazon con ``SIN OFERTA HOY``."""
    fichas = [f for f in _fichas_b14() if f.observacion.extracted_at < _hace(horas=19)]
    fichas += [_ficha("119.00", _hace(horas=30)), _ficha(None, _hace(horas=2))]
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    hoy = referencias.mercado_hoy(contexto)
    assert hoy.precio == D("124.00")
    assert "amazon" not in hoy.otras_cadenas
    # Botones −3 $125, −5 $130, −10 $109, −15 $125 y −2 (hace 30 h) $119:
    # mediana(109, 119, 125, 125, 130) = $125.
    assert referencias.precio_venta_amazon(contexto) == D("125")
    assert referencias.sin_oferta_hoy_amazon(contexto) is True
    amazon = _canal(motor.evaluar(contexto), Canal.AMAZON)
    assert Marca.SIN_OFERTA_HOY.value in amazon.marcas


@pytest.mark.scenario("B14")
def test_b14_el_orden_es_por_extracted_at_no_por_el_orden_de_llegada():
    """La más reciente se elige por ``extractedAt`` aunque en el contexto venga primero."""
    fichas = [_ficha(None, _hace(horas=1)), _ficha("119.00", _hace(horas=10))]
    contexto = _contexto(fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    invertidas = [_ficha("119.00", _hace(horas=1)), _ficha(None, _hace(horas=10))]
    assert referencias.oferta_nueva_hoy_amazon(_contexto(fichas=invertidas)) == D("119.00")


def test_dec_283_ficha_bloqueada_no_es_la_mas_reciente():
    fichas = [_ficha("119.00", _hace(horas=30)), _ficha(None, _hace(horas=1), blocked=True)]
    contexto = _contexto(fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) == D("119.00")
    assert referencias.sin_oferta_hoy_amazon(contexto) is False
    assert referencias.mercado_hoy(contexto).precio == D("119.00")


def test_dec_283_bloqueada_con_boton_tampoco_da_oferta():
    """Una consulta bloqueada no es observación ni aunque traiga un botón de compra."""
    fichas = [_ficha(None, _hace(horas=30)), _ficha("80.00", _hace(horas=1), blocked=True)]
    assert referencias.oferta_nueva_hoy_amazon(_contexto(fichas=fichas)) is None


def test_dec_283_precio_invalido_en_otra_publicacion_no_es_la_mas_reciente():
    """Mercado hoy: la consulta más reciente de Walmart trae precio inválido ($0.00); cuenta la
    anterior dentro de las 48 h ($124)."""
    historial = [_walmart("124.00", _hace(horas=20)), _walmart("0.00", _hace(horas=1))]
    hoy = referencias.mercado_hoy(_contexto(historial=historial))
    assert hoy is not None
    assert hoy.precio == D("124.00")


def test_sin_oferta_hoy_no_aparece_con_oferta_nueva_hoy():
    registro = motor.evaluar(_b32(extra=[]))  # B1: botón $119 hace 3 h
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.precio_venta == D("119.00")
    assert Marca.SIN_OFERTA_HOY.value not in _todas_las_marcas(registro)


def test_sin_oferta_hoy_ni_habitual_cierra_amazon_sin_la_marca():
    """REQ §3.2 paso 3 y §3.2.1: sin oferta hoy ni habitual en Amazon → cerrado con
    ``SIN PRECIO DE VENTA EN AMAZON``; ``SIN OFERTA HOY`` no aplica (lectura T16-4)."""
    fichas = [*_rangos_sin_boton(), _ficha("125.00", _hace(dias=3))]  # 1 botón: insuficiente
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.precio_venta_amazon(contexto) is None
    amazon = _canal(motor.evaluar(contexto), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON in amazon.causas_cerrado
    assert Marca.SIN_OFERTA_HOY.value not in amazon.marcas


def test_habitual_en_amazon_solo_nuevo_vendido_por_el_comercio_y_sin_hoy():
    """S-02 con la regla de §10.1 (lectura T16-1): una ficha usada o de vendedor externo no
    entra, y tampoco un botón de hoy anterior a la ficha sin botón."""
    fichas = [
        *_fichas_b14(),
        _ficha("10.00", _hace(dias=4), condition="used"),
        _ficha("11.00", _hace(dias=6), seller="externo"),
        _ficha("999.00", _hace(horas=3)),
    ]
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.oferta_nueva_hoy_amazon(contexto) is None
    assert referencias.precio_habitual_amazon(contexto) == D("125")


def test_borde_t15_a_ventana_del_habitual_y_del_minimo_desfasadas():
    """Borde que dejó el tester de T15: un botón de hace exactamente 60 días cuenta para el
    habitual en Amazon (días −60 a −1, §10.1) y no para el mínimo de 60 días (−59 a 0, S-01,
    DEC-287). Las dos ventanas siguen su fuente; se fija el comportamiento."""
    fichas = [
        _ficha(None, _hace(horas=1)),
        _ficha("50.00", _hace(dias=60, horas=1)),
        *(_ficha("120.00", _hace(dias=d)) for d in (1, 2, 3, 4)),
    ]
    contexto = _contexto(fichas=fichas)
    # Mediana de (50, 120, 120, 120, 120) = 120; mínimo de 60 días = 120 (no 50).
    assert referencias.precio_habitual_amazon(contexto) == D("120.00")
    assert referencias.minimo_60_dias_amazon(contexto) == D("120.00")
    # Un día después ya no entra en el habitual: 4 botones → sin historial suficiente.
    fichas_61 = [f for f in fichas if f.observacion.amazon_listing.buy_box_price != D("50.00")]
    fichas_61.append(_ficha("50.00", _hace(dias=61, horas=1)))
    assert referencias.precio_habitual_amazon(_contexto(fichas=fichas_61)) is None


def test_borde_t15_b_sin_habitual_en_amazon_pero_con_minimo_de_60_dias():
    """Borde que dejó el tester de T15: pocas ofertas de Amazon (sin historial suficiente)
    → Amazon cerrado sin precio de venta, pero hay mínimo de 60 días, así que el castigo local
    es 50% del exceso sobre ese mínimo (S-05), no el 10% de B28."""
    fichas = [*_rangos_sin_boton(), _ficha("90.00", _hace(dias=3)), _ficha("90.00", _hace(dias=9))]
    contexto = _contexto(historial=_historial_b14(), fichas=fichas)
    assert referencias.precio_venta_amazon(contexto) is None
    assert referencias.minimo_60_dias_amazon(contexto) == D("90.00")
    registro = motor.evaluar(contexto)
    amazon = _canal(registro, Canal.AMAZON)
    assert CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON in amazon.causas_cerrado
    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("94.86")  # 124 × 85% × 90%
    assert local.castigo == D("2.43")  # 50% × (94.86 − 90) = 2.43, no 10% × 94.86 = 9.49


# =========================================================================================
# B32 — Liquidación en sucursal: cuenta el precio en línea de la misma cadena
# =========================================================================================


@pytest.mark.scenario("B32")
def test_b32_mercado_hoy_y_comercios():
    contexto = _b32()
    assert referencias.calcular_referencias(contexto).precio_habitual == D("119")
    hoy = referencias.mercado_hoy(contexto)
    assert hoy.precio == D("115.00")  # mín(Amazon 119, Walmart 124, homedepot.com 115)
    # Para el mínimo de 2 comercios de RN-012, la misma cadena no cuenta.
    assert hoy.otras_cadenas == frozenset({"amazon", TIENDA_PRUEBA_2})


@pytest.mark.scenario("B32")
def test_b32_entonces_completo():
    registro = motor.evaluar(_b32())
    assert registro.referencias.precio_mercado_hoy == D("115.00")
    assert Marca.COMPETENCIA_MAS_BARATA.value not in _todas_las_marcas(registro)  # 115 ≥ 101.15
    assert registro.calidad_precio is CalidadPrecio.BUENA_OFERTA  # 29 ≤ 117.30, 2 comercios

    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.precio_venta == D("119.00")
    assert amazon.margen_ajustado == D("44.73")
    assert amazon.unidades == 3
    assert amazon.ganancia_total == D("134.19")

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("87.98")
    assert local.margen_neto == D("47.23")
    assert formatear_porcentaje(local.margen_neto_pct) == "151.1 %"
    assert local.castigo == D("0.00")
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "151.1 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("94.46")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas

    dif = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert formatear_porcentaje(dif) == "29.6 %"
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE


@pytest.mark.scenario("B32")
def test_b32_sin_liquidacion_el_mercado_sigue_en_119():
    """Último punto de B32 (D1): si la oferta de la sucursal no fuera liquidación, el precio
    de homedepot.com no contaría y el mercado hoy seguiría en $119."""
    hoy = referencias.mercado_hoy(_b32(oferta=_oferta(isClearance=False)))
    assert hoy.precio == D("119.00")
    assert hoy.otras_cadenas == frozenset({"amazon", TIENDA_PRUEBA_2})


def test_cadena_otra_sucursal_no_cuenta_ni_en_liquidacion():
    otra = _obs(
        "99.00",
        TIENDA_PRUEBA,
        publicacion=PUB_HD_OTRA,
        momento=_hace(horas=1),
        storeCode="tp-otra",
        purchaseMode="tienda",
        availability={"state": "in_stock", "quantity": 5},
        isClearance=True,
    )
    hoy = referencias.mercado_hoy(_b32(extra=[otra]))
    assert hoy.precio == D("119.00")


def test_cadena_por_par_02_no_por_el_codigo_del_comercio():
    """Otro código de comercio de la misma cadena (PAR-02): sin liquidación no cuenta; en
    liquidación en sucursal cuenta para el precio, no para los comercios de RN-012."""
    web = _obs("110.00", _WEB, publicacion=PUB_WEB, momento=_hace(horas=6))
    sin = referencias.mercado_hoy(_b32(oferta=_oferta(isClearance=False), extra=[web]))
    assert sin.precio == D("119.00")
    con = referencias.mercado_hoy(_b32(extra=[web]))
    assert con.precio == D("110.00")
    assert con.otras_cadenas == frozenset({"amazon", TIENDA_PRUEBA_2})


def test_cadena_la_excepcion_respeta_el_filtro_y_la_antiguedad():
    """La excepción no salta S-03 ni las 48 h: la tienda en línea de la cadena con vendedor
    externo, agotada o de hace 49 h no da precio."""
    externo = _hd_linea(seller="externo")
    viejo = _obs("100.00", TIENDA_PRUEBA, publicacion=PUB_HD_LINEA, momento=_hace(horas=49))
    for extra in ([externo], [viejo], [_hd_linea(availability={"state": "out_of_stock"})]):
        assert referencias.mercado_hoy(_b32(extra=extra)).precio == D("119.00")


def test_cadena_rn_012_solo_la_misma_cadena_no_alcanza_dos_comercios():
    """B14 con liquidación en sucursal y homedepot.com a $115: Amazon sin oferta hoy y la
    misma cadena no cuenta como comercio → 1 comercio (Walmart), calidad Precio competitivo
    aunque el mercado hoy baje a $115."""
    contexto = _contexto(historial=[*_historial_b14(), _hd_linea()], fichas=_fichas_b14())
    hoy = referencias.mercado_hoy(contexto)
    assert hoy.precio == D("115.00")
    assert hoy.otras_cadenas == frozenset({TIENDA_PRUEBA_2})
    assert motor.evaluar(contexto).calidad_precio is CalidadPrecio.PRECIO_COMPETITIVO


def test_cadena_la_propia_publicacion_de_la_oferta_nunca_cuenta():
    """Una observación anterior de la misma publicación de la oferta (sucursal, hace 10 h)
    no entra al mercado hoy aunque sea la cadena en liquidación."""
    previa = _obs(
        "20.00",
        TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_hace(horas=10),
        storeCode=SUCURSAL_PRUEBA,
        purchaseMode="tienda",
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
    )
    assert referencias.mercado_hoy(_b32(extra=[previa])).precio == D("119.00")
