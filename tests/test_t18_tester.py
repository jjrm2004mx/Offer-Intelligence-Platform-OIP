"""Pruebas independientes de oip-tester para T18 (PR #64): caminos a ``DESCARTADA`` por
``MERCADO YA BARATO``, ``SIN CANAL DISPONIBLE`` y ``MARGEN NEGATIVO`` (REQ §3.2.3, §3.2.4;
DEC-198), la demanda local baja que cierra la venta local (RN-017), las invariantes del
registro por estado del canal (decisión 14 del #34; REQ §3.2.1, §3.2.2; DEC-224 a) y el canal
con 0 unidades sin nivel (DEC-285). Escenarios B3, B22, B23 y B29.

Los datos y los resultados esperados se copian de REQ-2026-0001 v2.9 (§5), no del código. Los
fixtures son propios (no se importan los del developer). B3 y B29: con la lectura vigente del
mínimo de 60 días de Amazon (incluye el día evaluado; DEC-287), "hoy Amazon con botón de
compra" y "sin mínimo de 60 días" no se pueden dar a la vez; el castigo del REQ queda en
``xfail(strict=True)`` y una prueba aparte fija, con números, lo que da la lectura vigente.

Fixtures sintéticos: comercios ficticios de example.com y las sucursales de
``config_tienda_prueba``; ninguna prueba abre una URL. Instante explícito, sin reloj.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_tienda_prueba import (
    SUCURSAL_PRUEBA,
    TIENDA_PRUEBA,
    TIENDA_PRUEBA_2,
    configuracion_con_sucursales_prueba,
)
from oip.catalogos import (
    CalidadPrecio,
    Canal,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    EstadoCanal,
    Marca,
    Motivo,
    Nivel,
    Resultado,
)
from oip.dinero import formatear_porcentaje
from oip.entradas.capturas import leer_captura
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor
from oip.evaluacion.contexto import (
    ContextoEvaluacion,
    EvaluacionCanal,
    ObservacionRegistrada,
)

D = Decimal

CONFIG = configuracion_con_sucursales_prueba()
TIJUANA = ZoneInfo("America/Tijuana")
AHORA = dt.datetime(2026, 9, 9, 12, 0, tzinfo=TIJUANA)  # fuera de la temporada de juguetes
PRODUCTO = UUID(int=0x7180_0000)
PUB_PROPIA = UUID(int=0x7180_0001)
PUB_AMAZON = UUID(int=0x7180_0002)
PUB_CADENA2 = UUID(int=0x7180_0003)

_ids = iter(range(0x7180_1000, 0x7180_FFFF))
_URL = {
    TIENDA_PRUEBA: "https://tienda.example.com/item/t18-tester",
    TIENDA_PRUEBA_2: "https://otra.example.com/item/t18-tester",
    "amazon": "https://amazon.example.com/dp/T18TESTER",
}


def _hace(dias: int = 0, horas: int = 0) -> dt.datetime:
    return AHORA - dt.timedelta(days=dias, hours=horas)


def _pct(valor: Decimal | None) -> str:
    return formatear_porcentaje(valor).removesuffix(" %")


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


def _obs(
    comercio: str,
    publicacion: UUID,
    momento: dt.datetime,
    precio: str,
    *,
    categoria: str,
    producto: dict,
    **campos,
) -> ObservacionRegistrada:
    datos = {
        "retailerCode": comercio,
        "productUrl": _URL[comercio],
        "category": categoria,
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": momento.isoformat(),
        "blocked": False,
        **producto,
        **campos,
    }
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_ids)), publicacion, PRODUCTO
    )


def _contexto(oferta, historial=(), fichas=(), **extra) -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=next(_ids)),
        instante=AHORA,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=oferta,
        historial=tuple(historial),
        fichas_amazon=tuple(fichas),
        **extra,
    )


def _demanda_baja(categoria: str):
    return leer_captura(
        "local_demand", {"category": categoria, "level": "low", "date": "2026-09-01"}, zona=TIJUANA
    )


# =========================================================================================
# B2 (taladro), base de B22, B23 y B29
# =========================================================================================
_TALADRO = {"title": "Taladro sintetico", "brand": "MarcaX", "model": "TX-200"}
_GTIN = "036000291452"


def _taladro(comercio, publicacion, momento, precio, **campos):
    return _obs(
        comercio, publicacion, momento, precio, categoria="tools", producto=_TALADRO, **campos
    )


def _oferta_b2(precio: str = "79.00", **cambios) -> ObservacionRegistrada:
    """B2: tienda física (no liquidación), herramientas, 2 kg, código confirmado, $79.00 con
    tachado $199.00, "4 disponibles" hace 2 h; tienda a 7.75%."""
    campos = {
        "storeCode": SUCURSAL_PRUEBA,
        "gtin": _GTIN,
        "weightKg": "2",
        "price": {"current": precio, "was": "199.00", "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": 4},
        "isClearance": False,
        "purchaseMode": "tienda",
        "taxLocation": "tienda_prueba",
        **cambios,
    }
    return _taladro(TIENDA_PRUEBA, PUB_PROPIA, _hace(horas=2), precio, **campos)


def _historial_b2() -> list[ObservacionRegistrada]:
    """Precio habitual $149: 8 observaciones propias en 6 días distintos (dentro de 60 días),
    todas a $149; la segunda cadena a $152 hoy (hace 6 h)."""
    propias = [
        _taladro(TIENDA_PRUEBA, PUB_PROPIA, _hace(dias=d, horas=h), "149.00",
                 storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda")
        for d, h in ((2, 0), (5, 0), (9, 0), (14, 0), (14, 30), (21, 0), (33, 0), (33, 30))
    ]  # fmt: skip
    otra = _taladro(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(horas=6), "152.00")
    return [*propias, otra]


def _ficha_taladro(momento, buy_box: str | None, **listing):
    return _taladro(
        "amazon", PUB_AMAZON, momento, "1.00", amazonListing={"buyBoxPrice": buy_box, **listing}
    )


def _fichas_b2(ranking: int | None) -> list[ObservacionRegistrada]:
    """Amazon como B2: botón de compra $149 hoy, 9 vendedores, 300 comprados; ``ranking`` hoy
    (``None`` = sin ranking); mínimo de 60 días $139 (botón de compra hace 25 días)."""
    hoy = {"sellersNew": 9, "boughtLastMonth": 300}
    if ranking is not None:
        hoy["rankMain"] = ranking
    return [
        _ficha_taladro(_hace(horas=1), "149.00", **hoy),
        _ficha_taladro(_hace(dias=25), "139.00", sellersNew=9),
    ]


def _comparables_b2():
    return tuple(
        leer_captura(
            "local_comparable",
            {"brand": _TALADRO["brand"], "model": _TALADRO["model"], "condition": "new",
             "askingPrice": p, "currency": "USD", "city": "san_diego", "date": "2026-09-01",
             "sold": False},
            zona=TIJUANA,
        )
        for p in ("135", "139", "150")
    )  # fmt: skip


def _estimado_taladro(precio: str):
    return leer_captura(
        "local_estimate",
        {"brand": _TALADRO["brand"], "model": _TALADRO["model"], "price": precio,
         "date": "2026-09-01"},
        zona=TIJUANA,
    )  # fmt: skip


def _contexto_taladro(
    *,
    oferta=None,
    historial=None,
    ranking: int | None = 200_000,
    fichas=None,
    estimado: str = "129",
    demanda_baja: bool = False,
) -> ContextoEvaluacion:
    return _contexto(
        _oferta_b2() if oferta is None else oferta,
        _historial_b2() if historial is None else historial,
        _fichas_b2(ranking) if fichas is None else fichas,
        comparables=_comparables_b2(),
        estimados=(_estimado_taladro(estimado),),
        demanda_local=(_demanda_baja("tools"),) if demanda_baja else (),
    )


def _amazon_cerrado_por_ranking(registro) -> None:
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON in amazon.causas_cerrado
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON.value in amazon.marcas
    # Cerrado: sin ajustado, nivel ni nivel_calculado (§3.2.1, §3.2.2; DEC-224 a).
    assert (amazon.margen_ajustado, amazon.nivel, amazon.nivel_calculado) == (None, None, None)
    assert (amazon.unidades, amazon.rendimiento_mensual_pct) == (None, None)


# --- Control: B2 con este fixture da lo del REQ ------------------------------------------


@pytest.mark.scenario("B2")
def test_control_el_fixture_de_b2_da_vigilar_venta_local():
    """Control del fixture propio: con el ranking de B2 (8,500) da lo de B2 (Vigilar, local)."""
    registro = motor.evaluar(_contexto_taladro(ranking=8500))
    assert _pct(registro.descuento_real) == "47.0"
    assert registro.costo_compra == D("85.12")
    assert _canal(registro, Canal.AMAZON).margen_ajustado == D("17.31")
    local = _canal(registro, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto) == (D("116.10"), D("21.48"))
    assert (registro.resultado, registro.canal_elegido, local.nivel) == (
        Resultado.NIVEL_ASIGNADO,
        Canal.LOCAL,
        Nivel.VIGILAR,
    )


# =========================================================================================
# B22 — Sin canal disponible
# =========================================================================================


@pytest.mark.scenario("B22")
def test_b22_tester_los_dos_canales_cerrados_descartada():
    """REQ B22: B2 con ranking 200,000 y demanda local de herramientas baja → Amazon cerrado
    (`DEMANDA INSUFICIENTE EN AMAZON`) y local cerrado; real 47.0% → DESCARTADA,
    `SIN CANAL DISPONIBLE`."""
    registro = motor.evaluar(_contexto_taladro(demanda_baja=True))

    _amazon_cerrado_por_ranking(registro)
    # Cerrado: el margen neto queda informativo (§3.2.1): B2 Amazon $27.53.
    assert _canal(registro, Canal.AMAZON).margen_neto == D("27.53")
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.DEMANDA_LOCAL_BAJA in local.causas_cerrado
    assert (local.margen_ajustado, local.nivel, local.nivel_calculado) == (None, None, None)
    assert _pct(registro.descuento_real) == "47.0"

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.SIN_CANAL_DISPONIBLE
    assert registro.motivos == (Motivo.SIN_CANAL_DISPONIBLE,)
    assert (registro.canal_elegido, registro.nivel_aviso, registro.canal_aviso) == (
        None,
        None,
        None,
    )


@pytest.mark.scenario("B22")
def test_b22_tester_solo_la_demanda_local_baja_no_descarta():
    """RN-017: la demanda local baja cierra solo la venta local; con Amazon disponible (ranking
    8,500 de B2) no hay `SIN CANAL DISPONIBLE` ni `MARGEN NEGATIVO` (Amazon $17.31 > 0)."""
    registro = motor.evaluar(_contexto_taladro(ranking=8500, demanda_baja=True))
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.margen_ajustado == D("17.31")
    assert Motivo.SIN_CANAL_DISPONIBLE not in registro.motivos
    assert Motivo.MARGEN_NEGATIVO not in registro.motivos
    # Amazon disponible sin nivel (20.3% < 25%) → SIN_NIVEL (§3.2.4 punto 4).
    assert registro.resultado is Resultado.SIN_NIVEL


@pytest.mark.scenario("B22")
def test_b22_tester_un_canal_por_revisar_evita_sin_canal_disponible():
    """§3.2.3: `SIN CANAL DISPONIBLE` exige los dos canales cerrados ("ninguno disponible ni
    por revisar"). Amazon sin ranking queda por revisar (`DEMANDA DESCONOCIDA`): no aplica."""
    registro = motor.evaluar(_contexto_taladro(ranking=None, demanda_baja=True))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert CausaCanalPorRevisar.DEMANDA_DESCONOCIDA in amazon.causas_por_revisar
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    assert Motivo.SIN_CANAL_DISPONIBLE not in registro.motivos
    assert registro.resultado is not Resultado.DESCARTADA


@pytest.mark.scenario("B22")
def test_b22_tester_todos_los_motivos_se_guardan_con_uno_de_revision():
    """§3.2.4: todos los motivos se guardan. B22 con el historial de B29 (producto nuevo, sin
    precio habitual): `SIN CANAL DISPONIBLE` y `SIN HISTORIAL SUFICIENTE`, en el orden de
    §3.2.3; el de descarte manda. (`COINCIDENCIA NO CONFIRMADA` es de T19, B5.)"""
    registro = motor.evaluar(
        _contexto_taladro(historial=_historial_b29(), fichas=_fichas_b29(), demanda_baja=True)
    )
    assert registro.motivos == (Motivo.SIN_CANAL_DISPONIBLE, Motivo.SIN_HISTORIAL_SUFICIENTE)
    assert registro.motivo_principal is Motivo.SIN_CANAL_DISPONIBLE
    assert registro.resultado is Resultado.DESCARTADA


@pytest.mark.scenario("B22")
def test_b22_tester_mercado_ya_barato_va_antes_que_sin_canal_disponible():
    """§3.2.3: `MERCADO YA BARATO` va antes que `SIN CANAL DISPONIBLE`. B22 con oferta a $140
    contra el habitual $149: real 6.0% < 20%."""
    oferta = _oferta_b2("140.00")
    registro = motor.evaluar(_contexto_taladro(oferta=oferta, demanda_baja=True))
    assert _pct(registro.descuento_real) == "6.0"
    assert registro.motivos == (Motivo.MERCADO_YA_BARATO, Motivo.SIN_CANAL_DISPONIBLE)
    assert registro.motivo_principal is Motivo.MERCADO_YA_BARATO
    assert registro.resultado is Resultado.DESCARTADA


# =========================================================================================
# B23 — Margen negativo
# =========================================================================================


@pytest.mark.scenario("B23")
def test_b23_tester_margen_negativo_descartada():
    """REQ B23: B2 con ranking 200,000 y estimado local $95 → Amazon cerrado; local: pedido
    $95 → venta $85.50; neto 85.50 − 85.12 − 9.50 = −$9.12; castigo $0; ajustado −$9.12 →
    DESCARTADA, `MARGEN NEGATIVO`."""
    registro = motor.evaluar(_contexto_taladro(estimado="95"))

    _amazon_cerrado_por_ranking(registro)
    assert registro.costo_compra == D("85.12")
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("85.50")
    assert local.costo_venta == D("9.50")
    assert local.margen_neto == D("-9.12")
    assert local.castigo == D("0.00")
    assert local.margen_ajustado == D("-9.12")
    assert local.nivel is None

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MARGEN_NEGATIVO
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO,)
    assert (registro.canal_elegido, registro.nivel_aviso) == (None, None)


