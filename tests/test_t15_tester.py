"""Pruebas independientes de oip-tester para T15 (Amazon sin precio de venta y redondeo una
sola vez por fórmula: B28 a, B28 b y B33).

Capacidad ``canales-y-margen``; REQ-2026-0001 v2.9 §3.2 pasos 3, 7 y 8, §3.2.1 (estado de
cada canal, "qué se calcula", concurrencia S-31), §3.2.3, §3.2.4, §5 (configuración base y
redondeo); RN-002 v2 §11; DEC-197, DEC-207, DEC-222, DEC-060; design.md CMP-13, CMP-02,
RNF-4, RNF-5.

Los datos y los resultados esperados se copian del REQ (B1, B28 y B33), no del código.

Supuestos de fixtures (el "Dado" de B1 es parcial; DEC-232):

- ``tienda-prueba`` es "Home Depot" (la cadena de la oferta, sucursal ``tp-cv``); ``ca`` es
  "Walmart" y ``cb`` otra cadena con historial viejo (no da precio de mercado hoy).
- Precio habitual $119 como en B1: **8 observaciones en 6 días** dentro de los 60 días
  anteriores, todas de cadenas que no son Amazon (en B28 b Amazon no tiene observaciones de
  oferta en 60 días, así que el $119 no puede venir de Amazon).
- B28 (a) "no está en Amazon": ninguna ficha de Amazon en el contexto.
- B28 (b): fichas con ``rankMain`` 6,000 los 7 días que terminan hoy y los 7 que terminan
  hace 30 días, 5 vendedores y 200 comprados hoy, y **ningún** ``buyBoxPrice`` en ellas. La
  variante con historial de Amazon de hace más de 60 días (días −75 a −61, suficiente para
  un precio habitual si estuviera en la ventana) fija que esas ofertas viejas no dan precio
  de venta ni mínimo de 60 días.

Fixtures sintéticos (DEC-194): comercios ficticios con subdominios de example.com; ninguna
prueba abre una URL. Instante explícito en ``America/Tijuana`` (PAR-01), sin reloj, sin red,
sin aleatoriedad y sin depender de la zona de la máquina.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_tienda_prueba import BASE, TIENDA_PRUEBA, con_tienda_prueba
from oip.catalogos import (
    Canal,
    CausaCanalCerrado,
    EstadoCanal,
    Marca,
    Motivo,
    Nivel,
    Resultado,
)
from oip.configuracion import cargar_configuracion_texto
from oip.dinero import TipoMonto, formatear_porcentaje
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import motor, referencias, rentabilidad
from oip.evaluacion.canales import _amazon, _compra, _local
from oip.evaluacion.contexto import ContextoEvaluacion, EvaluacionCanal, ObservacionRegistrada

D = Decimal
TIJUANA = ZoneInfo("America/Tijuana")

_EXTRA_COMERCIOS = (
    "  ca: {chain: cadena-a, domains: [a.example.com], amazon_listing: false}\n"
    "  cb: {chain: cadena-b, domains: [b.example.com], amazon_listing: false}\n"
)
_EXTRA_SUCURSAL = "  tp-cv: {retailer: tienda-prueba}\n"
_DOMINIO = {
    TIENDA_PRUEBA: "tienda.example.com",
    "ca": "a.example.com",
    "cb": "b.example.com",
    "amazon": "amazon.example.com",
}


def _texto() -> str:
    texto = con_tienda_prueba(BASE.read_text(encoding="utf-8"))
    assert texto.count("\nretailers:\n") == 1 and texto.count("\nstores:\n") == 1
    texto = texto.replace("\nretailers:\n", "\nretailers:\n" + _EXTRA_COMERCIOS, 1)
    return texto.replace("\nstores:\n", "\nstores:\n" + _EXTRA_SUCURSAL, 1)


CONFIG = cargar_configuracion_texto(_texto(), origen="t15-tester")
#: Día 0 (fuera de la temporada de juguetes; no aplica a herramientas de todos modos).
INSTANTE = dt.datetime(2026, 9, 9, 11, 30, tzinfo=TIJUANA)

_ids = itertools.count(0x7150_0000)
PRODUCTO = UUID(int=0x7150_FFFF)
PUB_OFERTA = UUID(int=0x7150_A001)
PUB_CA = UUID(int=0x7150_A002)
PUB_CB = UUID(int=0x7150_A003)
PUB_AMAZON = UUID(int=0x7150_A004)
_B1 = {"title": "Sierra circular T15", "brand": "MarcaT", "model": "ST-15", "gtin": "012345678905"}


def _hace(dias: int = 0, horas: float = 0) -> dt.datetime:
    return INSTANTE - dt.timedelta(days=dias, hours=horas)


def _obs(precio: str, comercio: str, publicacion: UUID, momento: dt.datetime, **extra):
    datos = {
        "retailerCode": comercio,
        "productUrl": f"https://{_DOMINIO[comercio]}/item/t15",
        "category": "tools",
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": momento.isoformat(),
        "blocked": False,
        "weightKg": "4",
        **_B1,
    }
    datos.update(extra)
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_ids)), publicacion, PRODUCTO
    )


def _oferta():
    """B1: Home Depot Chula Vista, liquidación, $29.00 con tachado $129.00, "3 disponibles"
    hace 2 h (tasa de prueba 7.75%)."""
    return _obs(
        "29.00",
        TIENDA_PRUEBA,
        PUB_OFERTA,
        _hace(horas=2),
        price={"current": "29.00", "was": "129.00", "currency": "USD"},
        availability={"state": "in_stock", "quantity": 3},
        isClearance=True,
        purchaseMode="tienda",
        storeCode="tp-cv",
        taxLocation="tienda_prueba",
    )


def _historial(walmart_hoy: str):
    """Habitual $119 (8 observaciones en 6 días, sin Amazon) y Walmart hoy hace 8 h."""
    viejos = [_obs("119.00", "ca", PUB_CA, _hace(dias=d)) for d in (59, 40, 25, 12, 5, 1)]
    viejos += [_obs("119.00", "cb", PUB_CB, _hace(dias=d)) for d in (25, 12)]
    return (*viejos, _obs(walmart_hoy, "ca", PUB_CA, _hace(horas=8)))


def _ficha(momento: dt.datetime, buy_box: str | None, **datos):
    return _obs(
        buy_box or "100.00",
        "amazon",
        PUB_AMAZON,
        momento,
        amazonListing={"buyBoxPrice": buy_box, **datos},
    )


def _fichas_b28b(con_ofertas_viejas: bool = False):
    """B28 (b): ranking 6,000 (hoy y hace 30 días), 5 vendedores, 200 comprados, sin botón de
    compra hoy ni en 60 días."""
    fichas = [_ficha(_hace(horas=1), None, rankMain=6000, sellersNew=5, boughtLastMonth=200)]
    fichas += [_ficha(_hace(dias=d), None, rankMain=6000, sellersNew=5) for d in range(1, 7)]
    fichas += [_ficha(_hace(dias=d), None, rankMain=6000, sellersNew=5) for d in range(30, 37)]
    if con_ofertas_viejas:
        fichas += [_ficha(_hace(dias=d), "119.00", sellersNew=5) for d in range(61, 76)]
    return tuple(fichas)


def _contexto(fichas=(), walmart_hoy: str = "124.00") -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=0x7150),
        instante=INSTANTE,
        configuracion=CONFIG,
        id_version_configuracion=7,
        oferta=_oferta(),
        historial=_historial(walmart_hoy),
        fichas_amazon=fichas,
    )


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    (resultado,) = [c for c in registro.canales if c.canal is canal]
    return resultado


def _pct(valor) -> str:
    return formatear_porcentaje(valor)


_CAMPOS_DE_MARGEN = (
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
)


def _assert_amazon_cerrado_sin_margen(registro) -> None:
    """REQ §3.2.1: cerrado con ``SIN PRECIO DE VENTA EN AMAZON``; "sin precio de venta en
    Amazon no hay margen de Amazon" (ni el neto informativo de un cerrado), también en el
    registro serializado (§7)."""
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON in amazon.causas_cerrado
    assert "SIN PRECIO DE VENTA EN AMAZON" in amazon.marcas
    assert {c: getattr(amazon, c) for c in _CAMPOS_DE_MARGEN} == dict.fromkeys(_CAMPOS_DE_MARGEN)
    assert Marca.MARGEN_ESTIMADO.value not in amazon.marcas
    assert Marca.COMPETENCIA_MAS_BARATA.value not in amazon.marcas
    assert registro.referencias.precio_venta_amazon is None
    guardado = json.loads(registro.a_json())
    (canal_json,) = [c for c in guardado["canales"] if c["canal"] == Canal.AMAZON.value]
    for campo in _CAMPOS_DE_MARGEN:
        assert canal_json.get(campo) is None, campo


def _assert_b28(registro) -> None:
    """Entonces de B28, común a (a) y (b)."""
    _assert_amazon_cerrado_sin_margen(registro)
    assert registro.referencias.precio_mercado_hoy == D("124.00")
    assert registro.referencias.precio_habitual == D("119.00")
    assert registro.referencias.minimo_60_dias_amazon is None
    assert _pct(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")

    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("94.86")
    assert local.costo_venta == D("9.50")
    assert local.margen_neto == D("54.11")
    assert _pct(local.margen_neto_pct) == "173.2 %"
    assert local.castigo == D("9.49")
    assert local.margen_ajustado == D("44.62")
    assert _pct(local.margen_ajustado_pct) == "142.8 %"
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert _pct(local.rendimiento_mensual_pct) == "142.8 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("89.24")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas

    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.LOCAL
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    # Sin revisión manual: ningún motivo (DEMANDA DESCONOCIDA incluido).
    assert Motivo.DEMANDA_DESCONOCIDA not in registro.motivos
    assert registro.motivos == () and registro.motivo_principal is None


# --- B28 -----------------------------------------------------------------------------------


@pytest.mark.scenario("B28 (a)")
def test_b28a_no_esta_en_amazon_cerrado_y_prevalece_sobre_demanda_desconocida():
    registro = motor.evaluar(_contexto())
    _assert_b28(registro)
    amazon = _canal(registro, Canal.AMAZON)
    # Falta el ranking: la causa de cerrado prevalece sobre DEMANDA DESCONOCIDA (§3.2.1, S-31).
    assert amazon.estado is EstadoCanal.CERRADO
    assert registro.resultado is not Resultado.REVISION_MANUAL


@pytest.mark.scenario("B28 (b)")
def test_b28b_en_amazon_sin_oferta_hoy_ni_en_60_dias():
    registro = motor.evaluar(_contexto(_fichas_b28b()))
    _assert_b28(registro)
    amazon = _canal(registro, Canal.AMAZON)
    # La demanda se conoce (ranking 6,000 ≤ 168,440): solo falta el precio de venta.
    assert amazon.causas_cerrado == (CausaCanalCerrado.SIN_PRECIO_DE_VENTA_EN_AMAZON,)
    assert amazon.causas_por_revisar == ()


@pytest.mark.scenario("B28 (b)")
def test_b28b_ofertas_de_amazon_de_hace_mas_de_60_dias_no_dan_precio_de_venta():
    """Ofertas de Amazon solo en los días −75 a −61 (15 días, historial suficiente si
    estuviera en la ventana): fuera de los 60 días, no dan precio habitual en Amazon ni
    mínimo de 60 días; B28 (b) sigue igual."""
    contexto = _contexto(_fichas_b28b(con_ofertas_viejas=True))
    assert referencias.precio_venta_amazon(contexto) is None
    assert referencias.minimo_60_dias_amazon(contexto) is None
    _assert_b28(motor.evaluar(contexto))


# --- B33 -----------------------------------------------------------------------------------

_MODULOS_CON_REDONDEO = (referencias, rentabilidad, _amazon, _compra, _local)


@pytest.fixture
def llamadas_a_redondear(monkeypatch):
    """Todas las llamadas a ``redondear`` del motor, por tipo de monto."""
    llamadas: list[tuple[TipoMonto, Decimal]] = []
    for modulo in _MODULOS_CON_REDONDEO:
        original = modulo.redondear

        def _espia(tipo, valor, _original=original):
            llamadas.append((TipoMonto(tipo), valor))
            return _original(tipo, valor)

        monkeypatch.setattr(modulo, "redondear", _espia)
    return llamadas


@pytest.mark.scenario("B33")
def test_b33_redondeo_una_sola_vez_por_formula(llamadas_a_redondear):
    registro = motor.evaluar(_contexto(walmart_hoy="100.15"))

    assert registro.referencias.precio_mercado_hoy == D("100.15")
    assert _pct(registro.descuento_real) == "75.6 %"
    assert registro.costo_compra == D("31.25")
    _assert_amazon_cerrado_sin_margen(registro)

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("76.61")  # 76.614750, no 76.62
    assert local.margen_neto == D("35.86")
    assert _pct(local.margen_neto_pct) == "114.8 %"
    assert local.castigo == D("7.66")
    assert local.margen_ajustado == D("28.20")
    assert _pct(local.margen_ajustado_pct) == "90.2 %"
    assert local.unidades == 2
    assert local.dias_para_recuperar == 30
    assert _pct(local.rendimiento_mensual_pct) == "90.2 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("56.40")
    assert Marca.SIN_COMPARABLES_LOCALES.value in local.marcas
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.LOCAL
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE

    # Una sola vez por fórmula: el precio local entra completo a redondear (100.15 × 85% ×
    # 90% = 76.614750), sin un redondeo intermedio de 100.15 × 85% (85.1275).
    precio_local = [v for t, v in llamadas_a_redondear if t is TipoMonto.PRECIO_VENTA_LOCAL]
    assert precio_local and set(precio_local) == {D("76.614750")}
    assert D("85.1275") not in {v for _, v in llamadas_a_redondear}
    # Castigo = 10% × 76.61 (el precio ya redondeado) = 7.661, una vez.
    castigos = {v for t, v in llamadas_a_redondear if t is TipoMonto.CASTIGO}
    assert castigos == {D("7.661")}

    # Sin precio de venta en Amazon no hay comisión ni margen de Amazon: el único margen neto,
    # ajustado y ganancia total que se redondean son los de la venta local.
    def _de(tipo: TipoMonto) -> list[Decimal]:
        return [v for t, v in llamadas_a_redondear if t is tipo]

    assert _de(TipoMonto.COMISION) == []
    assert _de(TipoMonto.MARGEN_NETO) == [D("35.86")]
    assert _de(TipoMonto.MARGEN_AJUSTADO) == [D("28.20")]
    assert _de(TipoMonto.GANANCIA_TOTAL) == [D("56.40")]


def test_b33_ningun_porcentaje_pasa_por_redondear(llamadas_a_redondear):
    """Los porcentajes no se redondean para calcular (DEC-060): 114.8 % y 90.2 % se muestran,
    pero el valor guardado no está cortado a 1 decimal."""
    registro = motor.evaluar(_contexto(walmart_hoy="100.15"))
    local = _canal(registro, Canal.LOCAL)
    assert local.margen_neto_pct != D("114.8") and local.margen_ajustado_pct != D("90.2")
    assert local.margen_ajustado_pct == D("28.20") / D("31.25") * 100
