"""Pruebas de T18: caminos a ``DESCARTADA`` por ``MERCADO YA BARATO``, ``SIN CANAL
DISPONIBLE`` y ``MARGEN NEGATIVO`` (REQ §3.2.3, §3.2.4; DEC-198), con la demanda local baja
que cierra la venta local (RN-017), las invariantes del registro por estado del canal
(decisión 14 del #34; REQ §3.2.1, §3.2.2; DEC-224 a) y el canal con 0 unidades sin nivel
(DEC-285). Escenarios B3, B22, B23 y B29.

B3 de punta a punta: su "Dado" ("hoy solo Amazon $22" y "sin mínimo de 60 días") no se puede
armar con la lectura vigente del mínimo, que incluye el día evaluado (DEC-287). Se prueba todo
lo que no depende del mínimo; el castigo local de $1.68 y el ajustado de −$15.90 quedan en
``xfail(strict=True)``. Con el mínimo de $22 el castigo da $0 y el ajustado −$14.22, que sigue
siendo negativo, así que el resultado y los motivos de B3 no cambian.

Fixtures sintéticos: comercios ficticios con dominios de example.com y las sucursales de
``config_tienda_prueba``; ninguna prueba abre una URL. Instante explícito, sin reloj.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

import test_t14_canales as t14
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
    RegistroEvaluacion,
)
from oip.evaluacion.resultado import motivos_de_canales

D = Decimal

CONFIG = configuracion_con_sucursales_prueba()
ZONA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 14, 13, 0, tzinfo=ZONA)
PRODUCTO = UUID(int=1800)
PUB_OFERTA = UUID(int=1801)
PUB_AMAZON = UUID(int=1802)
PUB_OTRA = UUID(int=1803)

_contador = iter(range(180_000, 180_000_000))
_URL = {
    TIENDA_PRUEBA: "https://tienda.example.com/p/18",
    TIENDA_PRUEBA_2: "https://otra.example.com/p/18",
    "amazon": "https://amazon.example.com/dp/T18",
}

_DEC_287 = (
    "DEC-287: el 'Dado' de B3 (hoy solo Amazon $22 y sin mínimo de 60 días) se corrige en una "
    "versión nueva del REQ; con la lectura vigente el mínimo es $22 y el castigo local da $0 "
    "(ajustado -14.22). "
    "https://github.com/jjrm2004mx/Offer-Intelligence-Platform-OIP/issues/34"
    "#issuecomment-7177510987"
)
_DEC_287_B29 = (
    "Mismo patrón que B3 y B15 (DEC-287): B29 toma los datos de B2 (botón de compra $149 hoy) "
    "y pide 'sin mínimo de 60 días'; con la lectura vigente el mínimo es $149 y el castigo "
    "local da $0 (ajustado -9.12). Reportado en el issue #34 para Jesús."
)


def _momento(dias: int = 0, horas_antes: int = 0) -> dt.datetime:
    return INSTANTE + dt.timedelta(days=dias) - dt.timedelta(hours=horas_antes)


def _obs(
    precio: str,
    *,
    comercio: str,
    publicacion: UUID,
    momento: dt.datetime,
    categoria: str,
    producto: dict,
    **cambios,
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
    }
    datos.update(cambios)
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_contador)), publicacion, PRODUCTO
    )


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


def _pct(valor: Decimal) -> str:
    return formatear_porcentaje(valor).removesuffix(" %")


# =========================================================================================
# Datos de B2 (taladro) para B22, B23 y B29
# =========================================================================================

_TALADRO = {"title": "Taladro de prueba", "brand": "MarcaT", "model": "TD-18"}


def _b2(precio: str, **kw) -> ObservacionRegistrada:
    return _obs(precio, categoria="tools", producto=_TALADRO, **kw)


def _oferta_b2() -> ObservacionRegistrada:
    """B2: tienda física, 2 kg, $79.00 con tachado $199.00, "4 disponibles" hace 2 h."""
    return _b2(
        "79.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        storeCode=SUCURSAL_PRUEBA,
        gtin="036000291469",
        weightKg="2",
        price={"current": "79.00", "was": "199.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 4},
        isClearance=False,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )


def _historial_b2():
    """Precio habitual $149 (8 observaciones propias en 6 días y una de hace 60 días); la
    segunda cadena a $152 hoy (hace 6 h)."""
    propia = [
        _b2("149.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_momento(-d),
            storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda")
        for d in (1, 2, 3, 4, 5, 6, 6, 60)
    ]  # fmt: skip
    otra = _b2("152.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
               momento=_momento(horas_antes=6))  # fmt: skip
    return [*propia, otra]


def _ficha_b2(buy_box: str | None, momento: dt.datetime, **listing) -> ObservacionRegistrada:
    return _b2(
        "999.00",
        comercio="amazon",
        publicacion=PUB_AMAZON,
        momento=momento,
        amazonListing={"buyBoxPrice": buy_box, **listing},
    )


def _fichas_b2(ranking: int = 200_000):
    """Como B2 (botón de compra $149 hoy y los 6 días anteriores, 9 vendedores, 300 comprados,
    mínimo de 60 días $139 hace 20 días), con ``ranking`` los 7 días que terminan hoy."""
    fichas = [
        _ficha_b2("149.00", _momento(horas_antes=2), rankMain=ranking, sellersNew=9,
                  boughtLastMonth=300)
    ]  # fmt: skip
    fichas += [
        _ficha_b2("149.00", _momento(-d), rankMain=ranking, sellersNew=9) for d in range(1, 7)
    ]
    fichas += [_ficha_b2(None, _momento(-d), rankMain=8000, sellersNew=9) for d in range(30, 37)]
    fichas.append(_ficha_b2("139.00", _momento(-20), sellersNew=9))
    return fichas


def _comparable(precio: str):
    datos = {
        "brand": _TALADRO["brand"],
        "model": _TALADRO["model"],
        "condition": "new",
        "askingPrice": precio,
        "currency": "USD",
        "city": "san_diego",
        "date": "2026-10-10",
        "sold": False,
    }
    return leer_captura("local_comparable", datos, zona=ZONA)


def _estimado(precio: str):
    datos = {
        "brand": _TALADRO["brand"],
        "model": _TALADRO["model"],
        "price": precio,
        "date": "2026-10-10",
    }
    return leer_captura("local_estimate", datos, zona=ZONA)


def _demanda_baja():
    datos = {"category": "tools", "level": "low", "date": "2026-10-10"}
    return leer_captura("local_demand", datos, zona=ZONA)


_COMPARABLES_B2 = ("135", "139", "150")


def _contexto_b2(
    *, historial=None, fichas=None, estimado: str = "129", demanda_local=()
) -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=18),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=_oferta_b2(),
        historial=tuple(_historial_b2() if historial is None else historial),
        fichas_amazon=tuple(_fichas_b2() if fichas is None else fichas),
        comparables=tuple(_comparable(p) for p in _COMPARABLES_B2),
        estimados=(_estimado(estimado),),
        demanda_local=tuple(demanda_local),
    )


def _amazon_cerrado_por_demanda(registro) -> None:
    """200,000 > 168,440 → ``DEMANDA INSUFICIENTE EN AMAZON``; sin nivel ni nivel_calculado."""
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON in amazon.causas_cerrado
    assert amazon.nivel is None and amazon.nivel_calculado is None
    assert amazon.margen_ajustado is None  # cerrado: solo el margen neto (§3.2.1)


# =========================================================================================
# B22 — Sin canal disponible
# =========================================================================================


@pytest.mark.scenario("B22")
def test_b22_sin_canal_disponible():
    registro = motor.evaluar(_contexto_b2(demanda_local=(_demanda_baja(),)))

    _amazon_cerrado_por_demanda(registro)
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.CERRADO
    assert local.causas_cerrado == (CausaCanalCerrado.DEMANDA_LOCAL_BAJA,)
    assert CausaCanalCerrado.DEMANDA_LOCAL_BAJA.value in local.marcas
    # Invariante: un canal cerrado no tiene nivel ni nivel_calculado (DEC-224 a).
    assert local.nivel is None and local.nivel_calculado is None
    # Real 47.0% (sigue): no hay MERCADO YA BARATO ni SOLO REFERENCIA.
    assert _pct(registro.descuento_real) == "47.0"

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.SIN_CANAL_DISPONIBLE
    assert registro.motivos == (Motivo.SIN_CANAL_DISPONIBLE,)
    assert registro.canal_elegido is None
    assert registro.nivel_aviso is None and registro.canal_aviso is None


@pytest.mark.scenario("B22")
def test_b22_la_demanda_local_baja_cierra_la_venta_local_con_amazon_abierto():
    """RN-017: la demanda local baja cierra la venta local; con Amazon disponible (ranking de
    B2) no hay SIN CANAL DISPONIBLE."""
    registro = motor.evaluar(
        _contexto_b2(fichas=_fichas_b2(ranking=8500), demanda_local=(_demanda_baja(),))
    )
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    assert _canal(registro, Canal.AMAZON).estado is EstadoCanal.DISPONIBLE
    assert Motivo.SIN_CANAL_DISPONIBLE not in registro.motivos
    assert registro.resultado is not Resultado.DESCARTADA


# =========================================================================================
# B23 — Margen negativo
# =========================================================================================


@pytest.mark.scenario("B23")
def test_b23_margen_negativo():
    registro = motor.evaluar(_contexto_b2(estimado="95"))

    _amazon_cerrado_por_demanda(registro)
    assert registro.costo_compra == D("85.12")
    # Local: pedido $95 → venta $85.50; neto 85.50 − 85.12 − 9.50 = −$9.12; castigo $0;
    # ajustado −$9.12.
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("85.50")
    assert local.costo_venta == D("9.50")
    assert local.margen_neto == D("-9.12")
    assert local.castigo == D("0.00")
    assert local.margen_ajustado == D("-9.12")
    assert local.nivel is None and local.nivel_calculado is None

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MARGEN_NEGATIVO
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO,)
    assert registro.canal_elegido is None


# =========================================================================================
# B29 — Sin historial y margen negativo
# =========================================================================================


def _historial_b29():
    """Producto nuevo en el sistema: antes de hoy solo 2 observaciones propias de ayer (sin
    precio habitual) y la segunda cadena a $152 hoy (hace 6 h)."""
    return [
        _b2("149.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_momento(-1),
            storeCode=SUCURSAL_PRUEBA, purchaseMode="tienda"),
        _b2("149.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA,
            momento=_momento(-1, horas_antes=3), storeCode=SUCURSAL_PRUEBA,
            purchaseMode="tienda"),
        _b2("152.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
            momento=_momento(horas_antes=6)),
    ]  # fmt: skip


def _fichas_b29():
    """Como B2 hoy (botón de compra $149, 9 vendedores, 300 comprados), con ranking 200,000 los
    7 días que terminan hoy; los días anteriores, sin botón de compra. Con la lectura vigente
    el mínimo de 60 días es el $149 de hoy (DEC-287)."""
    fichas = [
        _ficha_b2("149.00", _momento(horas_antes=2), rankMain=200_000, sellersNew=9,
                  boughtLastMonth=300)
    ]  # fmt: skip
    fichas += [_ficha_b2(None, _momento(-d), rankMain=200_000, sellersNew=9) for d in range(1, 7)]
    return fichas


def _contexto_b29() -> ContextoEvaluacion:
    return _contexto_b2(historial=_historial_b29(), fichas=_fichas_b29(), estimado="95")


@pytest.mark.scenario("B29")
def test_b29_sin_historial_y_margen_negativo_descartada():
    registro = motor.evaluar(_contexto_b29())

    # Sin descuento real (SIN HISTORIAL SUFICIENTE); calidad Precio competitivo
    # (79 ≤ 149 × 1.02 = 151.98).
    assert registro.referencias.precio_habitual is None
    assert registro.descuento_real is None
    assert registro.referencias.precio_mercado_hoy == D("149.00")
    assert registro.calidad_precio is CalidadPrecio.PRECIO_COMPETITIVO

    _amazon_cerrado_por_demanda(registro)

    # Local (disponible): compra $85.12; pedido $95 → venta $85.50; neto −$9.12; ajustado
    # negativo, calculado aunque no haya descuento real (EXT-004).
    assert registro.costo_compra == D("85.12")
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("85.50")
    assert local.margen_neto == D("-9.12")
    assert local.margen_ajustado is not None and local.margen_ajustado < 0
    # Sin unidades, días, rendimiento ni nivel_calculado.
    assert local.unidades is None and local.dias_para_recuperar is None
    assert local.rendimiento_mensual_pct is None
    assert local.nivel is None and local.nivel_calculado is None

    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MARGEN_NEGATIVO
    assert registro.motivos == (Motivo.MARGEN_NEGATIVO, Motivo.SIN_HISTORIAL_SUFICIENTE)


@pytest.mark.scenario("B29")
@pytest.mark.xfail(strict=True, reason=_DEC_287_B29)
def test_b29_castigo_local_sin_minimo_de_60_dias():
    """B29: "sin mínimo de 60 días" → castigo 10% × 85.50 = $8.55 → ajustado −$17.67
    (−20.8%)."""
    registro = motor.evaluar(_contexto_b29())
    assert registro.referencias.minimo_60_dias_amazon is None
    local = _canal(registro, Canal.LOCAL)
    assert local.castigo == D("8.55")
    assert local.margen_ajustado == D("-17.67")
    assert _pct(local.margen_ajustado_pct) == "-20.8"


# =========================================================================================
# B3 — Lámpara → descartada
# =========================================================================================

_LAMPARA = {"title": "Lámpara de prueba", "brand": "MarcaL", "model": "LM-3"}


def _b3(precio: str, **kw) -> ObservacionRegistrada:
    return _obs(precio, categoria="home_lighting", producto=_LAMPARA, **kw)


def _contexto_b3() -> ContextoEvaluacion:
    """B3: tienda en línea (``tienda-prueba`` hace de Walmart), hogar e iluminación, 0.8 kg,
    código confirmado, $20.00 con tachado $200.00; precio típico de la tienda $25 (7
    observaciones en 60 días); habitual $22 (mediana con el botón de compra de Amazon a $22 los
    10 días anteriores); hoy
    solo Amazon $22; ranking 420,000, 6 vendedores; sin estimado local ni comparables."""
    oferta = _b3(
        "20.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=1),
        gtin="036000291469",
        weightKg="0.8",
        price={"current": "20.00", "was": "200.00", "currency": "USD"},
    )
    propia = [
        _b3("25.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_momento(-d))
        for d in (1, 2, 3, 4, 5, 6, 60)
    ]
    fichas = [
        _b3("999.00", comercio="amazon", publicacion=PUB_AMAZON, momento=_momento(-d, 2),
            amazonListing={"buyBoxPrice": "22.00", "rankMain": 420_000, "sellersNew": 6})
        for d in range(11)
    ]  # fmt: skip
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=0x18_03),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=oferta,
        historial=tuple(propia),
        fichas_amazon=tuple(fichas),
    )


@pytest.mark.scenario("B3")
def test_b3_lampara_descartada_por_mercado_ya_barato_y_margen_negativo():
    registro = motor.evaluar(_contexto_b3())

    # Anunciado 90.0%; PRECIO ANTES INFLADO (200 > 37.50); real 9.1% → MERCADO YA BARATO.
    assert _pct(registro.descuento_anunciado) == "90.0"
    assert Marca.PRECIO_ANTES_INFLADO.value in registro.marcas
    assert registro.referencias.precio_habitual == D("22.00")
    assert _pct(registro.descuento_real) == "9.1"
    # Calidad Descuento cuestionable.
    assert registro.calidad_precio is CalidadPrecio.DESCUENTO_CUESTIONABLE

    # Compra $21.55. Neto Amazon (informativo) −$11.85; Amazon cerrado por demanda.
    assert registro.costo_compra == D("21.55")
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON in amazon.causas_cerrado
    assert CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON.value in amazon.marcas
    assert amazon.costo_venta == D("12.30")  # comisión 3.30 + envío 8 + empaque 1
    assert amazon.margen_neto == D("-11.85")
    assert amazon.nivel is None and amazon.nivel_calculado is None

    # Venta local disponible, sin techo: 22 × 85% = 18.70 → $16.83; neto −$14.22; ajustado
    # calculado aunque no haya descuento real (EXT-004) y negativo.
    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas
    assert local.precio_venta == D("16.83")
    assert local.margen_neto == D("-14.22")
    assert local.margen_ajustado is not None and local.margen_ajustado < 0
    # No se calculan unidades, días, rendimiento ni nivel.
    assert local.unidades is None and local.dias_para_recuperar is None
    assert local.rendimiento_mensual_pct is None
    assert local.nivel is None and local.nivel_calculado is None

    # DESCARTADA, principal MERCADO YA BARATO; también se guarda MARGEN NEGATIVO.
    assert registro.resultado is Resultado.DESCARTADA
    assert registro.motivo_principal is Motivo.MERCADO_YA_BARATO
    assert registro.motivos == (Motivo.MERCADO_YA_BARATO, Motivo.MARGEN_NEGATIVO)


@pytest.mark.scenario("B3")
@pytest.mark.xfail(strict=True, reason=_DEC_287)
def test_b3_castigo_local_sin_minimo_de_60_dias():
    """B3: "sin mínimo de 60 días" → castigo 10% × 16.83 = $1.68 → ajustado −$15.90."""
    local = _canal(motor.evaluar(_contexto_b3()), Canal.LOCAL)
    assert local.castigo == D("1.68")
    assert local.margen_ajustado == D("-15.90")


# =========================================================================================
# Motivos de los canales (REQ §3.2.3; DEC-198; S-30, S-31)
# =========================================================================================


def _c(canal: Canal, estado: EstadoCanal, ajustado: str | None = None, **otros):
    return EvaluacionCanal(
        canal, estado, margen_ajustado=None if ajustado is None else D(ajustado), **otros
    )


A, L = Canal.AMAZON, Canal.LOCAL
CERRADO, POR_REVISAR = EstadoCanal.CERRADO, EstadoCanal.POR_REVISAR
DISPONIBLE = EstadoCanal.DISPONIBLE


@pytest.mark.parametrize(
    ("canales", "esperado"),
    [
        # Los dos cerrados → SIN CANAL DISPONIBLE (aunque haya margen neto informativo).
        ((_c(A, CERRADO), _c(L, CERRADO)), (Motivo.SIN_CANAL_DISPONIBLE,)),
        # Un canal por revisar evita SIN CANAL DISPONIBLE y MARGEN NEGATIVO (S-30, S-31).
        ((_c(A, CERRADO), _c(L, POR_REVISAR, "-5.00")), ()),
        # T19 (DEC-294; REQ §3.2.3): Amazon por revisar sin otro canal con nivel (el local
        # disponible no tiene nivel) agrega DEMANDA DESCONOCIDA; sigue sin MARGEN NEGATIVO.
        (
            (_c(A, POR_REVISAR, "20.00"), _c(L, DISPONIBLE, "-5.00")),
            (Motivo.DEMANDA_DESCONOCIDA,),
        ),
        (
            (_c(A, POR_REVISAR, "-20.00"), _c(L, DISPONIBLE, "-5.00")),
            (Motivo.DEMANDA_DESCONOCIDA,),
        ),
        # Todos los disponibles con ajustado < 0 → MARGEN NEGATIVO.
        ((_c(A, CERRADO), _c(L, DISPONIBLE, "-0.01")), (Motivo.MARGEN_NEGATIVO,)),
        ((_c(A, DISPONIBLE, "-1.00"), _c(L, DISPONIBLE, "-9.12")), (Motivo.MARGEN_NEGATIVO,)),
        # Uno con ajustado ≥ 0 basta para que no aplique; 0 no es negativo.
        ((_c(A, DISPONIBLE, "-1.00"), _c(L, DISPONIBLE, "0.00")), ()),
        ((_c(A, DISPONIBLE, "5.00"), _c(L, CERRADO)), ()),
        # Un disponible sin margen ajustado no se da por negativo.
        ((_c(A, CERRADO), _c(L, DISPONIBLE)), ()),
        # Sin canales (no se evaluaron), ninguno.
        ((), ()),
    ],
)
def test_motivos_de_canales(canales, esperado):
    assert motivos_de_canales(canales) == esperado


def test_motivos_de_canales_es_estricto():
    with pytest.raises(TypeError):
        motivos_de_canales("amazon")
    with pytest.raises(TypeError):
        motivos_de_canales([object()])


# =========================================================================================
# Invariantes del registro por estado del canal (decisión 14 del #34)
# =========================================================================================


@pytest.mark.parametrize("campo", ["nivel", "nivel_calculado"])
def test_un_canal_cerrado_no_tiene_nivel_ni_nivel_calculado(campo):
    with pytest.raises(ValueError, match="cerrado"):
        EvaluacionCanal(Canal.LOCAL, EstadoCanal.CERRADO, **{campo: Nivel.VIGILAR})


@pytest.mark.parametrize("estado", [EstadoCanal.DISPONIBLE, EstadoCanal.POR_REVISAR])
def test_un_canal_abierto_puede_tener_nivel_calculado(estado):
    canal = EvaluacionCanal(Canal.LOCAL, estado, nivel_calculado=Nivel.VIGILAR)
    assert canal.nivel_calculado is Nivel.VIGILAR


def _registro_b2():
    registro = motor.evaluar(_contexto_b2())
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    return registro


def test_nivel_asignado_exige_un_canal_disponible_con_nivel():
    registro = _registro_b2()
    sin_nivel = tuple(dataclasses.replace(c, nivel=None) for c in registro.canales)
    with pytest.raises(ValueError, match="NIVEL_ASIGNADO"):
        dataclasses.replace(registro, canales=sin_nivel)
    # Un canal por revisar no tiene nivel, solo nivel_calculado (DEC-309; S-30): no cuenta.
    por_revisar = tuple(
        dataclasses.replace(c, estado=EstadoCanal.POR_REVISAR, nivel=None) for c in registro.canales
    )
    with pytest.raises(ValueError, match="NIVEL_ASIGNADO"):
        dataclasses.replace(registro, canales=por_revisar)


def test_sin_nivel_exige_un_canal_disponible():
    registro = motor.evaluar(_contexto_b2(estimado="140", fichas=_fichas_b2(ranking=8500)))
    cerrados = tuple(
        EvaluacionCanal(c.canal, EstadoCanal.CERRADO, causas_cerrado=()) for c in registro.canales
    )
    base = dataclasses.replace(
        registro,
        resultado=Resultado.SIN_NIVEL,
        motivo_principal=None,
        motivos=(),
        canal_elegido=None,
        nivel_aviso=None,
        canal_aviso=None,
        canales=registro.canales,
    )
    with pytest.raises(ValueError, match="SIN_NIVEL"):
        dataclasses.replace(base, canales=cerrados)


def test_los_mensajes_de_las_invariantes_no_copian_datos():
    """Los mensajes nombran la regla, no el valor (alias del cliente fuera de errores)."""
    with pytest.raises(ValueError) as error:
        EvaluacionCanal(Canal.LOCAL, EstadoCanal.CERRADO, nivel=Nivel.VIGILAR)
    assert Nivel.VIGILAR.value not in str(error.value)
    assert isinstance(_registro_b2(), RegistroEvaluacion)


# =========================================================================================
# DEC-285: un canal con 0 unidades no cuenta como canal con nivel
# =========================================================================================


@pytest.mark.parametrize("modo", ["tienda", "envio"])
def test_dec_285_los_dos_canales_en_0_unidades_sin_error(modo):
    """B1 con "0 disponibles" (``quantity`` 0) en tienda física y en envío: los dos canales
    quedan disponibles con 0 unidades, sin días ni rendimiento, ganancia $0.00, sin nivel y
    con ``nivel_calculado`` informativo; no hay canal elegido ni aviso."""
    oferta = t14._oferta_b1(availability={"state": "in_stock", "quantity": 0}, purchaseMode=modo)
    registro = motor.evaluar(t14._contexto(oferta=oferta))
    for canal in registro.canales:
        assert canal.estado is EstadoCanal.DISPONIBLE
        assert canal.unidades == 0
        assert canal.dias_para_recuperar is None and canal.rendimiento_mensual_pct is None
        assert canal.ganancia_total == D("0.00")
        assert canal.nivel is None
        assert canal.nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert registro.canal_elegido is None
    assert registro.nivel_aviso is None and registro.canal_aviso is None
    assert registro.resultado is Resultado.SIN_NIVEL
    assert registro.motivos == ()


def test_dec_285_con_unidades_el_nivel_se_conserva():
    """Control: B1 con "3 disponibles" sigue con nivel en los dos canales."""
    registro = motor.evaluar(t14._contexto())
    assert all(c.nivel is not None for c in registro.canales)
    assert registro.resultado is Resultado.NIVEL_ASIGNADO


def test_dec_285_un_canal_por_revisar_no_cambia():
    """La causa por revisar y el nivel_calculado siguen como antes (S-30)."""
    canal = EvaluacionCanal(
        Canal.AMAZON,
        EstadoCanal.POR_REVISAR,
        causas_por_revisar=(CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,),
        nivel_calculado=Nivel.VIGILAR,
    )
    # T19 (DEC-294): con la venta local cerrada, Amazon por revisar da DEMANDA DESCONOCIDA.
    assert motivos_de_canales((canal, _c(L, CERRADO))) == (Motivo.DEMANDA_DESCONOCIDA,)