@pytest.mark.scenario("B23")
@pytest.mark.parametrize(
    ("estimado", "ajustado", "negativo"),
    [
        # 105.12 × 90% = 94.608 → $94.61; 94.61 − 85.12 − 9.50 = −$0.01 → negativo.
        ("105.12", "-0.01", True),
        # 105.13 × 90% = 94.617 → $94.62; ajustado $0.00 → no es negativo (< 0, §3.2.3).
        ("105.13", "0.00", False),
    ],
)
def test_b23_tester_limite_del_margen_negativo_a_centavos(estimado, ajustado, negativo):
    registro = motor.evaluar(_contexto_taladro(estimado=estimado))
    local = _canal(registro, Canal.LOCAL)
    assert local.castigo == D("0.00")  # venta < mínimo de 60 días $139
    assert local.margen_ajustado == D(ajustado)
    assert (Motivo.MARGEN_NEGATIVO in registro.motivos) is negativo
    if negativo:
        assert registro.resultado is Resultado.DESCARTADA
    else:
        # Local disponible, $0.00 < $10 → sin nivel; ningún motivo → SIN_NIVEL.
        assert (registro.resultado, registro.motivos) == (Resultado.SIN_NIVEL, ())


@pytest.mark.scenario("B23")
def test_b23_tester_un_canal_por_revisar_evita_margen_negativo():
    """§3.2.3 y S-30: `MARGEN NEGATIVO` exige que ningún canal esté por revisar. B23 con Amazon
    sin ranking (por revisar, `DEMANDA DESCONOCIDA`): el ajustado local negativo no descarta."""
    registro = motor.evaluar(_contexto_taladro(ranking=None, estimado="95"))
    assert _canal(registro, Canal.AMAZON).estado is EstadoCanal.POR_REVISAR
    local = _canal(registro, Canal.LOCAL)
    assert (local.estado, local.margen_ajustado) == (EstadoCanal.DISPONIBLE, D("-9.12"))
    assert Motivo.MARGEN_NEGATIVO not in registro.motivos
    assert registro.resultado is not Resultado.DESCARTADA


