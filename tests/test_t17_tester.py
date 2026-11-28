"""Pruebas independientes del tester para T17 (PR #58): impuesto por ``taxLocation`` con
respaldo (PAR-07; DEC-220), comisiones ``total_threshold`` y ``tiers`` (PAR-04; DEC-217), tasa
de devolución propia o asignada (S-27), ``TASA DE DEVOLUCIÓN DESCONOCIDA`` y Amazon por revisar
sin umbral de demanda (DEC-225). Escenarios B27 y B31.

Los datos y los resultados esperados se copian de REQ-2026-0001 v2.9 (§5, B1, B27, B31), no
del código. Fixture propio, distinto del del developer: el precio habitual sale de las fichas
de Amazon y de la segunda cadena (8 observaciones diarias, mediana $119), sin historial de la
cadena de la oferta. Comercios sintéticos con dominios de example.com; ninguna prueba abre una
URL. Instante fijo con zona explícita; sin reloj ni zona de la máquina; sin aleatoriedad.
"""

from __future__ import annotations

import datetime as dt
import itertools
from decimal import Decimal
from pathlib import Path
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
    Categoria,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    EstadoCanal,
    Motivo,
    Nivel,
    Resultado,
    marca_estimado,
)
from oip.configuracion import (
    ComisionConUmbral,
    ComisionFija,
    ComisionPorTramos,
    ErrorConfiguracion,
    cargar_configuracion,
    cargar_configuracion_texto,
)
from oip.dinero import formatear_porcentaje
from oip.entradas.capturas import leer_captura
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import canales, motor
from oip.evaluacion.contexto import ContextoEvaluacion, ObservacionRegistrada

D = Decimal
TIJUANA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 6, 15, 30, tzinfo=TIJUANA)  # fuera de la temporada de juguetes
ESTIMADO_DEVOLUCION = marca_estimado("devolución")
PRODUCCION = Path(__file__).resolve().parents[1] / "config" / "oip-config.yaml"

# --- Configuración ------------------------------------------------------------------------
# base.yaml de los escenarios + comercios sintéticos + una plataforma de particulares sintética
# (particulares.example.com) para la prueba de S-14.
_PLATAFORMA = "    plataforma_t17: {domains: [particulares.example.com]}\n"


def _texto_base() -> str:
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    ancla = "\n  platforms:\n"
    assert texto.count(ancla) == 1
    return texto.replace(ancla, ancla + _PLATAFORMA, 1)


def _config(*reemplazos: tuple[str, str]):
    texto = _texto_base()
    for viejo, nuevo in reemplazos:
        assert texto.count(viejo) == 1, viejo
        texto = texto.replace(viejo, nuevo, 1)
    return cargar_configuracion_texto(texto, origen="t17-tester")


CONFIG = _config()
C = CONFIG.contenido

# --- Fixture propio -----------------------------------------------------------------------

PRODUCTO = UUID(int=0x7170_0000)
PUB_OFERTA = UUID(int=0x7170_0001)
PUB_AMAZON = UUID(int=0x7170_0002)
PUB_CADENA2 = UUID(int=0x7170_0003)
PUB_PARTICULAR = UUID(int=0x7170_0004)
_ids = itertools.count(0x7170_1000)

_SIERRA = {"title": "Sierra T17", "brand": "MarcaT17", "model": "ST-17", "gtin": "036000291452"}
_CONSOLA = {"title": "Consola T17", "brand": "MarcaK17", "model": "CK-17", "gtin": "012345678905"}


def _hace(horas: float = 0, dias: int = 0) -> dt.datetime:
    return INSTANTE - dt.timedelta(days=dias, hours=horas)


def _reg(datos: dict, publicacion: UUID) -> ObservacionRegistrada:
    return ObservacionRegistrada(
        leer_observacion(datos), UUID(int=next(_ids)), publicacion, PRODUCTO
    )


def _base_obs(producto: dict, categoria: str, momento: dt.datetime) -> dict:
    return {
        "category": categoria,
        "seller": "comercio",
        "condition": "new",
        "extractedAt": momento.isoformat(),
        "blocked": False,
        **producto,
    }


