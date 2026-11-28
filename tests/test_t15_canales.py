"""Pruebas de T15: Amazon sin precio de venta (``SIN PRECIO DE VENTA EN AMAZON``, DEC-197) y
redondeo una sola vez por fórmula en la venta local (DEC-207, DEC-222), con los escenarios
B28 (a), B28 (b) y B33.

- Sin precio de venta en Amazon el canal queda **cerrado** y no se calcula **ningún** margen
  de Amazon, ni el neto informativo (REQ §3.2.1); la causa de cerrado prevalece sobre
  ``DEMANDA DESCONOCIDA`` (S-31), así que no hay revisión manual; se evalúa solo la venta
  local (RN-002 §11).
- La venta local = mercado hoy × ``market_today_pct`` × (1 − ``negotiation_pct``), con la
  fórmula completa y **un** ``redondear`` al final (B33: 76.614750 → $76.61, no $76.62).

Fuera de alcance: Amazon sin oferta hoy con precio habitual en Amazon (T16).

Fixtures sintéticos: comercios ficticios con dominios de example.com y las sucursales de
``config_tienda_prueba``; ninguna prueba abre una URL. "Amazon" es el código de la ficha de
Amazon de la configuración base, con una URL de example.com que solo se lee como texto.
Instante explícito, sin reloj ni zona de la máquina.
"""

from __future__ import annotations

import datetime as dt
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
    Canal,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    DemandaAmazon,
    EstadoCanal,
    Marca,
    Motivo,
    Nivel,
    Resultado,
)
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import TipoMonto, formatear_porcentaje, redondear
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import canales, motor, referencias
from oip.evaluacion.canales import _local
from oip.evaluacion.contexto import ContextoEvaluacion, EvaluacionCanal, ObservacionRegistrada

D = Decimal

# --- Configuración y fixtures -------------------------------------------------------------

CONFIG = cargar_configuracion_texto(
    con_sucursales_prueba(BASE.read_text(encoding="utf-8")), origen="t15"
)
C = CONFIG.contenido
ZONA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 14, 13, 0, tzinfo=ZONA)  # fuera de la temporada de juguetes
PRODUCTO = UUID(int=1500)
PUB_OFERTA = UUID(int=1501)
PUB_AMAZON = UUID(int=1502)
PUB_OTRA = UUID(int=1503)

_contador = iter(range(150_000, 150_000_000))
_URL = {
    TIENDA_PRUEBA: "https://tienda.example.com/p/15",
    TIENDA_PRUEBA_2: "https://otra.example.com/p/15",
    "amazon": "https://amazon.example.com/dp/T15",
}
_SIERRA = {"title": "Sierra circular de prueba", "brand": "MarcaP", "model": "SC-1"}


def _momento(dias: int = 0, horas_antes: int = 0) -> dt.datetime:
    return INSTANTE + dt.timedelta(days=dias) - dt.timedelta(hours=horas_antes)


def _obs(
    precio: str, *, comercio: str, publicacion: UUID, momento: dt.datetime, **cambios
) -> ObservacionRegistrada:
    datos = {
        "retailerCode": comercio,
        "productUrl": _URL[comercio],
        "category": "tools",
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": momento.isoformat(),
        "blocked": False,
        **_SIERRA,
    }
    datos.update(cambios)
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_contador)), publicacion, PRODUCTO
    )


def _ficha(buy_box: str | None, momento: dt.datetime, **listing) -> ObservacionRegistrada:
    return _obs(
        "999.00",
        comercio="amazon",
        publicacion=PUB_AMAZON,
        momento=momento,
        amazonListing={"buyBoxPrice": buy_box, **listing},
    )


def _oferta_b1() -> ObservacionRegistrada:
    """B1: tienda física en liquidación, herramientas, 4 kg, $29.00 con tachado $129.00,
    "3 disponibles" hace 2 h, tienda a 7.75%."""
    return _obs(
        "29.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        storeCode=SUCURSAL_PRUEBA,
        gtin="036000291452",
        weightKg="4",
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
        purchaseMode="tienda",
        taxLocation="tienda_prueba",
    )