@pytest.mark.scenario("B23")
def test_b23_tester_margen_negativo_va_antes_que_solo_referencia():
    """§3.2.3: `MARGEN NEGATIVO` va antes que `SOLO REFERENCIA`. B23 con oferta a $116 contra
    $149: real 22.1% (20% a < 25%) y el ajustado local sigue negativo → DESCARTADA, con los
    dos motivos guardados."""
    registro = motor.evaluar(_contexto_taladro(oferta=_oferta_b2("116.00"), estimado="95"))
    assert _pct(registro.descuento_real) == "22.1"
    assert _canal(registro, Canal.LOCAL).margen_ajustado < 0
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO, Motivo.SOLO_REFERENCIA)
    assert registro.motivo_principal is Motivo.MARGEN_NEGATIVO
    assert registro.resultado is Resultado.DESCARTADA


@pytest.mark.scenario("B23")
def test_b23_tester_los_dos_disponibles_negativos_descartan():
    """§3.2.3: "ajustado < 0 en **todos** los canales disponibles". Con Amazon disponible
    (ranking 8,500) y botón de compra $60, mínimo de 60 días $60: Amazon y local negativos →
    `MARGEN NEGATIVO`."""
    fichas = [
        _ficha_taladro(_hace(horas=1), "60.00", rankMain=8500, sellersNew=9, boughtLastMonth=300)
    ]
    registro = motor.evaluar(_contexto_taladro(fichas=fichas, estimado="95"))
    amazon, local = _canal(registro, Canal.AMAZON), _canal(registro, Canal.LOCAL)
    assert amazon.estado is local.estado is EstadoCanal.DISPONIBLE
    assert amazon.margen_ajustado < 0 and local.margen_ajustado < 0
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO,)
    assert registro.resultado is Resultado.DESCARTADA