def _oferta_tienda(
    precio: str,
    tachado: str,
    *,
    producto: dict = _SIERRA,
    categoria: str = "tools",
    peso: str = "4",
    **cambios,
) -> ObservacionRegistrada:
    """Oferta de liquidación en la sucursal sintética, "3 disponibles" hace 2 h."""
    datos = {
        **_base_obs(producto, categoria, _hace(horas=2)),
        "retailerCode": TIENDA_PRUEBA,
        "storeCode": SUCURSAL_PRUEBA,
        "productUrl": "https://example.com/t17/oferta",
        "price": {"current": precio, "was": tachado, "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": 3},
        "purchaseMode": "tienda",
        "isClearance": True,
        "weightKg": peso,
        **cambios,
    }
    return _reg(datos, PUB_OFERTA)


def _ficha(
    momento: dt.datetime,
    buy_box: str | None,
    *,
    producto: dict,
    categoria: str,
    **listing,
) -> ObservacionRegistrada:
    datos = {
        **_base_obs(producto, categoria, momento),
        "retailerCode": "amazon",
        "productUrl": "https://amazon.example.com/dp/T17",
        "price": {"current": "1.00", "currency": "USD"},
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "amazonListing": {"buyBoxPrice": buy_box, "sellersNew": 5, **listing},
    }
    return _reg(datos, PUB_AMAZON)


def _cadena2(momento: dt.datetime, precio: str, *, producto: dict, categoria: str):
    datos = {
        **_base_obs(producto, categoria, momento),
        "retailerCode": TIENDA_PRUEBA_2,
        "productUrl": "https://otra.example.com/t17",
        "price": {"current": precio, "currency": "USD"},
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
    }
    return _reg(datos, PUB_CADENA2)


def _fichas(venta: str, minimo: str, *, producto: dict, categoria: str):
    """Botón de compra ``venta`` hoy (hace 1 h) y los días −1 a −6, ranking 6,000 esos 7 días
    (promedio de 7 días 6,000), 5 vendedores, 200 comprados el mes pasado; ``minimo`` el día
    −20 (mínimo de 60 días)."""
    fichas = [
        _ficha(_hace(horas=1), venta, producto=producto, categoria=categoria,
               rankMain=6000, boughtLastMonth=200),
    ]  # fmt: skip
    fichas += [
        _ficha(_hace(dias=d), venta, producto=producto, categoria=categoria, rankMain=6000)
        for d in range(1, 7)
    ]
    fichas.append(_ficha(_hace(dias=20), minimo, producto=producto, categoria=categoria))
    return fichas


def _contexto_b1(oferta: ObservacionRegistrada, configuracion=CONFIG, **extra):
    """B1 con fixture propio: Amazon $119 hoy, mínimo de 60 días $109, la segunda cadena $124
    hoy (hace 8 h) y el día −59. Observaciones diarias anteriores a hoy: 6 × $119, $109 y $124
    → mediana de 8 = $119 (precio habitual de B1), en 8 días distintos."""
    historial = (
        _cadena2(_hace(dias=59), "124.00", producto=_SIERRA, categoria="tools"),
        _cadena2(_hace(horas=8), "124.00", producto=_SIERRA, categoria="tools"),
    )
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=next(_ids)),
        instante=INSTANTE,
        configuracion=configuracion,
        id_version_configuracion=1,
        oferta=oferta,
        historial=historial,
        fichas_amazon=tuple(_fichas("119.00", "109.00", producto=_SIERRA, categoria="tools")),
        **extra,
    )


def _canal(registro, canal: Canal):
    return next(c for c in registro.canales if c.canal is canal)


def _pct(valor) -> str:
    return formatear_porcentaje(valor)


# --- B31: tienda de Chula Vista a 8.75% ---------------------------------------------------


@pytest.mark.scenario("B31")
def test_b31_tester_chula_vista_8_75_numeros_del_req():
    registro = motor.evaluar(_contexto_b1(_oferta_tienda("29.00", "129.00",
                                                         taxLocation="chula_vista")))  # fmt: skip
    # Compra: 29 × 8.75% = 2.5375 → $2.54 → $31.54.
    assert registro.costo_compra == D("31.54")
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.costo_venta == D("33.85")
    assert (amazon.margen_neto, _pct(amazon.margen_neto_pct)) == (D("53.61"), "170.0 %")
    assert (amazon.costo_devoluciones, amazon.castigo) == (D("4.17"), D("5.00"))
    assert (amazon.margen_ajustado, _pct(amazon.margen_ajustado_pct)) == (D("44.44"), "140.9 %")
    assert (amazon.unidades, amazon.dias_para_recuperar) == (3, 37)
    assert _pct(amazon.rendimiento_mensual_pct) == "114.2 %"
    assert amazon.nivel is Nivel.MUY_RECOMENDABLE
    assert amazon.ganancia_total == D("133.32")

    local = _canal(registro, Canal.LOCAL)
    assert local.precio_venta == D("91.04")
    assert (local.margen_neto, _pct(local.margen_neto_pct)) == (D("50.00"), "158.5 %")
    assert local.castigo == D("0.00")
    assert (local.unidades, local.dias_para_recuperar) == (2, 30)
    assert _pct(local.rendimiento_mensual_pct) == "158.5 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("100.00")

    # Diferencia (133.32 − 100.00) ÷ 133.32 = 25.0% → Amazon.
    dif = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert _pct(dif) == "25.0 %"
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE


@pytest.mark.scenario("B31")
def test_b31_tester_sin_ubicacion_cargada_da_los_numeros_de_b1():
    """REQ B31: "Si la tienda no tuviera ubicación cargada, se usaría la tasa de respaldo 7.75% (los
    números de B1)." La oferta no trae ``taxLocation``."""
    registro = motor.evaluar(_contexto_b1(_oferta_tienda("29.00", "129.00")))
    assert registro.costo_compra == D("31.25")  # 29 × 7.75% = 2.2475 → $2.25
    amazon = _canal(registro, Canal.AMAZON)
    assert (amazon.margen_neto, _pct(amazon.margen_neto_pct)) == (D("53.90"), "172.5 %")
    assert (amazon.margen_ajustado, _pct(amazon.margen_ajustado_pct)) == (D("44.73"), "143.1 %")
    assert _pct(amazon.rendimiento_mensual_pct) == "116.1 %"
    assert amazon.ganancia_total == D("134.19")
    local = _canal(registro, Canal.LOCAL)
    assert (local.margen_neto, local.ganancia_total) == (D("50.29"), D("100.58"))
    assert (registro.resultado, registro.canal_elegido) == (Resultado.NIVEL_ASIGNADO, Canal.AMAZON)


@pytest.mark.scenario("B31")
def test_b31_tester_national_city_tambien_8_75():
    """DEC-220: Chula Vista y National City, 8.75%."""
    oferta = _oferta_tienda("29.00", "129.00", taxLocation="national_city").observacion
    costo = canales.costo_compra(oferta, C)
    assert (costo.impuesto, costo.total) == (D("2.54"), D("31.54"))


@pytest.mark.scenario("B31")
def test_b31_tester_tasas_solo_de_par_07():
    """La tasa de la ubicación y la de respaldo salen de ``taxes`` (PAR-07): con otros valores
    en la configuración, el costo cambia sin tocar el código."""
    otra = _config(
        ("chula_vista: {rate_pct: 8.75", "chula_vista: {rate_pct: 9.5"),
        ("fallback_rate_pct: 7.75", "fallback_rate_pct: 6.25"),
    ).contenido
    chula = _oferta_tienda("29.00", "129.00", taxLocation="chula_vista").observacion
    sin = _oferta_tienda("29.00", "129.00").observacion
    # 29 × 9.5% = 2.755 → $2.76 (medio centavo hacia arriba); 29 × 6.25% = 1.8125 → $1.81.
    assert canales.costo_compra(chula, otra).total == D("31.76")
    assert canales.costo_compra(sin, otra).total == D("30.81")
    # Una ubicación nueva, cargada solo en la configuración.
    nueva = _config(
        (
            "  fallback_rate_pct: 7.75",
            "    sintetica_t17: {rate_pct: 10.25, source: CDTFA (sintético), "
            "effective_date: 2026-06-01}\n  fallback_rate_pct: 7.75",
        )
    ).contenido
    o = _oferta_tienda("29.00", "129.00", taxLocation="sintetica_t17").observacion
    assert canales.tasa_impuesto(o, nueva.taxes) == D("10.25")
    assert canales.costo_compra(o, nueva).impuesto == D("2.97")  # 2.9725 → $2.97


def test_par07_produccion_respaldo_7_75_y_particulares_sin_impuesto():
    """La configuración versionada de producción trae el respaldo de 7.75% (DEC-220) y
    particulares exentos (S-14)."""
    prod = cargar_configuracion(PRODUCCION).contenido
    assert prod.taxes.fallback_rate_pct == D("7.75")
    assert prod.taxes.private_sellers_exempt is True
    for ubicacion in prod.taxes.locations.values():
        assert ubicacion.source and ubicacion.effective_date is not None