def _historial_otra_cadena(hoy: str) -> list[ObservacionRegistrada]:
    """La segunda cadena ("Walmart" de B28): $119 los 10 días anteriores (precio habitual
    $119, con historial suficiente) y ``hoy`` hace 8 h (precio de mercado hoy)."""
    return [
        *(
            _obs("119.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(-d))
            for d in range(1, 11)
        ),
        _obs(hoy, comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(horas_antes=8)),
    ]


def _fichas_b28b(rank: int = 6000) -> list[ObservacionRegistrada]:
    """B28 (b): ficha en Amazon con ranking, 5 vendedores y 200 comprados el mes pasado, sin
    botón de compra hoy ni en los 60 días anteriores. La única oferta es de hace 75 días: queda
    fuera de la ventana del mínimo de 60 días y no es oferta nueva hoy."""
    fichas = [_ficha(None, _momento(horas_antes=2), rankMain=rank, sellersNew=5,
                     boughtLastMonth=200)]  # fmt: skip
    fichas += [_ficha(None, _momento(-d), rankMain=rank, sellersNew=5) for d in range(1, 7)]
    fichas.append(_ficha("119.00", _momento(-75), rankMain=rank, sellersNew=5))
    return fichas


def _contexto(fichas=(), mercado_hoy: str = "124.00") -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=15),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=1,
        oferta=_oferta_b1(),
        historial=tuple(_historial_otra_cadena(mercado_hoy)),
        fichas_amazon=tuple(fichas),
    )


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


def _amazon_sin_margen(amazon: EvaluacionCanal) -> None:
    """Amazon cerrado por ``SIN PRECIO DE VENTA EN AMAZON`` y sin ningún número de Amazon
    (REQ §3.2.1: "Sin precio de venta en Amazon no hay margen de Amazon"). Vacío = ausente."""
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.causas_cerrado[0] is CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON
    assert CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON.value in amazon.marcas
    for campo in (
        "precio_venta",
        "costo_venta",
        "margen_neto",
        "margen_neto_pct",
        "costo_devoluciones",
        "castigo",
        "margen_ajustado",
        "margen_ajustado_pct",
        "unidades",
        "dias_para_recuperar",
        "rendimiento_mensual_pct",
        "nivel",
        "nivel_calculado",
        "ganancia_total",
    ):
        assert getattr(amazon, campo) is None, campo
    # RNF-9: sin cálculo de Amazon no van sus marcas de estimado.
    assert Marca.MARGEN_ESTIMADO.value not in amazon.marcas
    assert Marca.EMPAQUE_POR_CONFIRMAR.value not in amazon.marcas