# =========================================================================================
# B29 — Sin historial y margen negativo
# =========================================================================================


def _historial_b29() -> list[ObservacionRegistrada]:
    """Producto nuevo: 3 observaciones en 2 días antes de hoy (la propia ayer y antier, la
    segunda cadena ayer) y la segunda cadena hoy a $152 (hace 6 h)."""
    return [
        _taladro(TIENDA_PRUEBA, PUB_PROPIA, _hace(dias=2), "149.00",
                 storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda"),
        _taladro(TIENDA_PRUEBA, PUB_PROPIA, _hace(dias=1), "149.00",
                 storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda"),
        _taladro(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(dias=1), "152.00"),
        _taladro(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(horas=6), "152.00"),
    ]  # fmt: skip


def _fichas_b29() -> list[ObservacionRegistrada]:
    """Amazon de B2 solo hoy (botón de compra $149, 9 vendedores, 300 comprados) con ranking
    200,000; sin fichas anteriores (sin mínimo de 60 días en días anteriores)."""
    return [
        _ficha_taladro(_hace(horas=1), "149.00", rankMain=200_000, sellersNew=9,
                       boughtLastMonth=300)
    ]  # fmt: skip


def _contexto_b29() -> ContextoEvaluacion:
    return _contexto_taladro(historial=_historial_b29(), fichas=_fichas_b29(), estimado="95")


@pytest.mark.scenario("B29")
def test_b29_tester_sin_historial_y_margen_negativo_descartada():
    registro = motor.evaluar(_contexto_b29())

    # Sin descuento real (SIN HISTORIAL SUFICIENTE); calidad Precio competitivo (79 ≤ 151.98).
    assert registro.referencias.precio_habitual is None
    assert registro.descuento_real is None
    assert registro.calidad_precio is CalidadPrecio.PRECIO_COMPETITIVO

    _amazon_cerrado_por_ranking(registro)

    # Local disponible: compra $85.12; venta $85.50; neto −$9.12; ajustado negativo
    # aunque no haya descuento real (EXT-004, DEC-198).
    assert registro.costo_compra == D("85.12")
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("85.50")
    assert local.margen_neto == D("-9.12")
    assert local.margen_ajustado is not None and local.margen_ajustado < 0
    # Sin unidades, días, rendimiento ni nivel_calculado.
    assert (local.unidades, local.dias_para_recuperar, local.rendimiento_mensual_pct) == (
        None,
        None,
        None,
    )
    assert (local.nivel, local.nivel_calculado) == (None, None)

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MARGEN_NEGATIVO
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO, Motivo.SIN_HISTORIAL_SUFICIENTE)


@pytest.mark.scenario("B29")
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEC-287 (mismo patrón que B3 y B15): B29 toma los datos de B2 (botón de compra $149 "
        "hoy) y pide 'sin mínimo de 60 días'; con la lectura vigente el mínimo es $149, el "
        "castigo local da $0 y el ajustado -$9.12. Pendiente de la versión nueva del REQ "
        "(issue #34, T18-2)."
    ),
)
def test_b29_tester_castigo_del_req_sin_minimo_de_60_dias():
    """REQ B29: sin mínimo → castigo 10% × 85.50 = $8.55 → ajustado −$17.67 (−20.8%)."""
    registro = motor.evaluar(_contexto_b29())
    local = _canal(registro, Canal.LOCAL)
    assert registro.referencias.minimo_60_dias_amazon is None
    assert local.castigo == D("8.55")
    assert local.margen_ajustado == D("-17.67")
    assert _pct(local.margen_ajustado_pct) == "-20.8"