def test_s14_particular_sin_impuesto_aunque_traiga_ubicacion():
    """REQ §5: "Particulares sin impuesto" (S-14), aunque la publicación traiga una ubicación
    cargada a 8.75%."""
    datos = {
        "schemaVersion": "3.1",
        "retailerCode": "particular",
        "productUrl": "https://particulares.example.com/item/t17",
        "brand": "MarcaT17",
        "model": "AT-17",
        "category": "tools",
        "price": {"current": "70.00", "currency": "USD"},
        "seller": "particular",
        "condition": "used",
        "availability": {"state": "listed"},
        "purchaseMode": "particular",
        "pickupLocation": "san_diego",
        "taxLocation": "chula_vista",
        "extractedAt": _hace(horas=3).isoformat(),
        "blocked": False,
    }
    obs = leer_observacion(datos)
    assert canales.tasa_impuesto(obs, C.taxes) == D(0)
    costo = canales.costo_compra(obs, C)
    assert costo.impuesto == D("0.00")
    assert costo.total == D("79.50")  # 70 + recogida $9.50 (B18)


# --- B27: consola sin tasa propia ---------------------------------------------------------


def _contexto_consola(
    configuracion=CONFIG, categoria: str = "video_game_consoles", **extra
) -> ContextoEvaluacion:
    """Consola en liquidación a $199.99 (tachado $399.99), 2 kg; venta esperada en Amazon
    $339.99 (botón de compra) y mínimo de 60 días $339.99; la segunda cadena $339.99 el día −59
    y hoy. Habitual: mediana de 8 observaciones a $339.99."""
    historial = (
        _cadena2(_hace(dias=59), "339.99", producto=_CONSOLA, categoria=categoria),
        _cadena2(_hace(horas=8), "339.99", producto=_CONSOLA, categoria=categoria),
    )
    oferta = _oferta_tienda("199.99", "399.99", producto=_CONSOLA, categoria=categoria, peso="2")
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=next(_ids)),
        instante=INSTANTE,
        configuracion=configuracion,
        id_version_configuracion=1,
        oferta=oferta,
        historial=historial,
        fichas_amazon=tuple(_fichas("339.99", "339.99", producto=_CONSOLA, categoria=categoria)),
        **extra,
    )


def _demanda_local_baja(categoria: str):
    return leer_captura(
        "local_demand", {"category": categoria, "level": "low", "date": "2026-10-01"},
        zona=TIJUANA,
    )  # fmt: skip


@pytest.mark.scenario("B27")
def test_b27_tester_consola_comision_devoluciones_estimadas_y_por_revisar():
    registro = motor.evaluar(_contexto_consola())
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.precio_venta == D("339.99")
    # Comisión 339.99 × 8% = 27.1992 → $27.20; envío 2 kg $12 + empaque $2.
    assert amazon.costo_venta == D("27.20") + D("12.00") + D("2.00")
    # Devoluciones con la tasa de tecnología: 339.99 × 11% × 50% = 18.69945 → $18.70.
    assert amazon.costo_devoluciones == D("18.70")
    assert ESTIMADO_DEVOLUCION in amazon.marcas
    # Sin umbral de demanda: por revisar con DEMANDA DESCONOCIDA, no cerrado (DEC-225).
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_cerrado == ()
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA.value not in amazon.marcas
    # Por revisar: margen ajustado y nivel_calculado informativos; sin unidades ni días (§3.2.1).
    assert amazon.margen_ajustado is not None
    assert amazon.nivel is None
    assert (amazon.unidades, amazon.dias_para_recuperar, amazon.rendimiento_mensual_pct) == (
        None,
        None,
        None,
    )


@pytest.mark.scenario("B27")
def test_b27_tester_consola_sin_otro_canal_sigue_por_revisar():
    """DEC-225: el "—" del umbral deja Amazon por revisar, no cerrado, también con la venta
    local cerrada (demanda local baja): no hay `SIN CANAL DISPONIBLE` (§3.2.3: "ninguno
    disponible ni por revisar"). El motivo `DEMANDA DESCONOCIDA` y el resultado
    `REVISION_MANUAL` de este caso son de T19 (B11; tasks.md §14 "fuera de alcance") y no se
    afirman aquí."""
    registro = motor.evaluar(
        _contexto_consola(demanda_local=(_demanda_local_baja("video_game_consoles"),))
    )
    assert _canal(registro, Canal.LOCAL).estado is EstadoCanal.CERRADO
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert Motivo.SIN_CANAL_DISPONIBLE not in registro.motivos
    assert registro.resultado is not Resultado.DESCARTADA
    # Descuento real 41.2% (199.99 contra 339.99) ≥ 25%: nivel_calculado informativo.
    assert amazon.nivel_calculado is not None


