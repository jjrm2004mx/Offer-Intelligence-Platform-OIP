"""Pruebas de T17: impuesto por ubicación de la tienda (PAR-07; DEC-220) y valores por código
de ``category`` (PAR-04): comisión ``flat``, ``total_threshold`` y ``tiers`` (DEC-217), tasa de
devolución propia o asignada con ``ESTIMADO (devolución)`` (S-27), ``TASA DE DEVOLUCIÓN
DESCONOCIDA`` y Amazon por revisar sin umbral de demanda (DEC-225), con los escenarios B27 y
B31.

B27 no nombra la categoría "sin tasa propia ni asignada" (pregunta 2 de ``proposal.md``): la
elige este fixture de la tabla de REQ §5, ``watches`` (tiene comisión, así que el "—" que
falta es solo el de la devolución), y se comprueba también con ``jewelry`` y ``toys``.

Fixtures sintéticos: comercios ficticios con dominios de example.com y las sucursales de
``config_tienda_prueba``; ninguna prueba abre una URL. Instante explícito, sin reloj ni zona
de la máquina. Las tasas y comisiones salen solo de la configuración de prueba
(``tests/fixtures/config/base.yaml``): cuando una prueba cambia un valor de PAR-04 o PAR-07,
el resultado cambia con él.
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
    Categoria,
    CausaCanalCerrado,
    CausaCanalPorRevisar,
    DemandaAmazon,
    EstadoCanal,
    Nivel,
    Resultado,
    marca_estimado,
)
from oip.configuracion import (
    ComisionConUmbral,
    ComisionPorTramos,
    ErrorConfiguracion,
    cargar_configuracion_texto,
)
from oip.dinero import formatear_porcentaje
from oip.entradas.contrato import leer_observacion
from oip.evaluacion import canales, motor
from oip.evaluacion.contexto import ContextoEvaluacion, EvaluacionCanal, ObservacionRegistrada

D = Decimal
ESTIMADO_DEVOLUCION = marca_estimado("devolución")

# --- Configuración ------------------------------------------------------------------------


def _config(*reemplazos: tuple[str, str]):
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    for viejo, nuevo in reemplazos:
        assert texto.count(viejo) == 1, viejo
        texto = texto.replace(viejo, nuevo)
    return cargar_configuracion_texto(texto, origen="t17")


CONFIG = _config()
C = CONFIG.contenido

ZONA = ZoneInfo("America/Tijuana")
INSTANTE = dt.datetime(2026, 10, 14, 13, 0, tzinfo=ZONA)  # fuera de la temporada de juguetes
PRODUCTO = UUID(int=1700)
PUB_OFERTA = UUID(int=1701)
PUB_AMAZON = UUID(int=1702)
PUB_OTRA = UUID(int=1703)

_contador = iter(range(170_000, 170_000_000))
_URL = {
    TIENDA_PRUEBA: "https://tienda.example.com/p/17",
    TIENDA_PRUEBA_2: "https://otra.example.com/p/17",
    "amazon": "https://amazon.example.com/dp/T17",
}
_SIERRA = {"title": "Sierra circular de prueba", "brand": "MarcaP", "model": "SC-1"}
_CONSOLA = {"title": "Consola de prueba", "brand": "MarcaC", "model": "CX-1"}


def _momento(dias: int = 0, horas_antes: int = 0) -> dt.datetime:
    return INSTANTE + dt.timedelta(days=dias) - dt.timedelta(hours=horas_antes)


def _obs(
    precio: str,
    *,
    comercio: str,
    publicacion: UUID,
    momento: dt.datetime,
    producto: dict[str, str] = _SIERRA,
    categoria: str = "tools",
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


def _fichas(
    buy_box: str,
    minimo: str,
    *,
    producto: dict[str, str] = _SIERRA,
    categoria: str = "tools",
) -> list[ObservacionRegistrada]:
    """Botón de compra ``buy_box`` hoy (hace 2 h) y los 6 días anteriores, ranking 6,000 esos
    7 días y los 7 que terminan hace 30 días, 5 vendedores, 200 comprados el mes pasado;
    mínimo de 60 días ``minimo`` (hace 20 días)."""

    def ficha(precio: str | None, momento: dt.datetime, **listing) -> ObservacionRegistrada:
        return _obs(
            "999.00",
            comercio="amazon",
            publicacion=PUB_AMAZON,
            momento=momento,
            producto=producto,
            categoria=categoria,
            amazonListing={"buyBoxPrice": precio, "sellersNew": 5, **listing},
        )

    fichas = [ficha(buy_box, _momento(horas_antes=2), rankMain=6000, boughtLastMonth=200)]
    fichas += [ficha(buy_box, _momento(-d), rankMain=6000) for d in range(1, 7)]
    fichas += [ficha(None, _momento(-(30 + d)), rankMain=6000) for d in range(7)]
    fichas.append(ficha(minimo, _momento(-20)))
    return fichas


def _canal(registro, canal: Canal) -> EvaluacionCanal:
    return next(c for c in registro.canales if c.canal is canal)


# --- B31: impuesto por taxLocation (PAR-07; DEC-220) --------------------------------------


def _oferta_b1(**cambios) -> ObservacionRegistrada:
    """B1: tienda física en liquidación, herramientas, 4 kg, $29.00 con tachado $129.00,
    "3 disponibles" hace 2 h; ``taxLocation`` según el caso."""
    datos = {
        "storeCode": SUCURSAL_PRUEBA,
        "gtin": "036000291452",
        "weightKg": "4",
        "price": {"current": "29.00", "was": "129.00", "currency": "USD"},
        "availability": {"state": "in_stock", "quantity": 3},
        "isClearance": True,
        "purchaseMode": "tienda",
        "taxLocation": "tienda_prueba",
        **cambios,
    }
    return _obs(
        "29.00", comercio=TIENDA_PRUEBA, publicacion=PUB_OFERTA, momento=_momento(horas_antes=2),
        **datos,
    )  # fmt: skip


def _historial_b1() -> list[ObservacionRegistrada]:
    """La segunda cadena: $124 hoy (hace 8 h) y hace 60 días (60 días de historial)."""
    return [
        _obs("124.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(-60)),
        _obs("124.00", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA,
             momento=_momento(horas_antes=8)),
    ]  # fmt: skip


def _contexto_b1(oferta=None, configuracion=CONFIG) -> ContextoEvaluacion:
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=1731),
        instante=INSTANTE,
        configuracion=configuracion,
        id_version_configuracion=1,
        oferta=_oferta_b1() if oferta is None else oferta,
        historial=tuple(_historial_b1()),
        fichas_amazon=tuple(_fichas("119.00", "109.00")),
    )


@pytest.mark.scenario("B31")
def test_b31_tienda_de_chula_vista_a_8_75():
    registro = motor.evaluar(_contexto_b1(_oferta_b1(taxLocation="chula_vista")))

    costo = canales.costo_compra(_oferta_b1(taxLocation="chula_vista").observacion, C)
    assert (costo.tasa_impuesto_pct, costo.impuesto, costo.total) == (
        D("8.75"),
        D("2.54"),  # 29 × 8.75% = 2.5375 → $2.54
        D("31.54"),
    )
    assert registro.costo_compra == D("31.54")

    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.costo_venta == D("33.85")
    assert amazon.margen_neto == D("53.61")
    assert formatear_porcentaje(amazon.margen_neto_pct) == "170.0 %"
    assert (amazon.costo_devoluciones, amazon.castigo) == (D("4.17"), D("5.00"))
    assert amazon.margen_ajustado == D("44.44")
    assert formatear_porcentaje(amazon.margen_ajustado_pct) == "140.9 %"
    assert (amazon.unidades, amazon.dias_para_recuperar) == (3, 37)
    assert formatear_porcentaje(amazon.rendimiento_mensual_pct) == "114.2 %"
    assert amazon.nivel is Nivel.MUY_RECOMENDABLE
    assert amazon.ganancia_total == D("133.32")

    local = _canal(registro, Canal.LOCAL)
    assert local.estado is EstadoCanal.DISPONIBLE
    assert local.precio_venta == D("91.04")
    assert local.margen_neto == D("50.00")
    assert formatear_porcentaje(local.margen_neto_pct) == "158.5 %"
    assert local.castigo == D("0.00")
    assert (local.unidades, local.dias_para_recuperar) == (2, 30)
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "158.5 %"
    assert local.nivel is Nivel.MUY_RECOMENDABLE
    assert local.ganancia_total == D("100.00")

    diferencia = (amazon.ganancia_total - local.ganancia_total) / amazon.ganancia_total * 100
    assert formatear_porcentaje(diferencia) == "25.0 %"
    assert registro.canal_elegido is Canal.AMAZON
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert registro.canal_aviso is Canal.AMAZON


@pytest.mark.scenario("B31")
@pytest.mark.parametrize(
    "ubicacion",
    [None, "", "   ", "ubicacion_no_cargada"],
    ids=["ausente", "vacia", "espacios", "no_cargada"],
)
def test_b31_sin_ubicacion_cargada_usa_el_respaldo_y_da_los_numeros_de_b1(ubicacion):
    """Vacío = ausente; una ubicación que no está en la tabla tampoco está "cargada"."""
    registro = motor.evaluar(_contexto_b1(_oferta_b1(taxLocation=ubicacion)))
    assert registro.costo_compra == D("31.25")  # 29 × 7.75% = 2.2475 → $2.25 (B1)
    amazon = _canal(registro, Canal.AMAZON)
    assert (amazon.margen_neto, amazon.margen_ajustado, amazon.ganancia_total) == (
        D("53.90"),
        D("44.73"),
        D("134.19"),
    )
    assert _canal(registro, Canal.LOCAL).ganancia_total == D("100.58")
    assert registro.canal_elegido is Canal.AMAZON


@pytest.mark.scenario("B31")
def test_b31_la_ubicacion_se_lee_sin_espacios_alrededor():
    oferta = _oferta_b1(taxLocation="  chula_vista  ").observacion
    assert canales.tasa_impuesto(oferta, C.taxes) == D("8.75")


@pytest.mark.scenario("B31")
def test_b31_la_tasa_de_la_ubicacion_sale_de_par_07():
    """Cambiar la tasa de Chula Vista en PAR-07 cambia el impuesto, sin tocar el código."""
    otra = _config(("chula_vista: {rate_pct: 8.75", "chula_vista: {rate_pct: 9.25"))
    oferta = _oferta_b1(taxLocation="chula_vista")
    costo = canales.costo_compra(oferta.observacion, otra.contenido)
    assert (costo.tasa_impuesto_pct, costo.impuesto, costo.total) == (
        D("9.25"),
        D("2.68"),  # 29 × 9.25% = 2.6825 → $2.68
        D("31.68"),
    )
    assert motor.evaluar(_contexto_b1(oferta, configuracion=otra)).costo_compra == D("31.68")


@pytest.mark.scenario("B31")
def test_b31_la_tasa_de_respaldo_sale_de_par_07():
    """La tasa de respaldo es ``taxes.fallback_rate_pct``, no un 7.75 fijo en el código."""
    otra = _config(("fallback_rate_pct: 7.75", "fallback_rate_pct: 8.25"))
    oferta = _oferta_b1(taxLocation=None)
    costo = canales.costo_compra(oferta.observacion, otra.contenido)
    assert (costo.tasa_impuesto_pct, costo.impuesto, costo.total) == (
        D("8.25"),
        D("2.39"),  # 29 × 8.25% = 2.3925 → $2.39
        D("31.39"),
    )
    # Con una ubicación cargada no cuenta el respaldo.
    cargada = _oferta_b1(taxLocation="chula_vista").observacion
    assert canales.tasa_impuesto(cargada, otra.contenido.taxes) == D("8.75")


def test_par_07_cada_ubicacion_trae_fuente_y_fecha_de_vigencia():
    """DEC-220: la tabla de impuestos guarda la fuente (CDTFA) y la fecha de vigencia."""
    chula = C.taxes.locations["chula_vista"]
    assert chula.rate_pct == D("8.75")
    assert chula.source.startswith("CDTFA")
    assert chula.effective_date == dt.date(2026, 1, 1)
    con_fecha = (
        "chula_vista: {rate_pct: 8.75, source: CDTFA (sintético), effective_date: 2026-01-01}"
    )
    with pytest.raises(ErrorConfiguracion):
        _config((con_fecha, "chula_vista: {rate_pct: 8.75, source: CDTFA (sintético)}"))


def test_el_impuesto_redondea_una_sola_vez():
    """29 × 8.75% = 2.5375: se redondea el impuesto ($2.54) y el total una vez ($31.54)."""
    costo = canales.costo_compra(_oferta_b1(taxLocation="chula_vista").observacion, C)
    assert costo.total == costo.precio + costo.impuesto + costo.envio_hacia_mi
    assert all(
        type(v) is Decimal
        for v in (costo.precio, costo.tasa_impuesto_pct, costo.impuesto, costo.total)
    )


# --- B27: consola sin tasa propia (PAR-04; S-27; DEC-225) ---------------------------------


def _consola(categoria: str = "video_game_consoles", **cambios) -> ObservacionRegistrada:
    """Consola en línea a $150.00 (tachado $339.99), 2 kg, tienda a 7.75%."""
    datos = {
        "weightKg": "2",
        "price": {"current": "150.00", "was": "339.99", "currency": "USD"},
        "taxLocation": "tienda_prueba",
        **cambios,
    }
    return _obs(
        "150.00",
        comercio=TIENDA_PRUEBA,
        publicacion=PUB_OFERTA,
        momento=_momento(horas_antes=2),
        producto=_CONSOLA,
        categoria=categoria,
        **datos,
    )


def _contexto_b27(categoria: str = "video_game_consoles", configuracion=CONFIG):
    """Venta esperada en Amazon $339.99 (botón de compra de 7 días), mínimo de 60 días
    $339.99 y la segunda cadena a $339.99 (historial de 60 días)."""
    historial = [
        _obs("339.99", comercio=TIENDA_PRUEBA_2, publicacion=PUB_OTRA, momento=_momento(-d),
             producto=_CONSOLA, categoria=categoria)
        for d in (60, 40, 20, 10, 1)
    ]  # fmt: skip
    return ContextoEvaluacion(
        id_evaluacion=UUID(int=1727),
        instante=INSTANTE,
        configuracion=configuracion,
        id_version_configuracion=1,
        oferta=_consola(categoria),
        historial=tuple(historial),
        fichas_amazon=tuple(_fichas("339.99", "339.99", producto=_CONSOLA, categoria=categoria)),
    )


@pytest.mark.scenario("B27")
def test_b27_consola_con_la_tasa_de_tecnologia_estimada_y_por_revisar():
    contexto = _contexto_b27()
    registro = motor.evaluar(contexto)
    amazon = _canal(registro, Canal.AMAZON)

    assert amazon.precio_venta == D("339.99")
    comision = C.categories[Categoria.VIDEO_GAME_CONSOLES].commission
    assert canales.comision_amazon(D("339.99"), comision) == D("27.20")  # 339.99 × 8%
    # Costo de venta = comisión + envío (2 kg: $12) + empaque ($2).
    assert amazon.costo_venta == D("27.20") + D("12.00") + D("2.00")

    # Devoluciones con la tasa de tecnología: 339.99 × 11% × 50% = 18.69945 → $18.70.
    tasa = canales.tasa_devolucion_amazon(Categoria.VIDEO_GAME_CONSOLES, C)
    assert (tasa.tasa_pct, tasa.perdida_pct, tasa.estimada) == (D("11"), D("50"), True)
    assert amazon.costo_devoluciones == D("18.70")
    assert ESTIMADO_DEVOLUCION in amazon.marcas

    # Sin umbral de demanda (sin tamaño de categoría): por revisar, no cerrado (DEC-225).
    assert C.categories[Categoria.VIDEO_GAME_CONSOLES].main_category_size is None
    ranking = canales.ranking_amazon(contexto)
    demanda = canales.demanda_en_amazon(
        Categoria.VIDEO_GAME_CONSOLES, ranking, canales.ficha_vigente(contexto), C
    )
    assert ranking.promedio == D(6000)
    assert demanda.demanda is DemandaAmazon.DESCONOCIDA
    assert amazon.estado is EstadoCanal.POR_REVISAR
    assert amazon.causas_cerrado == ()
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert amazon.margen_ajustado is not None  # por revisar: se calcula, no se elige
    assert registro.canal_elegido is not Canal.AMAZON


@pytest.mark.scenario("B27")
def test_b27_la_tasa_asignada_sale_de_la_categoria_de_origen():
    """La tasa asignada es la de ``from_category`` en PAR-04 (S-27), no un 11% fijo."""
    otra = _config(
        (
            '  electronics:                       # comisión y umbral "—"\n'
            "    return_rate: {source: own, rate_pct: 11}\n",
            '  electronics:                       # comisión y umbral "—"\n'
            "    return_rate: {source: own, rate_pct: 13}\n",
        )
    )
    tasa = canales.tasa_devolucion_amazon(Categoria.VIDEO_GAME_CONSOLES, otra.contenido)
    assert (tasa.tasa_pct, tasa.estimada) == (D("13"), True)
    amazon = _canal(motor.evaluar(_contexto_b27(configuracion=otra)), Canal.AMAZON)
    assert amazon.costo_devoluciones == D("22.10")  # 339.99 × 13% × 50% = 22.09935
    assert ESTIMADO_DEVOLUCION in amazon.marcas


@pytest.mark.scenario("B27")
def test_b27_tasa_propia_no_lleva_estimado():
    amazon = _canal(motor.evaluar(_contexto_b1()), Canal.AMAZON)
    assert canales.tasa_devolucion_amazon(Categoria.TOOLS, C).estimada is False
    assert ESTIMADO_DEVOLUCION not in amazon.marcas


@pytest.mark.scenario("B27")
@pytest.mark.parametrize(
    ("categoria", "causas"),
    [
        (
            "watches",
            (
                CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON,
                CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,
            ),
        ),
        (
            "jewelry",
            (
                CausaCanalCerrado.NO_VENDIBLE_EN_AMAZON,
                CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,
            ),
        ),
        (
            "toys",
            (
                CausaCanalCerrado.COMISION_DESCONOCIDA,
                CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,
            ),
        ),
    ],
)
def test_b27_categoria_sin_tasa_propia_ni_asignada_cierra_amazon(categoria, causas):
    """Las categorías de la tabla de §5 sin tasa (``watches``, ``jewelry``, ``toys``): Amazon
    cerrado con ``TASA DE DEVOLUCIÓN DESCONOCIDA``, en el orden del catálogo (§3.2.1) junto a
    las otras causas de cada categoría. Cerrado prevalece sobre por revisar (S-31)."""
    assert canales.tasa_devolucion_amazon(categoria, C) is None
    registro = motor.evaluar(_contexto_b27(categoria))
    amazon = _canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.causas_cerrado == causas
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)
    assert CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA.value in amazon.marcas
    assert ESTIMADO_DEVOLUCION not in amazon.marcas
    assert (amazon.costo_devoluciones, amazon.margen_ajustado, amazon.nivel) == (None, None, None)
    assert registro.canal_elegido is not Canal.AMAZON


@pytest.mark.scenario("B27")
def test_b27_watches_solo_le_falta_la_tasa_de_devolucion():
    """El fixture elegido (pregunta 2): ``watches`` tiene comisión, sin tasa propia ni asignada.
    Sin restricción en Amazon queda una sola causa: ``TASA DE DEVOLUCIÓN DESCONOCIDA``."""
    otra = _config(
        (
            "    amazon_restricted: true          # RN-006 §4.3\n"
            "    subcategory_rank_required: true  # RN-004 §4\n",
            "    amazon_restricted: false\n    subcategory_rank_required: true  # RN-004 §4\n",
        )
    )
    assert otra.contenido.categories[Categoria.WATCHES].commission is not None
    amazon = _canal(motor.evaluar(_contexto_b27("watches", configuracion=otra)), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.causas_cerrado == (CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,)
    assert amazon.costo_venta is not None  # neto informativo del canal cerrado
    assert amazon.margen_neto is not None and amazon.margen_ajustado is None


@pytest.mark.scenario("B27")
def test_b27_una_categoria_que_pierde_su_tasa_asignada_cierra_amazon():
    """Si la configuración quita la tasa asignada de la consola, Amazon se cierra."""
    otra = _config(
        (
            "    commission: {type: flat, rate_pct: 8, min_per_unit: 0.30}\n"
            "    return_rate: {source: assigned, from_category: electronics}\n",
            "    commission: {type: flat, rate_pct: 8, min_per_unit: 0.30}\n",
        )
    )
    amazon = _canal(motor.evaluar(_contexto_b27(configuracion=otra)), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert amazon.causas_cerrado == (CausaCanalCerrado.TASA_DE_DEVOLUCION_DESCONOCIDA,)
    assert amazon.causas_por_revisar == (CausaCanalPorRevisar.DEMANDA_DESCONOCIDA,)


@pytest.mark.scenario("B27")
def test_b27_con_umbral_de_demanda_cargado_la_consola_no_queda_por_revisar():
    """El "por revisar" de B27 viene del umbral ausente en PAR-04: con ``main_category_size``
    cargado (1,200,000 × 0.5% = 6,000 ≥ ranking 6,000) la demanda es suficiente."""
    otra = _config(
        (
            '  video_game_consoles:               # umbral "—"; tasa asignada (S-27)\n',
            "  video_game_consoles:\n    main_category_size: 1200000\n",
        )
    )
    amazon = _canal(motor.evaluar(_contexto_b27(configuracion=otra)), Canal.AMAZON)
    assert amazon.estado is EstadoCanal.DISPONIBLE
    assert amazon.causas_por_revisar == ()
    assert ESTIMADO_DEVOLUCION in amazon.marcas


# --- Comisiones con umbral y por tramos (REQ §5; DEC-217) ---------------------------------


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("10.00", "0.80"),  # 8% del total: el total es de $10 o menos
        ("9.99", "0.80"),  # 0.7992
        ("10.01", "1.50"),  # 15% del total completo (1.5015), no por tramos (0.8015)
        ("40.00", "6.00"),
        ("3.00", "0.30"),  # 0.24 < mínimo $0.30 por unidad
    ],
)
def test_comision_total_threshold_belleza(precio, esperada):
    comision = C.categories[Categoria.BEAUTY].commission
    assert isinstance(comision, ComisionConUmbral)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("200.00", "32.00"),  # 16% de 200
        ("1500.00", "240.00"),  # todo en el primer tramo
        ("1500.01", "240.00"),  # 240 + 0.0003 → una vez al final
        ("2000.00", "255.00"),  # 16% × 1,500 + 3% × 500
        ("1.00", "0.30"),  # 0.16 < mínimo
    ],
)
def test_comision_tiers_relojes(precio, esperada):
    comision = C.categories[Categoria.WATCHES].commission
    assert isinstance(comision, ComisionPorTramos)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


@pytest.mark.parametrize(
    ("precio", "esperada"),
    [
        ("250.00", "50.00"),  # todo en el primer tramo
        ("300.00", "52.50"),  # 20% × 250 + 5% × 50
        ("250.10", "50.01"),  # 50 + 0.005 = 50.005 → $50.01, una vez al final
        ("1000.00", "87.50"),  # 50 + 37.50
    ],
)
def test_comision_tiers_joyeria(precio, esperada):
    comision = C.categories[Categoria.JEWELRY].commission
    assert isinstance(comision, ComisionPorTramos)
    assert canales.comision_amazon(D(precio), comision) == D(esperada)


def test_comisiones_salen_de_par_04():
    """Cambiar el umbral o un tramo en PAR-04 cambia la comisión, sin tocar el código."""
    otra = _config(
        ("threshold: 10.00", "threshold: 20.00"),
        ("{up_to: 1500.00, rate_pct: 16}", "{up_to: 1000.00, rate_pct: 16}"),
    ).contenido
    assert canales.comision_amazon(D("15.00"), otra.categories[Categoria.BEAUTY].commission) == D(
        "1.20"
    )
    relojes = otra.categories[Categoria.WATCHES].commission
    assert canales.comision_amazon(D("2000.00"), relojes) == D("190.00")  # 160 + 30


def test_comision_rechaza_float_y_precio_negativo():
    comision = C.categories[Categoria.WATCHES].commission
    with pytest.raises(TypeError):
        canales.comision_amazon(2000.0, comision)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        canales.comision_amazon(D("-1"), comision)
    with pytest.raises(TypeError):
        canales.comision_amazon(D("10"), None)  # type: ignore[arg-type]