@pytest.mark.scenario("B29")
def test_b29_tester_lectura_vigente_del_minimo_fija_t18_2():
    """Evidencia de T18-2 (#34): con la lectura vigente (el mínimo incluye el día evaluado,
    DEC-287) el mínimo de 60 días es el botón de compra de hoy, $149; 85.50 < 149 → castigo
    $0 y ajustado = neto −$9.12, no −$17.67. El resultado y los motivos no cambian."""
    registro = motor.evaluar(_contexto_b29())
    assert registro.referencias.minimo_60_dias_amazon == D("149.00")
    local = _canal(registro, Canal.LOCAL)
    assert (local.castigo, local.margen_ajustado) == (D("0.00"), D("-9.12"))


# =========================================================================================
# B3 — Lámpara → descartada
# =========================================================================================
_LAMPARA = {"title": "Lampara sintetica", "brand": "MarcaY", "model": "LY-30"}


def _lampara(comercio, publicacion, momento, precio, **campos):
    return _obs(
        comercio,
        publicacion,
        momento,
        precio,
        categoria="home_lighting",
        producto=_LAMPARA,
        **campos,
    )


def _contexto_b3() -> ContextoEvaluacion:
    """B3: tienda en línea, hogar e iluminación, 0.8 kg, código confirmado, $20.00 con tachado
    $200.00; precio típico de la tienda en 60 días $25 (6 observaciones propias en 6 días);
    precio habitual $22 (con 7 observaciones a $22 de la segunda cadena: mediana de 13 =
    $22); hoy solo Amazon $22 (botón de compra), ranking 420,000, 6 vendedores; sin estimado
    local ni comparables."""
    oferta = _lampara(
        TIENDA_PRUEBA, PUB_PROPIA, _hace(horas=1), "20.00",
        gtin=_GTIN, weightKg="0.8",
        price={"current": "20.00", "was": "200.00", "currency": "USD"},
    )  # fmt: skip
    propias = [
        _lampara(TIENDA_PRUEBA, PUB_PROPIA, _hace(dias=d), "25.00") for d in (3, 8, 15, 22, 30, 41)
    ]
    otra = [
        _lampara(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(dias=d), "22.00")
        for d in (2, 6, 11, 18, 26, 37, 50)
    ]
    fichas = [
        _lampara("amazon", PUB_AMAZON, _hace(horas=1), "1.00",
                 amazonListing={"buyBoxPrice": "22.00", "rankMain": 420_000, "sellersNew": 6})
    ]  # fmt: skip
    return _contexto(oferta, [*propias, *otra], fichas)