def _b28_comun(registro) -> None:
    """Lo que B28 (a) y B28 (b) comparten: solo venta local, Muy recomendable."""
    assert registro.referencias.precio_habitual == D("119.00")
    assert registro.referencias.precio_mercado_hoy == D("124.00")  # 1 comercio
    assert registro.referencias.precio_venta_amazon is None
    assert registro.referencias.minimo_60_dias_amazon is None
    assert formatear_porcentaje(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")

    _amazon_sin_margen(_canal(registro, Canal.AMAZON))

    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("94.86")  # 124 × 85% × 90% = 94.86
    assert local.costo_venta == D("9.50")
    assert local.margen_neto == D("54.11")
    assert formatear_porcentaje(local.margen_neto_pct) == "173.2 %"
    assert local.castigo == D("9.49")  # sin mínimo de 60 días: 10% × 94.86 = 9.486
    assert local.margen_ajustado == D("44.62")
    assert formatear_porcentaje(local.margen_ajustado_pct) == "142.8 %"
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "142.8 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("89.24")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas

    assert registro.canal_elegido is Canal.LOCAL
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert Motivo.DEMANDA_DESCONOCIDA not in registro.motivos
    assert registro.motivos == ()
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert registro.canal_aviso is Canal.LOCAL


# --- B28: sin precio de venta en Amazon → solo venta local ---------------------------------


@pytest.mark.scenario("B28 (a)")
def test_b28a_producto_que_no_esta_en_amazon_solo_venta_local():
    contexto = _contexto()
    registro = motor.evaluar(contexto)
    _b28_comun(registro)

    amazon = _canal(registro, Canal.AMAZON)
    # Sin ficha también falta el ranking: DEMANDA DESCONOCIDA queda registrada como causa de
    # por revisar, pero el canal queda cerrado (S-31) y no hay revisión manual.
    assert canales.ranking_amazon(contexto).promedio is None
    assert amazon.causas_cerrado == (CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON,)
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert registro.resultado is not Resultado.REVISION_MANUAL


@pytest.mark.scenario("B28 (b)")
def test_b28b_en_amazon_sin_oferta_hoy_ni_en_60_dias_solo_venta_local():
    contexto = _contexto(_fichas_b28b())
    registro = motor.evaluar(contexto)
    _b28_comun(registro)

    # La demanda de Amazon sí se conoce (ranking 6,000, 5 vendedores): la única causa es la
    # falta de precio de venta.
    ranking = canales.ranking_amazon(contexto)
    demanda = canales.demanda_en_amazon(
        contexto.oferta.observacion.category, ranking, canales.ficha_vigente(contexto), C
    )
    assert ranking.promedio == D(6000)
    assert demanda.demanda is DemandaAmazon.SUFICIENTE
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.causas_cerrado == (CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON,)
    assert amazon.causas_por_revisar == ()


def test_sin_precio_de_venta_no_hay_ni_neto_informativo_aunque_haya_otra_causa():
    """Un Amazon cerrado con precio tiene neto informativo (REQ §3.2.1); sin precio, no. Las
    causas van en el orden del catálogo: ``SIN PRECIO DE VENTA EN AMAZON`` primero (DEC-269)."""
    amazon = _canal(motor.evaluar(_contexto(_fichas_b28b(rank=420_000))), Canal.AMAZON)
    assert amazon.causas_cerrado == (
        CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON,
        CausaCanalCerrado.DEMANDA_INSUFICIENTE_EN_AMAZON,
    )
    _amazon_sin_margen(amazon)


def test_la_oferta_de_amazon_fuera_de_60_dias_no_da_precio_ni_minimo():
    """B28 (b): la oferta de hace 75 días no es oferta nueva hoy ni entra al mínimo de 60
    días (sin mínimo, castigo del 10% en la venta local)."""
    contexto = _contexto(_fichas_b28b())
    assert referencias.precio_venta_amazon(contexto) is None
    assert referencias.minimo_60_dias_amazon(contexto) is None


def test_evaluar_amazon_sin_precio_no_arma_costo_de_venta():
    """CMP-13: sin precio de venta el canal no lleva costo de venta (no hay margen que armar)
    y la competencia más barata no se evalúa (RN-002 §11)."""
    contexto = _contexto(_fichas_b28b())
    refs = referencias.calcular_referencias(contexto)
    costo = canales.costo_compra(contexto.oferta.observacion, C)
    amazon = canales.evaluar_amazon(contexto, refs, costo)
    assert amazon.precio_venta is None and amazon.costo_venta is None
    assert amazon.baja_por_competencia is False
    assert Marca.COMPETENCIA_MAS_BARATA.value not in amazon.marcas


# --- B33: redondeo una sola vez por fórmula ------------------------------------------------


@pytest.mark.scenario("B33")
def test_b33_venta_local_redondeada_una_sola_vez():
    registro = motor.evaluar(_contexto(mercado_hoy="100.15"))

    assert registro.referencias.precio_mercado_hoy == D("100.15")
    assert formatear_porcentaje(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")
    _amazon_sin_margen(_canal(registro, Canal.AMAZON))

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("76.61")  # 76.614750, no 76.62
    assert local.margen_neto == D("35.86")
    assert formatear_porcentaje(local.margen_neto_pct) == "114.8 %"
    assert local.castigo == D("7.66")  # 10% × 76.61 = 7.661
    assert local.margen_ajustado == D("28.20")
    assert formatear_porcentaje(local.margen_ajustado_pct) == "90.2 %"
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "90.2 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("56.40")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas

    assert registro.canal_elegido is Canal.LOCAL
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert registro.canal_aviso is Canal.LOCAL


@pytest.mark.scenario("B33")
def test_b33_la_formula_completa_pasa_una_vez_por_redondear(monkeypatch):
    """El precio local se calcula completo (100.15 × 85% × 90% = 76.614750) y llega a
    ``redondear`` una sola vez, sin redondeos intermedios (DEC-207, DEC-222)."""
    llamadas: list[tuple[TipoMonto, Decimal]] = []
    original = _local.redondear

    def _espia(tipo: TipoMonto, valor: Decimal) -> Decimal:
        llamadas.append((tipo, valor))
        return original(tipo, valor)

    monkeypatch.setattr(_local, "redondear", _espia)
    precio = canales.precio_venta_local(_contexto(mercado_hoy="100.15"), D("100.15"))

    assert precio is not None and precio.precio == D("76.61") and precio.techo is None
    assert llamadas == [(TipoMonto.PRECIO_VENTA_LOCAL, D("76.614750"))]


def test_b33_redondear_en_cada_paso_daria_otro_centavo():
    """El camino inválido de B33 (85.1275 → 85.13 → 76.617 → 76.62) no es el del sistema."""
    paso_a_paso = redondear(
        TipoMonto.PRECIO_VENTA_LOCAL,
        redondear(TipoMonto.PRECIO_VENTA_LOCAL, D("100.15") * D("0.85")) * D("0.90"),
    )
    assert paso_a_paso == D("76.62")
    assert canales.precio_venta_local(_contexto(mercado_hoy="100.15"), D("100.15")).precio == D(
        "76.61"
    )


def test_precio_local_rechaza_float():
    with pytest.raises(TypeError):
        canales.precio_venta_local(_contexto(), 100.15)  # type: ignore[arg-type]


@pytest.mark.parametrize("mercado_hoy", ["124.00", "100.15"])
def test_sin_reloj_reproducible(mercado_hoy):
    """El mismo contexto da el mismo registro, byte a byte (RNF-3)."""
    contexto = _contexto(mercado_hoy=mercado_hoy)
    assert motor.evaluar(contexto).a_json() == motor.evaluar(contexto).a_json()