@pytest.mark.scenario("B27")
def test_b27_tester_videojuegos_tambien_usan_la_tasa_de_tecnologia():
    """S-27: consolas **y videojuegos** usan la tasa de tecnología (11%), estimada."""
    for categoria in (Categoria.VIDEO_GAME_CONSOLES, Categoria.VIDEO_GAMES):
        tasa = canales.tasa_devolucion_amazon(categoria, C)
        assert (tasa.tasa_pct, tasa.estimada) == (D("11"), True)
    propia = canales.tasa_devolucion_amazon(Categoria.ELECTRONICS, C)
    assert (propia.tasa_pct, propia.estimada) == (D("11"), False)


@pytest.mark.scenario("B27")
@pytest.mark.parametrize("categoria", ["watches", "jewelry", "toys"])
def test_b27_tester_categorias_de_la_tabla_sin_tasa_cierran_amazon(categoria):
    """REQ §5: en la configuración de prueba ``watches``, ``jewelry`` y ``toys`` no traen tasa
    de devolución → Amazon cerrado con ``TASA DE DEVOLUCIÓN DESCONOCIDA``, sin margen ajustado
    ni nivel_calculado (canal cerrado, §3.2.1 y §3.2.2)."""
    assert canales.tasa_devolucion_amazon(categoria, C) is None
    registro = motor.evaluar(_contexto_consola(categoria=categoria))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA in amazon.causas_cerrado
    assert CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA.value in amazon.marcas
    assert ESTIMADO_DEVOLUCION not in amazon.marcas
    assert (amazon.margen_ajustado, amazon.nivel, amazon.nivel_calculado) == (None, None, None)
    assert registro.canal_elegido is not Canal.AMAZON


@pytest.mark.scenario("B27")
def test_b27_tester_solo_falta_la_tasa_cierra_un_canal_que_estaria_disponible():
    """Fixture propio: a ``tools`` (con comisión, umbral y sin restricción) se le quita la tasa
    de devolución. Con los datos de B1, Amazon pasa de disponible (B1) a cerrado con una sola
    causa, ``TASA DE DEVOLUCIÓN DESCONOCIDA``; el neto queda informativo ($53.90 de B1) y la
    venta local da el resultado (Muy recomendable, $100.58)."""
    otra = _config(
        (
            "    return_rate: {source: own, rate_pct: 7}\n",
            "",
        )
    )
    registro = motor.evaluar(_contexto_b1(_oferta_tienda("29.00", "129.00"), configuracion=otra))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.causas_cerrado == (CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,)
    assert amazon.margen_neto == D("53.90")  # cerrado: solo el neto, informativo
    assert (amazon.costo_devoluciones, amazon.margen_ajustado, amazon.nivel) == (None, None, None)
    local = _canal(registro, Canal.LOCAL)
    assert (local.nivel, local.ganancia_total) == (Nivel.MUY_RECOMENDABLE, D("100.58"))
    assert (registro.resultado, registro.canal_elegido) == (
        Resultado.NIVEL_ASIGNADO,
        Canal.LOCAL,
    )


@pytest.mark.scenario("B27")
def test_b27_tester_sin_umbral_en_tools_queda_por_revisar_no_cerrado():
    """DEC-225 con fixture propio: sin ``main_category_size`` en ``tools`` (el "—" del umbral),
    con los datos de B1 Amazon queda por revisar con DEMANDA DESCONOCIDA (no cerrado) y la
    venta local da el resultado, como B10 (a): Muy recomendable, venta local, $100.58."""
    otra = _config(
        (
            "    main_category_size: 33688021     # umbral 0.5% = 168,440 (REQ §5; RN-004 §4; "
            "DEC-225)\n",
            "",
        )
    )
    registro = motor.evaluar(_contexto_b1(_oferta_tienda("29.00", "129.00"), configuracion=otra))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_cerrado == ()
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert amazon.margen_ajustado == D("44.73")
    assert amazon.nivel_calculado is Nivel.MUY_RECOMENDABLE
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.LOCAL
    assert _canal(registro, Canal.LOCAL).ganancia_total == D("100.58")