@pytest.mark.scenario("B3")
def test_b3_tester_lampara_descartada_mercado_ya_barato_y_margen_negativo():
    registro = motor.evaluar(_contexto_b3())

    # Anunciado 90.0%; PRECIO ANTES INFLADO (200 > 37.50); real 9.1% → MERCADO YA BARATO.
    assert _pct(registro.descuento_anunciado) == "90.0"
    assert Marca.PRECIO_ANTES_INFLADO.value in registro.marcas
    assert registro.referencias.precio_habitual == D("22")
    assert _pct(registro.descuento_real) == "9.1"
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE

    # Compra $21.55; neto Amazon (informativo) 3.30 + 8 + 1 → −$11.85; Amazon cerrado.
    assert registro.costo_compra == D("21.55")
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON in amazon.causas_cerrado
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON.value in amazon.marcas
    assert amazon.costo_venta == D("3.30") + D("8") + D("1")
    assert amazon.margen_neto == D("-11.85")
    assert (amazon.margen_ajustado, amazon.nivel, amazon.nivel_calculado) == (None, None, None)

    # Local disponible, sin techo (SIN COMPARABLES LOCALES): 22 × 85% × 90% = $16.83; neto
    # −$14.22; ajustado calculado aunque no haya descuento real (EXT-004) y negativo.
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas
    assert local.precio_venta == D("16.83")
    assert local.margen_neto == D("-14.22")
    assert local.margen_ajustado is not None and local.margen_ajustado < 0
    assert (local.unidades, local.dias_para_recuperar, local.rendimiento_mensual_pct) == (
        None,
        None,
        None,
    )
    assert (local.nivel, local.nivel_calculado) == (None, None)

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MERCADO_YA_BARATO
    assert registro.motivos == (Motivo.MERCADO_YA_BARATO, Motivo.MARGEN_NEGATIVO)


@pytest.mark.scenario("B3")
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEC-287: el 'Dado' de B3 (hoy solo Amazon $22 y sin mínimo de 60 días) se corrige en "
        "una versión nueva del REQ; con la lectura vigente el mínimo es $22 y el castigo local "
        "da $0 (ajustado -$14.22)."
    ),
)
def test_b3_tester_castigo_del_req_sin_minimo_de_60_dias():
    """REQ B3: castigo 10% × 16.83 = $1.68 → ajustado −$15.90."""
    local = _canal(motor.evaluar(_contexto_b3()), Canal.LOCAL)
    assert local.castigo == D("1.68")
    assert local.margen_ajustado == D("-15.90")


@pytest.mark.scenario("B3")
def test_b3_tester_lectura_vigente_del_minimo():
    """Con la lectura vigente (DEC-287) el mínimo es el botón de compra de hoy, $22; 16.83 <
    22 → castigo $0 y ajustado = neto −$14.22. Sigue negativo: resultado y motivos iguales."""
    registro = motor.evaluar(_contexto_b3())
    assert registro.referencias.minimo_60_dias_amazon == D("22.00")
    local = _canal(registro, Canal.LOCAL)
    assert (local.castigo, local.margen_ajustado) == (D("0.00"), D("-14.22"))


# =========================================================================================
# DEC-285 — Un canal con 0 unidades no cuenta como canal con nivel
# =========================================================================================
_SIERRA = {"title": "Sierra sintetica", "brand": "MarcaZ", "model": "SZ-7"}


def _sierra(comercio, publicacion, momento, precio, **campos):
    return _obs(
        comercio, publicacion, momento, precio, categoria="tools", producto=_SIERRA, **campos
    )


def _oferta_b1(modo: str, cantidad: int) -> ObservacionRegistrada:
    """B1: liquidación, herramientas, 4 kg, $29.00 con tachado $129.00, hace 2 h; ``modo`` de
    compra y ``cantidad`` disponible."""
    campos = {
        "gtin": _GTIN,
        "weightKg": "4",
        "price": {"current": "29.00", "was": "129.00", "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": cantidad},
        "isClearance": True,
        "purchaseMode": modo,
        "taxLocation": "tienda_prueba",
    }
    if modo in ("tienda", "recoleccion"):
        campos["storeCode"] = SUCURSAL_PRUEBA
    return _sierra(TIENDA_PRUEBA, PUB_PROPIA, _hace(horas=2), "29.00", **campos)


