"""T72: motor de opciones de la búsqueda por artículo (CMP-74; RN-011 v2 §4; D1 a D6).

Todo sintético: observaciones armadas en la prueba con URLs que nunca se abren, sin red ni
consulta a comercios (DEC-194). El motor es puro: el instante llega como dato.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any

import pytest

from config_v4 import configuracion_v4
from oip.busqueda.modelos import (
    AVISO_REPETIR,
    DatoBusqueda,
    EstadoComercio,
    Grupo,
    MarcaOpcion,
    MotivoOpcion,
    Resultado,
    TipoItem,
    item_de,
    normalizar_modelo,
)
from oip.busqueda.opciones import armar_opciones, tasa_impuesto_pct
from oip.catalogos import CalidadPrecio, Condicion, Confianza
from oip.dinero import formatear_porcentaje
from oip.entradas.capturas import Modalidad, SolicitudCliente, leer_captura
from oip.entradas.contrato import leer_observacion

AHORA = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)
UPC = "045496882884"  # GTIN-12 sintético con dígito verificador válido
TODOS = ("homedepot", "walmart", "target", "bestbuy", "gamestop", "nintendo", "amazon")


def _cfg(**cambios: Any):
    # wm-chula-vista con distancia: viaje = (20 km × 0.20) + (1.4 + 1.5 + 0.5 h) × 15 = $55.00.
    base = {
        "stores__wm-chula-vista": {
            "retailer": "walmart",
            "garita_km": 10,
            "trip_km": 20,
            "trip_drive_hours": 1.4,
        }
    }
    return configuracion_v4(**{**base, **cambios}).contenido


def _solicitud(**cambios: Any) -> SolicitudCliente:
    datos = {
        "clientAlias": "cliente-sintetico",
        "items": [UPC],
        "quantity": 1,
        "modality": "buy_and_deliver",
        "date": "2026-12-18",
    }
    datos.update(cambios)
    captura = leer_captura("client_request", datos, zona="America/Tijuana")
    assert isinstance(captura, SolicitudCliente)
    return captura


_N = iter(range(1, 10_000))


def _obs(
    comercio: str,
    precio: str,
    *,
    hace_min: int = 10,
    estado: str = "in_stock_confirmed",
    modo: str = "envio",
    tienda: str | None = None,
    vendedor: str = "comercio",
    gtin: str | None = UPC,
    modelo: str | None = None,
    cantidad: int | None = None,
    envio: str | None = None,
    condicion: str | None = "new",
    titulo: str = "Consola sintética",
    **extra: Any,
) -> DatoBusqueda:
    n = next(_N)
    datos: dict[str, Any] = {
        "retailerCode": comercio,
        "productUrl": f"https://www.{comercio}.com/p/sintetico-{n}",
        "title": titulo,
        "category": "video_game_consoles",
        "price": {"current": precio},
        "seller": vendedor,
        "availability": {"state": estado, **({"quantity": cantidad} if cantidad else {})},
        "purchaseMode": modo,
        "extractedAt": (AHORA - dt.timedelta(minutes=hace_min)).isoformat(),
        "blocked": False,
    }
    if tienda:
        datos["storeCode"] = tienda
    if gtin:
        datos["gtin"] = gtin
    if modelo:
        datos["brand"] = "MARCA-SINTETICA"
        datos["model"] = modelo
    if envio is not None:
        datos["shipping"] = {"toMeCost": envio}
    if condicion:
        datos["condition"] = condicion
    return DatoBusqueda(leer_observacion(datos), referencia=f"obs-{n}", **extra)


def _estados(**cambios: EstadoComercio) -> dict[str, EstadoComercio]:
    return {c: cambios.get(c, EstadoComercio.CONSULTADO) for c in TODOS}


def _d1_datos() -> list[DatoBusqueda]:
    return [
        _obs("walmart", "299.00", hace_min=40, estado="in_stock", modo="tienda",
             tienda="wm-chula-vista"),
        _obs("walmart", "329.00"),
        _obs("amazon", "339.99"),
        _obs("walmart", "289.00", hace_min=180, estado="limited_stock", modo="tienda",
             tienda="wm-national-city"),
    ]  # fmt: skip


# --- D1 ------------------------------------------------------------------------------


@pytest.mark.scenario("D1")
def test_d1_nintendo_switch_lista_recomendada_y_ahorro():
    lista = armar_opciones(_solicitud(), _d1_datos(), _estados(), AHORA, _cfg())
    assert lista.resultado is Resultado.CON_OPCIONES
    assert [(o.comercio, o.sucursal, o.total) for o in lista.disponibles] == [
        ("walmart", "wm-chula-vista", Decimal("299.00")),
        ("walmart", None, Decimal("329.00")),
        ("amazon", None, Decimal("339.99")),
    ]
    rec = lista.recomendada
    assert rec is lista.disponibles[0] and rec.recomendada
    assert [o.recomendada for o in lista.disponibles] == [True, False, False]
    assert rec.confianza is Confianza.MEDIA
    assert lista.modalidad_sugerida is Modalidad.BUY_AND_DELIVER
    assert lista.ahorro == Decimal("30.00")
    (otra,) = lista.otras
    assert (otra.sucursal, otra.total, otra.confianza) == (
        "wm-national-city",
        Decimal("289.00"),
        Confianza.BAJA,
    )
    assert otra.motivo is MotivoOpcion.CONFIANZA_BAJA
    assert otra.texto_motivo == "confianza Baja o sin dato"
    assert not otra.recomendada
    sin = dict(lista.comercios_sin_opciones)
    assert sin["homedepot"] == "sin resultado"
    assert "walmart" not in sin and "amazon" not in sin
    assert lista.aviso is None


@pytest.mark.scenario("D1")
def test_d1_costos_aparte_no_cambian_el_orden():
    lista = armar_opciones(_solicitud(), _d1_datos(), _estados(), AHORA, _cfg())
    costos = lista.costos_aparte
    assert costos is not None
    assert (costos.viaje, costos.entrega, costos.suma) == (
        Decimal("55.00"),
        Decimal("9.50"),
        Decimal("64.50"),
    )
    assert lista.recomendada.total == Decimal("299.00")


@pytest.mark.scenario("D1")
def test_d1_calidad_con_comercio_igual_a_cadena():
    lista = armar_opciones(_solicitud(), _d1_datos(), _estados(), AHORA, _cfg())
    calidad = {(o.comercio, o.sucursal): o.calidad for o in (*lista.disponibles, *lista.otras)}
    assert calidad == {
        ("walmart", "wm-chula-vista"): CalidadPrecio.PRECIO_COMPETITIVO,
        ("walmart", None): CalidadPrecio.PRECIO_COMPETITIVO,
        ("amazon", None): CalidadPrecio.PRECIO_NORMAL,
        ("walmart", "wm-national-city"): CalidadPrecio.PRECIO_COMPETITIVO,
    }


@pytest.mark.scenario("D1")
def test_d1_impuesto_se_muestra_y_no_ordena():
    lista = armar_opciones(_solicitud(), _d1_datos(), _estados(), AHORA, _cfg())
    assert lista.tasa_impuesto_pct == Decimal("7.75")
    # 299.00 × 7.75% = 23.1725 → 23.17; 339.99 × 7.75% = 26.349225 → 26.35.
    assert [o.impuesto_estimado for o in lista.disponibles] == [
        Decimal("23.17"),
        Decimal("25.50"),
        Decimal("26.35"),
    ]


def test_impuesto_con_el_codigo_postal_de_la_tabla():
    cfg = _cfg(client_search__tax_by_postal_code={"91910": 8.75})
    lista = armar_opciones(_solicitud(postalCode="91910"), _d1_datos(), _estados(), AHORA, cfg)
    assert lista.tasa_impuesto_pct == Decimal("8.75")
    assert lista.recomendada.impuesto_estimado == Decimal("26.16")  # 299 × 8.75% = 26.1625
    otro = tasa_impuesto_pct(_solicitud(postalCode="92101"), cfg.client_search)
    assert otro == Decimal("7.75")


def test_solo_enlace_sin_costos_aparte_si_la_recomendada_es_en_linea():
    datos = [_obs("walmart", "329.00"), _obs("amazon", "339.99")]
    lista = armar_opciones(_solicitud(modality="link_only"), datos, _estados(), AHORA, _cfg())
    assert lista.modalidad_sugerida is Modalidad.LINK_ONLY
    assert lista.modalidad_capturada is Modalidad.LINK_ONLY
    assert lista.costos_aparte is None


def test_tienda_sin_distancia_da_entrega_sin_viaje():
    datos = [_obs("walmart", "299.00", estado="in_stock", modo="tienda", tienda="wm-national-city")]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.costos_aparte is not None
    assert lista.costos_aparte.viaje is None and lista.costos_aparte.suma is None
    assert lista.costos_aparte.entrega == Decimal("9.50")


# --- D2 ------------------------------------------------------------------------------


@pytest.mark.scenario("D2")
def test_d2_nada_disponible():
    datos = [_obs("walmart", "289.00", hace_min=180, estado="limited_stock", modo="tienda",
                  tienda="wm-national-city")]  # fmt: skip
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.resultado is Resultado.SIN_DISPONIBLES
    assert lista.resultado.texto == "sin opciones disponibles"
    assert lista.aviso == AVISO_REPETIR == "repetir la búsqueda más tarde"
    assert lista.recomendada is None and lista.ahorro is None and len(lista.otras) == 1
    assert lista.modalidad_sugerida is None and lista.costos_aparte is None


@pytest.mark.scenario("D8")
def test_sin_ninguna_opcion_dice_revisar_el_modelo():
    lista = armar_opciones(_solicitud(), [], _estados(), AHORA, _cfg())
    assert lista.resultado is Resultado.SIN_RESULTADOS
    assert lista.resultado.texto == "sin resultados, revisar el modelo"
    assert lista.aviso is None
    assert set(lista.comercios_sin_opciones.values()) == {"sin resultado"}


# --- D3 ------------------------------------------------------------------------------


@pytest.mark.scenario("D3")
def test_d3_empate_gana_la_mas_reciente():
    datos = [_obs("amazon", "329.00", hace_min=40), _obs("walmart", "329.00", hace_min=10)]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.comercio == "walmart"
    assert lista.ahorro == Decimal("0.00")


@pytest.mark.scenario("D3")
def test_d3_empate_por_envio_y_por_confianza():
    # Mismo total: menor envío primero.
    datos = [_obs("amazon", "319.00", envio="10.00"), _obs("walmart", "329.00", hace_min=50)]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.comercio == "walmart"
    # Mismo total y envío: Alta (en línea confirmada) gana a Media (tienda), aunque sea más vieja.
    datos = [
        _obs("walmart", "329.00", hace_min=5, estado="in_stock", modo="tienda",
             tienda="wm-chula-vista"),
        _obs("amazon", "329.00", hace_min=50),
    ]  # fmt: skip
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.comercio == "amazon"


# --- D4 y D6 -------------------------------------------------------------------------


@pytest.mark.scenario("D4")
def test_d4_solo_por_nombre_va_a_otras():
    datos = [_obs("target", "310.00", gtin=None, titulo="Consola Switch OLED blanca")]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    (otra,) = lista.otras
    assert otra.motivo is MotivoOpcion.SOLO_POR_NOMBRE
    assert otra.texto_motivo == "verificar que sea el mismo modelo"
    assert otra.item is None and lista.disponibles == ()


@pytest.mark.scenario("D6")
def test_d6_vendedor_externo_nunca_es_la_recomendada():
    datos = [_obs("walmart", "279.00", vendedor="externo"), _obs("amazon", "339.99")]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.comercio == "amazon"
    (otra,) = lista.otras
    assert (otra.total, otra.motivo) == (Decimal("279.00"), MotivoOpcion.VENDEDOR_EXTERNO)
    assert otra.texto_motivo == "vendedor externo"
    assert otra.calidad is CalidadPrecio.DESCUENTO_CUESTIONABLE


def test_otro_producto_no_entra_a_la_lista():
    datos = [_obs("walmart", "199.00", gtin="012345678905")]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.resultado is Resultado.SIN_RESULTADOS


def test_estado_no_aceptado_y_orden_de_motivos():
    # Usado y de vendedor externo: el primer motivo es el estado (design.md §3 paso 3).
    datos = [_obs("walmart", "250.00", condicion="used", vendedor="externo")]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    (otra,) = lista.otras
    assert otra.motivo is MotivoOpcion.ESTADO_NO_ACEPTADO
    assert otra.calidad is CalidadPrecio.NO_APLICA
    # Si el cliente acepta usados, sigue en otras por el vendedor externo.
    lista = armar_opciones(
        _solicitud(acceptedConditions=["new", "used"]), datos, _estados(), AHORA, _cfg()
    )
    assert lista.otras[0].motivo is MotivoOpcion.VENDEDOR_EXTERNO


def test_cuenta_especial_membresia_y_no_disponible():
    datos = [
        _obs("walmart", "280.00", cuenta_especial=True),
        _obs("target", "281.00", membresia=True),
        _obs("bestbuy", "282.00", estado="out_of_stock"),
        _obs("gamestop", "283.00", estado="out_of_stock", modo="tienda", tienda="gs-1"),
    ]
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert [o.texto_motivo for o in lista.otras] == [
        "puede requerir cuenta especial",
        "requiere membresía",
        "no disponible",
        "no disponible",
    ]


def test_estados_de_los_comercios_sin_opciones():
    estados = _estados(
        target=EstadoComercio.EN_PAUSA,
        bestbuy=EstadoComercio.SIN_ADQUISICION,
        gamestop=EstadoComercio.TOPE_DIARIO,
        nintendo=EstadoComercio.ERROR_CONSULTA,
    )
    lista = armar_opciones(_solicitud(), _d1_datos(), estados, AHORA, _cfg())
    assert dict(lista.comercios_sin_opciones) == {
        "homedepot": "sin resultado",
        "target": "no consultado (en pausa)",
        "bestbuy": "no consultado (sin adquisición)",
        "gamestop": "no consultado (tope diario)",
        "nintendo": "sin resultado (error de consulta)",
    }


def test_la_ficha_de_amazon_no_es_una_opcion():
    dato = _obs("amazon", "339.99")
    ficha = dataclasses.replace(
        dato,
        observacion=dato.observacion.model_copy(
            update={"amazon_listing": leer_observacion_ficha()}
        ),
    )
    lista = armar_opciones(_solicitud(), [ficha], _estados(), AHORA, _cfg())
    assert lista.resultado is Resultado.SIN_RESULTADOS


def leer_observacion_ficha():
    from oip.entradas.contrato import FichaAmazon

    return FichaAmazon(buy_box_price=Decimal("339.99"))


# --- D5: varias piezas ---------------------------------------------------------------


@pytest.mark.scenario("D5")
def test_d5_varias_piezas_par_de_comercios():
    datos = [
        _obs("target", "100.00", cantidad=3),
        _obs("bestbuy", "85.00", cantidad=2),
        _obs("gamestop", "95.00", cantidad=1),
    ]
    lista = armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.comercio == "target"
    assert lista.recomendada.total == Decimal("300.00")
    par = lista.par
    assert par is not None
    assert [(o.comercio, n) for o, n in par.partes] == [("bestbuy", 2), ("gamestop", 1)]
    assert par.total == Decimal("265.00") and par.ahorro == Decimal("35.00")
    assert formatear_porcentaje(par.ahorro_pct) == "11.7 %"
    b = next(o for o in lista.otras if o.comercio == "bestbuy")
    assert b.motivo is MotivoOpcion.PIEZAS_INSUFICIENTES and b.texto_motivo == "solo 2 piezas"
    c = next(o for o in lista.otras if o.comercio == "gamestop")
    assert c.texto_motivo == "solo 1 pieza"


@pytest.mark.scenario("D5")
@pytest.mark.parametrize(
    ("precio_b", "se_muestra"),
    [("90.50", True), ("90.65", False)],  # 10% exacto (270 → 10.0%) y 9.9%
)
def test_d5_par_con_ahorro_en_el_limite(precio_b, se_muestra):
    # par = 2 × b + 89.00; sola = 300. b = 90.50 → 270.00 (10% exacto); 90.65 → 270.30 (9.9%).
    datos = [
        _obs("target", "100.00", cantidad=3),
        _obs("bestbuy", precio_b, cantidad=2),
        _obs("gamestop", "89.00", cantidad=1),
    ]
    lista = armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, _cfg())
    assert (lista.par is not None) is se_muestra


def test_par_solo_entre_cadenas_distintas_y_sin_combinar_con_1():
    datos = [
        _obs("target", "100.00", cantidad=3),
        _obs("walmart", "80.00", cantidad=2),
        _obs("walmart", "80.00", cantidad=1, modo="tienda", estado="in_stock",
             tienda="wm-chula-vista"),
    ]  # fmt: skip
    lista = armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, _cfg())
    # Walmart en línea + Walmart Chula Vista ($240) no se junta: es la misma cadena. El par
    # más barato es Walmart (2) + Target (1) = $260.
    assert lista.par is not None and lista.par.total == Decimal("260.00")
    assert {o.cadena for o, _ in lista.par.partes} == {"walmart", "target"}
    datos = [
        _obs("target", "100.00", cantidad=3),
        _obs("bestbuy", "85.00", cantidad=2),
        _obs("gamestop", "95.00", cantidad=1),
    ]
    cfg = _cfg(client_search__combine={"max_retailers": 1, "min_savings_pct": 10})
    assert armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, cfg).par is None


def test_varias_piezas_sin_cantidad_marca_confirmar():
    datos = [_obs("target", "100.00")]
    lista = armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, _cfg())
    rec = lista.recomendada
    assert rec.marcas == (MarcaOpcion.CONFIRMAR_PIEZAS,)
    assert rec.total == Decimal("300.00") and rec.grupo is Grupo.DISPONIBLE


def test_total_del_pedido_con_envio():
    datos = [_obs("target", "100.00", cantidad=5, envio="7.50")]
    lista = armar_opciones(_solicitud(quantity=3), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.total == Decimal("307.50")


# --- Artículos: GTIN contra modelo (DEC-351 5 y 6) -------------------------------------


def test_gtin_valido_contra_modelo():
    assert item_de(UPC).tipo is TipoItem.GTIN
    assert item_de(UPC).clave == "00" + UPC
    assert item_de("045496882885").tipo is TipoItem.MODELO  # dígito verificador inválido
    assert item_de("dcd 771-c2").clave == "DCD771C2"
    assert normalizar_modelo("Dcd-771 C2") == "DCD771C2"
    with pytest.raises(ValueError):
        item_de("  ")


def test_coincide_por_modelo_normalizado():
    datos = [_obs("homedepot", "99.00", gtin=None, modelo="DCD771-C2")]
    lista = armar_opciones(_solicitud(items=["dcd 771 c2"]), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.item == "dcd 771 c2"


def test_un_modelo_con_productos_distintos_pide_confirmar_el_modelo():
    datos = [
        _obs("homedepot", "99.00", gtin=None, modelo="DCD771C2", producto="kit"),
        _obs("walmart", "79.00", gtin=None, modelo="DCD771C2", producto="sola"),
    ]
    lista = armar_opciones(_solicitud(items=["DCD771C2"]), datos, _estados(), AHORA, _cfg())
    assert all(MarcaOpcion.CONFIRMAR_MODELO in o.marcas for o in lista.disponibles)


def test_varios_articulos_en_una_sola_lista():
    datos = [
        _obs("homedepot", "99.00", gtin=None, modelo="DCD771C2"),
        _obs("walmart", "329.00"),
    ]
    lista = armar_opciones(_solicitud(items=["DCD771C2", UPC]), datos, _estados(), AHORA, _cfg())
    assert [o.item for o in lista.disponibles] == ["DCD771C2", UPC]


# --- Entradas inválidas ----------------------------------------------------------------


def test_necesita_la_configuracion_4_y_un_instante_con_desfase():
    from config_v3 import configuracion_v3

    with pytest.raises(ValueError, match='configuración "4"'):
        armar_opciones(_solicitud(), [], _estados(), AHORA, configuracion_v3().contenido)
    with pytest.raises(TypeError):
        armar_opciones(_solicitud(), [], _estados(), AHORA.replace(tzinfo=None), _cfg())
    with pytest.raises(TypeError):
        armar_opciones(_solicitud(), [], {"walmart": "CONSULTADO"}, AHORA, _cfg())


def test_el_dato_no_acepta_float():
    dato = _obs("walmart", "329.00")
    with pytest.raises(TypeError):
        DatoBusqueda(dato.observacion, precio_habitual=329.0)  # type: ignore[arg-type]


def test_con_historial_la_calidad_puede_subir():
    # Con precio habitual de $400 (descuento real 25.25%) y 2 cadenas más: Buena oferta.
    datos = [
        _obs("walmart", "299.00", precio_habitual=Decimal("400.00"), dias_historial=30,
             minimo_registrado=Decimal("280.00")),
        _obs("amazon", "339.99"),
        _obs("target", "345.00"),
    ]  # fmt: skip
    lista = armar_opciones(_solicitud(), datos, _estados(), AHORA, _cfg())
    assert lista.recomendada.calidad is CalidadPrecio.BUENA_OFERTA
    assert lista.recomendada.estado is Condicion.NEW