def test_s27_tasa_asignada_de_una_categoria_sin_tasa_propia_se_rechaza_al_cargar():
    """S-27 solo asigna la tasa **propia** de otra categoría: asignar la de ``watches`` (sin
    tasa) no es una configuración válida."""
    with pytest.raises(ErrorConfiguracion):
        _config(
            (
                '  video_game_consoles:               # umbral "—"; tasa asignada (S-27)\n'
                "    commission: {type: flat, rate_pct: 8, min_per_unit: 0.30}\n"
                "    return_rate: {source: assigned, from_category: electronics}\n",
                "  video_game_consoles:\n"
                "    commission: {type: flat, rate_pct: 8, min_per_unit: 0.30}\n"
                "    return_rate: {source: assigned, from_category: watches}\n",
            )
        )


# --- Comisiones con umbral y por tramos (REQ §5; DEC-217) ---------------------------------


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("8.00", "0.64"),  # 8% del total ($10 o menos)
        ("10.00", "0.80"),  # en el umbral: "de $10 o menos"
        ("10.10", "1.52"),  # 15% del total completo: 1.515 → $1.52 (medio centavo arriba)
        ("25.00", "3.75"),  # 15% de 25, no 0.80 + 2.25
        ("2.50", "0.30"),  # 0.20 < mínimo $0.30 por unidad
    ],
)
def test_comision_belleza_total_threshold_req_5(precio, esperada):
    comision = C.categories[Categoria.BEAUTY].commission
    assert isinstance(comision, ComisionConUmbral)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("100.00", "16.00"),
        ("1500.00", "240.00"),
        ("1600.00", "243.00"),  # 240 + 3% × 100
        ("3000.00", "285.00"),  # 240 + 3% × 1,500
        ("1500.50", "240.02"),  # 240 + 0.015 = 240.015 → $240.02, una sola vez al final
    ],
)
def test_comision_relojes_tiers_req_5(precio, esperada):
    comision = C.categories[Categoria.WATCHES].commission
    assert isinstance(comision, ComisionPorTramos)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("100.00", "20.00"),
        ("250.00", "50.00"),
        ("400.00", "57.50"),  # 50 + 5% × 150
        ("255.55", "50.28"),  # 50 + 0.2775 = 50.2775 → $50.28
        ("1.00", "0.30"),  # 0.20 < mínimo
    ],
)
def test_comision_joyeria_tiers_req_5(precio, esperada):
    comision = C.categories[Categoria.JEWELRY].commission
    assert isinstance(comision, ComisionPorTramos)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


def test_comision_flat_con_minimo_por_unidad():
    """REQ §5: "Mínimo $0.30 por unidad" también en una comisión fija: 15% de $1.00 = 0.15."""
    comision = C.categories[Categoria.TOOLS].commission
    assert isinstance(comision, ComisionFija)
    assert canales.comision_amazon(D("1.00"), comision) == D("0.30")
    assert canales.comision_amazon(D("119.00"), comision) == D("17.85")  # B1


def test_comisiones_salen_de_par_04_tres_tramos_y_otro_umbral():
    """Los valores salen de PAR-04: otro umbral y una tabla de tres tramos (no fija en 2)."""
    otra = _config(
        ("threshold: 10.00", "threshold: 12.00"),
        (
            "tiers: [{up_to: 250.00, rate_pct: 20}, {up_to: null, rate_pct: 5}]",
            "tiers: [{up_to: 100.00, rate_pct: 10}, {up_to: 200.00, rate_pct: 5}, "
            "{up_to: null, rate_pct: 2}]",
        ),
    ).contenido
    belleza = otra.categories[Categoria.BEAUTY].commission
    assert canales.comision_amazon(D("11.00"), belleza) == D("0.88")  # ahora ≤ $12 → 8%
    joyeria = otra.categories[Categoria.JEWELRY].commission
    # 10% × 100 + 5% × 100 + 2% × 150 = 10 + 5 + 3.
    assert canales.comision_amazon(D("350.00"), joyeria) == D("18.00")
    assert canales.comision_amazon(D("150.00"), joyeria) == D("12.50")  # 10 + 2.50


def test_comision_por_tramos_entra_al_costo_de_venta():
    """La comisión por tramos llega al canal Amazon: ``watches`` sin restricción y con tasa,
    venta esperada $339.99 → comisión 16% = 54.3984 → $54.40; costo de venta 54.40 + 12 + 2."""
    otra = _config(
        (
            "    return_loss_pct: 50\n    amazon_restricted: true          # RN-006 §4.3\n",
            "    return_rate: {source: own, rate_pct: 12}\n    return_loss_pct: 50\n"
            "    amazon_restricted: false\n",
        )
    )
    registro = motor.evaluar(_contexto_consola(configuracion=otra, categoria="watches"))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.costo_venta == D("54.40") + D("12.00") + D("2.00")