def _contexto_b1(oferta) -> ContextoEvaluacion:
    """B1: Amazon $119 hoy y 6 días anteriores (habitual $119 con 7 observaciones), mínimo de
    60 días $109 (hace 40 días), ranking 6,000 hoy y hace 30 días, 5 vendedores, 200
    comprados; la segunda cadena $124 hoy (hace 8 h) y hace 59 días."""
    fichas = [
        _sierra("amazon", PUB_AMAZON, _hace(horas=1), "1.00",
                amazonListing={"buyBoxPrice": "119.00", "rankMain": 6000, "sellersNew": 5,
                               "boughtLastMonth": 200}),
        *[
            _sierra("amazon", PUB_AMAZON, _hace(dias=d), "1.00",
                    amazonListing={"buyBoxPrice": "119.00", "rankMain": 6000, "sellersNew": 5})
            for d in range(1, 7)
        ],
        _sierra("amazon", PUB_AMAZON, _hace(dias=30), "1.00",
                amazonListing={"buyBoxPrice": None, "rankMain": 6000, "sellersNew": 5}),
        _sierra("amazon", PUB_AMAZON, _hace(dias=40), "1.00",
                amazonListing={"buyBoxPrice": "109.00", "sellersNew": 5}),
    ]  # fmt: skip
    historial = [
        _sierra(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(dias=59), "124.00"),
        _sierra(TIENDA_PRUEBA_2, PUB_CADENA2, _hace(horas=8), "124.00"),
    ]
    return _contexto(oferta, historial, fichas)


@pytest.mark.scenario("B1")
def test_dec_285_control_b1_con_3_disponibles_tiene_nivel():
    """Control del fixture: B1 con "3 disponibles" → Muy recomendable, Amazon ($134.19)."""
    registro = motor.evaluar(_contexto_b1(_oferta_b1("tienda", 3)))
    amazon = _canal(registro, Canal.AMAZON)
    assert (amazon.margen_ajustado, amazon.ganancia_total) == (D("44.73"), D("134.19"))
    assert _canal(registro, Canal.LOCAL).ganancia_total == D("100.58")
    assert (registro.resultado, registro.canal_elegido, registro.nivel_aviso) == (
        Resultado.NIVEL_ASIGNADO,
        Canal.AMAZON,
        Nivel.MUY_RECOMENDABLE,
    )


@pytest.mark.parametrize("modo", ["tienda", "envio", "recoleccion"])
def test_dec_285_los_dos_canales_en_0_unidades(modo):
    """DEC-285: con 0 unidades en los dos canales, `nivel` en None, `nivel_calculado`
    conservado (informativo), los dos siguen disponibles, sin días ni rendimiento (DEC-259);
    ningún canal con nivel → el resultado de siempre sin canales con nivel: `SIN_NIVEL` (B1 no
    tiene motivos), sin canal elegido ni aviso, y sin error. Todos los modos de compra."""
    registro = motor.evaluar(_contexto_b1(_oferta_b1(modo, 0)))
    for canal in registro.canales:
        assert canal.estado is EstadoCanal.DISPONIBLE, canal.canal
        assert canal.unidades == 0
        assert canal.nivel is None
        assert canal.nivel_calculado is not None
        assert (canal.dias_para_recuperar, canal.rendimiento_mensual_pct) == (None, None)
        assert canal.margen_ajustado > 0  # sigue sin MARGEN NEGATIVO
    assert registro.resultado is Resultado.SIN_NIVEL
    assert registro.motivos == ()
    assert (registro.canal_elegido, registro.nivel_aviso, registro.canal_aviso) == (
        None,
        None,
        None,
    )


def test_dec_285_en_tienda_el_nivel_calculado_es_el_de_b1():
    """En tienda física (confianza Alta, como B1) el `nivel_calculado` conservado es el nivel
    que B1 tendría: Muy recomendable en los dos canales."""
    registro = motor.evaluar(_contexto_b1(_oferta_b1("tienda", 0)))
    assert [c.nivel_calculado for c in registro.canales] == [Nivel.MUY_RECOMENDABLE] * 2


# =========================================================================================
# Invariantes del registro por estado del canal (decisión 14 del #34)
# =========================================================================================


@pytest.mark.parametrize(
    "campos",
    [
        {"nivel": Nivel.COMPRAR_YA},
        {"nivel_calculado": Nivel.VIGILAR},
        {"nivel": Nivel.VIGILAR, "nivel_calculado": Nivel.VIGILAR},
    ],
)
@pytest.mark.parametrize("canal", list(Canal))
def test_invariante_un_canal_cerrado_no_tiene_nivel_ni_nivel_calculado(canal, campos):
    with pytest.raises(ValueError):
        EvaluacionCanal(canal, EstadoCanal.CERRADO, **campos)


def test_invariante_un_canal_cerrado_sin_nivel_es_valido():
    canal = EvaluacionCanal(Canal.AMAZON, EstadoCanal.CERRADO, margen_neto=D("27.53"))
    assert (canal.nivel, canal.nivel_calculado) == (None, None)


def _registro_nivel_asignado():
    registro = motor.evaluar(_contexto_taladro(ranking=8500))
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    return registro


def test_invariante_nivel_asignado_sin_canal_disponible_con_nivel_falla():
    registro = _registro_nivel_asignado()
    # Ningún canal con nivel.
    sin_nivel = tuple(dataclasses.replace(c, nivel=None) for c in registro.canales)
    with pytest.raises(ValueError):
        dataclasses.replace(registro, canales=sin_nivel)
    # El nivel solo en un canal por revisar no cuenta (§3.2.1, S-30).
    por_revisar = tuple(
        dataclasses.replace(c, estado=EstadoCanal.POR_REVISAR) for c in registro.canales
    )
    with pytest.raises(ValueError):
        dataclasses.replace(registro, canales=por_revisar)
    # Sin canales registrados.
    with pytest.raises(ValueError):
        dataclasses.replace(registro, canales=())


def test_invariante_nivel_asignado_con_un_canal_disponible_con_nivel_es_valido():
    registro = _registro_nivel_asignado()
    # Amazon pasa a cerrado (sin nivel); el local disponible con Vigilar sostiene el registro.
    amazon = EvaluacionCanal(Canal.AMAZON, EstadoCanal.CERRADO)
    otro = dataclasses.replace(registro, canales=(amazon, _canal(registro, Canal.LOCAL)))
    assert otro.resultado is Resultado.NIVEL_ASIGNADO


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Invariante SIN_NIVEL con al menos un canal disponible (REQ §3.2.2; tasks.md T18) no "
        "activada: hasta DEMANDA DESCONOCIDA de T19 (DEC-294) el motor da SIN_NIVEL con Amazon "
        "por revisar y la venta local cerrada (issue #34, T18-1)."
    ),
)
def test_invariante_sin_nivel_sin_canal_disponible_falla():
    registro = motor.evaluar(_contexto_taladro(ranking=8500, demanda_baja=True))
    assert registro.resultado is Resultado.SIN_NIVEL
    cerrados = tuple(EvaluacionCanal(c.canal, EstadoCanal.CERRADO) for c in registro.canales)
    with pytest.raises(ValueError):
        dataclasses.replace(registro, canales=cerrados)


def test_t18_1_hoy_el_motor_da_sin_nivel_sin_canal_disponible():
    """Evidencia de T18-1 (#34): con Amazon por revisar (sin ranking) y la venta local cerrada
    (demanda baja), el motor da hoy `SIN_NIVEL` sin canal disponible.
    Es el caso de DEC-294 (T19: `REVISION_MANUAL`, `DEMANDA DESCONOCIDA`); activar ya la
    invariante haría fallar al motor con esta entrada válida."""
    registro = motor.evaluar(_contexto_taladro(ranking=None, demanda_baja=True))
    estados = {c.canal: c.estado for c in registro.canales}
    assert estados == {Canal.AMAZON: EstadoCanal.POR_REVISAR, Canal.LOCAL: EstadoCanal.CERRADO}
    assert registro.resultado is Resultado.SIN_NIVEL


@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEC-294 (T19): Amazon por revisar y ningún otro canal con nivel → REVISION_MANUAL, "
        "DEMANDA DESCONOCIDA. Fuera del alcance de T18."
    ),
)
def test_dec_294_amazon_por_revisar_y_local_cerrado_va_a_revision():
    registro = motor.evaluar(_contexto_taladro(ranking=None, demanda_baja=True))
    assert registro.resultado is Resultado.REVISION_MANUAL
    assert registro.motivo_principal is Motivo.DEMANDA_DESCONOCIDA


@pytest.mark.parametrize(
    "contexto",
    [
        pytest.param(lambda: _contexto_taladro(demanda_baja=True), id="B22"),
        pytest.param(lambda: _contexto_taladro(estimado="95"), id="B23"),
        pytest.param(_contexto_b29, id="B29"),
        pytest.param(_contexto_b3, id="B3"),
        pytest.param(lambda: _contexto_taladro(ranking=8500), id="B2"),
    ],
)
def test_los_registros_del_motor_cumplen_las_invariantes_por_estado(contexto):
    """Todo registro que da el motor cumple las invariantes activas: un canal cerrado sin
    nivel ni nivel_calculado y `NIVEL_ASIGNADO` con un canal disponible con nivel."""
    registro = motor.evaluar(contexto())
    for canal in registro.canales:
        if canal.estado is EstadoCanal.CERRADO:
            assert (canal.nivel, canal.nivel_calculado) == (None, None)
    if registro.resultado is Resultado.NIVEL_ASIGNADO:
        assert any(
            c.estado is EstadoCanal.DISPONIBLE and c.nivel is not None for c in registro.canales
        )
    if registro.resultado is Resultado.DESCARTADA:
        assert registro.canal_elegido is None and registro.nivel_aviso is None
