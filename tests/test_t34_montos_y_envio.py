"""Pruebas de T34: montos de la evaluación que no caben y envío negativo (DEC-317, DEC-318).

Una prueba (o un grupo parametrizado) por comportamiento esperado de ``tasks.md`` (T34):

- DEC-317: una oferta de ``tienda-prueba`` con ``price.current = 9195402298.84`` y
  ``taxLocation = chula_vista`` (costo de compra justo en el tope, 9 999 999 999.99) más una
  ficha de Amazon con el mismo ``gtin`` y ``buyBoxPrice = 1.00`` dan un margen neto que no
  cabe en ``numeric(12,2)``: rechazo controlado del renglón de la oferta (``PRECIO
  INVÁLIDO``, sin campo, como DEC-304) y la carga deja su reporte CTR-05, por JSON Lines y
  por CSV. Cuando el desborde aparece al reevaluar (``evaluation_channel.total_profit`` de
  una oportunidad abierta), la reevaluación no se guarda y, desde DEC-327 (T35), el renglón
  que la disparó se carga (T34 lo rechazaba). Nada queda a medias: sin filas de ``evaluation`` ni de
  ``evaluation_channel`` del registro que no cupo, y lo de los demás renglones se conserva.
- DEC-318: ``shipping.toMeCost = -1.230`` da ``PRECIO INVÁLIDO`` en ``validar`` y en
  ``cargar`` (JSON Lines y CSV); ``0`` se acepta.

Sin escenarios propios: B34 (a), (b) y (c) siguen en sus pruebas. Fixtures sintéticos (URL de
example.com); ninguna prueba abre una URL; el instante es explícito y los ids deterministas.
Las pruebas ``integracion`` corren contra PostgreSQL y se saltan sin
``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select

import test_t22_reevaluacion as t22
from config_tienda_prueba import TIENDA_PRUEBA
from oip.catalogos import Resultado
from oip.dinero import TOPE_MONTO, cabe_en_monto
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import validar
from oip.evaluacion.canales import costo_compra
from oip.persistencia import tablas
from oip.persistencia.ensamblador import evaluar_carga, reevaluar_carga
from oip.persistencia.repositorios import (
    ErrorDeIntegridad,
    RechazoCarga,
    RegistroRechazo,
    RepositorioMemoria,
    RepositorioPostgres,
    ValorNoCabe,
)
from oip.persistencia.repositorios._columnas import _numeric
from test_t22_tester import repo_postgres  # noqa: F401  (fixture de PostgreSQL)
from test_t28_entradas_y_cadena import (
    CONFIG,
    CONFIG_EN,
    CONTENIDO,
    INSTANTE,
    PRECIO_INVALIDO,
    Ids,
    _ficha,
    _jsonl,
    _observacion,
)

D = Decimal
OBSERVATION = "observation"
#: GTIN sintético con dígito verificador válido (UPC-A).
GTIN = "036000291452"
#: Precio que, con la tasa de ``chula_vista``, da un costo de compra justo en el tope.
PRECIO_AL_TOPE = "9195402298.84"


def _cargar(repo, nombre: str, contenido: bytes, ids: Ids | None = None, instante=INSTANTE):
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    return cargar(nombre, contenido, repo, version, instante, nuevo_id=ids or Ids())


def _id_de(repo, datos: dict[str, Any]) -> UUID:
    id_ = repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
    assert id_ is not None
    return id_


def _filas(repo, tabla) -> list[dict[str, Any]]:
    """Las filas guardadas de ``tabla`` en cualquiera de los dos repositorios."""
    if isinstance(repo, RepositorioPostgres):
        with repo._motor.connect() as conexion:
            return [dict(f._mapping) for f in conexion.execute(select(*tabla.columns))]
    return [dict(f) for f in repo._t(tabla).filas]


def _sin_huerfanas(repo) -> None:
    """Cada fila de ``evaluation_channel`` es de una evaluación guardada."""
    evaluaciones = {f["id"] for f in _filas(repo, tablas.evaluation)}
    assert {f["evaluation_id"] for f in _filas(repo, tablas.evaluation_channel)} <= evaluaciones


def _evaluaciones_de(repo, id_observacion: UUID) -> list[dict[str, Any]]:
    return [
        f for f in _filas(repo, tablas.evaluation) if f["offer_observation_id"] == id_observacion
    ]


# =========================================================================================
# DEC-318: envío negativo
# =========================================================================================


def _con_envio(texto: str, **cambios: Any) -> dict[str, Any]:
    return _observacion(shipping={"toMeCost": texto}, **cambios)


@pytest.mark.parametrize("texto", ["-1.230", "-1.23", "-0.01", "-10"])
def test_dec_318_envio_negativo_da_precio_invalido_en_validar(texto):
    validacion = validar(_con_envio(texto), CONTENIDO)
    assert (validacion.motivo_rechazo, validacion.campo) == (PRECIO_INVALIDO, None)
    assert validacion.observacion is None


@pytest.mark.parametrize("texto", ["0", "0.00", "0.000", "-0.00", "4.50"])
def test_dec_318_envio_cero_o_positivo_sigue_siendo_valido(texto):
    validacion = validar(_con_envio(texto), CONTENIDO)
    assert validacion.motivo_rechazo is None
    assert validacion.observacion.shipping.to_me_cost == D(texto)


def test_dec_318_envio_negativo_en_una_ficha_de_amazon():
    """La regla es del paso 1 y vale para cualquier observación, también una ficha."""
    validacion = validar(_ficha("119.00", shipping={"toMeCost": "-1.230"}), CONTENIDO)
    assert validacion.motivo_rechazo == PRECIO_INVALIDO


def test_dec_318_el_orden_de_los_motivos_no_cambia():
    """design.md §6: un monto con más de 2 decimales es un campo faltante (antes que el
    precio), y ``PRECIO INVÁLIDO`` va antes que el dominio."""
    mas_decimales = validar(_con_envio("-1.235"), CONTENIDO)
    assert mas_decimales.motivo_rechazo == "CAMPO OBLIGATORIO FALTANTE (shipping.toMeCost)"
    con_dominio = validar(_con_envio("-1.230", productUrl="https://otro.invalid/p/1"), CONTENIDO)
    assert con_dominio.motivo_rechazo == PRECIO_INVALIDO


def _afirmar_envio_negativo(repo, reporte, renglon: int, cargados: int) -> None:
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (cargados, 1)
    assert salida["rejections"] == [
        {"line": renglon, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 1}
    assert "1.23" not in json.dumps(salida)  # el motivo no lleva el valor (R-20)
    guardada = repo.leer_carga(reporte.id_carga)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 1}
    # DEC-250: el renglón rechazado deja su RECHAZADA_VALIDACION y no se guarda.
    (registro,) = [
        r
        for r in (repo.leer_evaluacion(f["id"]) for f in _filas(repo, tablas.evaluation))
        if isinstance(r, RegistroRechazo)
    ]
    assert (registro.renglon, registro.motivo_rechazo) == (renglon, PRECIO_INVALIDO)
    assert repo.buscar_publicacion(TIENDA_PRUEBA, "https://example.com/p/negativo", None) is None


def test_dec_318_envio_negativo_se_rechaza_al_cargar_por_json_lines():
    repo = RepositorioMemoria()
    renglones = [
        _con_envio("0", productUrl="https://example.com/p/cero"),
        _con_envio("-1.230", productUrl="https://example.com/p/negativo"),
    ]
    reporte = _cargar(
        repo, "o.jsonl", _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    )
    _afirmar_envio_negativo(repo, reporte, 2, 1)
    # El envío en cero se acepta y no cambia el costo de compra.
    leida = repo.leer_observacion(_id_de(repo, renglones[0])).observacion
    assert leida.shipping.to_me_cost == 0
    sin_envio = leer_observacion(_observacion())
    assert costo_compra(leida, CONTENIDO).total == costo_compra(sin_envio, CONTENIDO).total
    assert len(reporte.evaluaciones) == 1


def test_dec_318_envio_negativo_se_rechaza_al_cargar_por_csv():
    repo = RepositorioMemoria()
    texto = (
        "retailerCode,productUrl,title,category,price.current,shipping.toMeCost,seller,"
        "availability.state,purchaseMode,extractedAt,blocked\n"
        f"{TIENDA_PRUEBA},https://example.com/p/cero,Taladro de prueba,tools,50.00,0,"
        "comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false\n"
        f"{TIENDA_PRUEBA},https://example.com/p/negativo,Taladro de prueba,tools,50.00,-1.230,"
        "comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false\n"
    )
    reporte = _cargar(repo, "observation__t34.csv", texto.encode())
    _afirmar_envio_negativo(repo, reporte, 3, 1)  # el renglón 1 es el encabezado


# =========================================================================================
# DEC-317: un registro de la evaluación que no cabe en la base
# =========================================================================================


def _oferta_al_tope(**cambios: Any) -> dict[str, Any]:
    return _observacion(
        price={"current": PRECIO_AL_TOPE, "currency": "USD"},
        taxLocation="chula_vista",
        gtin=GTIN,
        productUrl="https://example.com/p/al-tope",
        **cambios,
    )


def _ficha_de_un_dolar(**cambios: Any) -> dict[str, Any]:
    return _ficha("1.00", gtin=GTIN, productUrl="https://example.com/dp/t34", **cambios)


def test_dec_317_la_premisa_el_costo_cabe_pero_el_margen_no():
    """El costo de compra cabe (no lo rechaza DEC-304), pero el margen neto en Amazon,
    venta de $1.00 menos el costo y las comisiones, pasa de -tope."""
    oferta = leer_observacion(_oferta_al_tope())
    costo = costo_compra(oferta, CONTENIDO).total
    assert costo == TOPE_MONTO and cabe_en_monto(costo)
    # Con un costo de venta mayor que la venta de $1.00, el margen pasa de -tope (el valor
    # real lo fija test_dec_317_sin_al_no_caber_el_error_sigue_subiendo: net_margin).
    assert not cabe_en_monto(D("1.00") - costo - D("1.01"))


def _afirmar_desborde(repo, reporte, renglon: int, cargados: int, id_oferta: UUID) -> None:
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (cargados, 1, 0)
    assert salida["rejections"] == [
        {"line": renglon, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 1}
    assert "9195402298" not in json.dumps(salida)  # el motivo no lleva el valor (R-20)
    # TAB-02: el reporte guardado dice lo mismo que el devuelto.
    guardada = repo.leer_carga(reporte.id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (cargados, 1)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 1}
    assert [(r.renglon, r.motivo, r.campo) for r in guardada.rechazos] == [
        (renglon, PRECIO_INVALIDO, None)
    ]
    # Nada a medias: la oferta no tiene evaluación ni canales huérfanos; su renglón deja su
    # RECHAZADA_VALIDACION (DEC-250), ligado al rechazo.
    assert _evaluaciones_de(repo, id_oferta) == []
    _sin_huerfanas(repo)
    rechazadas = [
        f for f in _filas(repo, tablas.evaluation) if f["result"] == "RECHAZADA_VALIDACION"
    ]
    assert [(f["load_run_id"], f["line_number"]) for f in rechazadas] == [
        (reporte.id_carga, renglon)
    ]
    assert rechazadas[0]["rejection_reason"] == PRECIO_INVALIDO


def test_dec_317_desborde_al_evaluar_da_rechazo_controlado_por_json_lines():
    repo = RepositorioMemoria()
    otra = _observacion(productUrl="https://example.com/p/otra", brand="MarcaO", model="O-1")
    renglones = [otra, _oferta_al_tope(), _ficha_de_un_dolar()]
    contenido = _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    reporte = _cargar(repo, "ofertas.jsonl", contenido)  # no levanta ValueError
    _afirmar_desborde(repo, reporte, 2, 2, _id_de(repo, renglones[1]))
    # Lo de los otros renglones se conserva: la ficha guardada y la otra oferta evaluada.
    (evaluacion,) = reporte.evaluaciones
    assert repo.leer_evaluacion(evaluacion).id_observacion_oferta == _id_de(repo, otra)
    assert repo.leer_observacion(_id_de(repo, renglones[2])) is not None
    # La observación del renglón rechazado se queda guardada, sin evaluación. DEC-326 (T35)
    # cambia lo que fijaba T34: queda marcada como rechazada y ya no es pendiente de DEC-284.
    assert repo.leer_observacion(_id_de(repo, renglones[1])) is not None
    pendientes = repo.observaciones_sin_evaluacion(instante=INSTANTE)
    assert _id_de(repo, renglones[1]) not in {p.id for p in pendientes}


def test_dec_317_desborde_al_evaluar_por_csv():
    repo = RepositorioMemoria()
    texto = (
        "retailerCode,productUrl,title,brand,model,gtin,category,price.current,seller,"
        "availability.state,purchaseMode,extractedAt,blocked,taxLocation,"
        "amazonListing.buyBoxPrice\n"
        f"{TIENDA_PRUEBA},https://example.com/p/al-tope,Taladro de prueba,MarcaT,T-28,{GTIN},"
        f"tools,{PRECIO_AL_TOPE},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,"
        "false,chula_vista,\n"
        f"{TIENDA_PRUEBA},https://example.com/dp/t34,Taladro de prueba,MarcaT,T-28,{GTIN},"
        "tools,50.00,comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,,1.00\n"
    )
    reporte = _cargar(repo, "observation__t34.csv", texto.encode())
    _afirmar_desborde(repo, reporte, 2, 1, _id_de(repo, _oferta_al_tope()))
    assert reporte.evaluaciones == ()


def test_dec_317_la_ficha_antes_que_la_oferta_da_lo_mismo():
    """El orden del archivo no importa: la evaluación corre al final de la carga."""
    repo = RepositorioMemoria()
    renglones = [_ficha_de_un_dolar(), _oferta_al_tope()]
    reporte = _cargar(
        repo, "o.jsonl", _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    )
    _afirmar_desborde(repo, reporte, 2, 1, _id_de(repo, renglones[1]))


def test_dec_317_la_carga_siguiente_no_se_cae_con_la_pendiente():
    """La observación del renglón rechazado se queda guardada, sin evaluación. Volver a cargar
    el archivo no la reporta otra vez (es un duplicado y no es un renglón nuevo) ni se cae.

    DEC-326 (T35) cambia lo que fijaba T34: la observación queda marcada como rechazada y ya
    no es pendiente de DEC-284, así que una carga posterior que haría caber su registro (otra
    ficha con el botón de hoy más alto) **no** la evalúa. Antes: la tercera carga la evaluaba
    por la reevaluación, con su costo de compra en el tope."""
    repo = RepositorioMemoria()
    ids = Ids()
    renglones = [_oferta_al_tope(), _ficha_de_un_dolar()]
    contenido = _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    _cargar(repo, "o.jsonl", contenido, ids)
    id_oferta = _id_de(repo, renglones[0])

    otra = _cargar(repo, "o.jsonl", contenido, ids)
    assert (otra.cargados, otra.rechazados, otra.duplicados) == (0, 0, 2)
    assert otra.a_json()["rejections"] == [] and otra.reevaluaciones == ()
    assert id_oferta not in {p.id for p in repo.observaciones_sin_evaluacion(instante=INSTANTE)}
    _sin_huerfanas(repo)

    ficha_alta = _ficha(
        "9999999999.99",
        gtin=GTIN,
        productUrl="https://example.com/dp/t34-b",
        extractedAt="2026-11-18T09:00:00-08:00",
    )
    tercera = _cargar(repo, "f.jsonl", _jsonl({"recordType": OBSERVATION, **ficha_alta}), ids)
    assert (tercera.cargados, tercera.rechazados) == (1, 0)
    assert tercera.evaluaciones == () and tercera.reevaluaciones == ()
    assert _evaluaciones_de(repo, id_oferta) == []


def _abrir_oportunidad(esc: t22.Escenario):
    """B1 de T22 con el botón de compra en $1,000,000,000.00 los 7 días que terminan hoy:
    oportunidad abierta (Amazon, 3 unidades) cuya ganancia total cabe."""
    hoy = {"rankMain": 6000, "sellersNew": 5, "boughtLastMonth": 200}
    boton = "1000000000.00"
    fichas = [esc.ficha(t22._SIERRA, boton, t22._momento(horas_antes=2), **hoy)]
    fichas += [
        esc.ficha(t22._SIERRA, boton, t22._momento(-d), rankMain=6000, sellersNew=5)
        for d in range(1, 7)
    ]
    anterior = esc.abrir(t22._oferta_b1(esc), [], fichas)
    assert anterior.resultado is Resultado.NIVEL_ASIGNADO
    return anterior


def _ficha_al_tope_t22() -> dict[str, Any]:
    """La ficha nueva (hace 10 min respecto de T1): el botón de compra en el tope cambia el
    precio de venta en Amazon de B1 y su ganancia total (3 unidades) ya no cabe."""
    return {
        "recordType": OBSERVATION,
        "retailerCode": TIENDA_PRUEBA,
        "productUrl": "https://example.com/dp/t34-sierra",
        "category": "tools",
        "price": {"current": "999.00", "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": t22._momento(minutos=20).isoformat(),
        "blocked": False,
        **t22._SIERRA,
        "gtin": t22._GTIN_SIERRA,
        "amazonListing": {
            "buyBoxPrice": "9999999999.99",
            "rankMain": 6000,
            "sellersNew": 5,
            "boughtLastMonth": 200,
        },
    }


def _otra_t22() -> dict[str, Any]:
    datos = {k: v for k, v in _ficha_al_tope_t22().items() if k not in ("amazonListing", "gtin")}
    return {
        **datos,
        "productUrl": "https://example.com/p/t34-otra",
        "price": {"current": "10.00", "currency": "USD"},
        "brand": "MarcaZ",
        "model": "Z-1",
    }


def _afirmar_desborde_al_reevaluar(esc: t22.Escenario, anterior) -> None:
    """DEC-327 (T35) cambia lo que fijaba T34: la reevaluación de B1 que no cabe no se guarda,
    B1 se queda como estaba y el renglón de la ficha que la disparó **se carga** (antes: se
    rechazaba con ``PRECIO INVÁLIDO``, ``loaded`` 1 y ``rejected`` 1)."""
    renglones = [_ficha_al_tope_t22(), _otra_t22()]
    reporte = cargar(
        "fichas.jsonl", _jsonl(*renglones), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids
    )  # no levanta ValueError
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (2, 0)
    assert salida["rejections"] == [] and salida["rejectedByReason"] == {}
    guardada = esc.repo.leer_carga(reporte.id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (2, 0)
    assert guardada.reporte.rechazados_por_motivo == {} and guardada.rechazos == ()
    # La reevaluación que no cupo no se guardó: B1 sigue abierta con su evaluación anterior,
    # sin canales huérfanos ni RECHAZADA_VALIDACION; la otra oferta del archivo sí se evaluó.
    assert reporte.reevaluaciones == ()
    abiertas = esc.repo.oportunidades_abiertas(instante=t22.T1, id_producto=t22.PRODUCTO)
    assert [a.id for a in abiertas] == [anterior.id]
    evaluaciones = _filas(esc.repo, tablas.evaluation)
    assert all(f["previous_evaluation_id"] is None for f in evaluaciones)
    assert all(f["result"] != "RECHAZADA_VALIDACION" for f in evaluaciones)
    _sin_huerfanas(esc.repo)
    (evaluacion,) = reporte.evaluaciones
    assert esc.repo.leer_evaluacion(evaluacion).id_observacion_oferta == _id_de(
        esc.repo, _otra_t22()
    )


def test_dec_327_desborde_al_reevaluar_no_rechaza_el_renglon():
    """Antes ``test_dec_317_desborde_al_reevaluar_da_rechazo_controlado`` (T34); DEC-327."""
    esc = t22.Escenario()
    _afirmar_desborde_al_reevaluar(esc, _abrir_oportunidad(esc))


def test_dec_317_sin_al_no_caber_el_error_sigue_subiendo(monkeypatch):
    """Quien llama al ensamblador sin ``al_no_caber`` ve el error como antes (T21, T22).

    DEC-326 (T35): una observación rechazada al evaluar ya no es pendiente, así que la
    pendiente de esta prueba se arma como la deja una carga cuya evaluación falló a la mitad
    (DEC-284): guardada por ``cargar`` sin evaluar (antes se guardaba con la evaluación de
    ``cargar``, que la rechazaba y la dejaba pendiente). Las aserciones no cambian."""
    import oip.entradas.cargador as cargador

    repo = RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    renglones = [_oferta_al_tope(), _ficha_de_un_dolar()]
    with monkeypatch.context() as parche:
        parche.setattr(cargador, "evaluar_carga", lambda *a, **k: ())
        parche.setattr(cargador, "reevaluar_carga", lambda *a, **k: ())
        _cargar(repo, "o.jsonl", _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones)))
    id_oferta = _id_de(repo, renglones[0])
    assert id_oferta in {p.id for p in repo.observaciones_sin_evaluacion(instante=INSTANTE)}
    with pytest.raises(ValorNoCabe) as error:
        evaluar_carga(repo, [id_oferta], INSTANTE, version, nuevo_id=Ids())
    assert isinstance(error.value, ValueError)
    assert str(error.value) == "evaluation_channel.net_margin: no cabe en numeric(12,2)"
    assert (error.value.tabla, error.value.columna) == ("evaluation_channel", "net_margin")
    with pytest.raises(ValorNoCabe):
        reevaluar_carga(repo, [], INSTANTE, version, nuevo_id=Ids())
    # Con al_no_caber, se avisa con el id de la oferta y no se guarda nada.
    avisos: list[UUID] = []
    assert evaluar_carga(repo, [id_oferta], INSTANTE, version, al_no_caber=avisos.append) == ()
    assert reevaluar_carga(repo, [], INSTANTE, version, al_no_caber=avisos.append) == ()
    assert avisos == [id_oferta, id_oferta]
    assert _evaluaciones_de(repo, id_oferta) == []
    _sin_huerfanas(repo)


@pytest.mark.parametrize(
    ("ruta", "tipo", "valor"),
    [
        ("evaluation_channel.net_margin", tablas.MONTO, D("-10000000000.00")),
        ("evaluation.purchase_cost", tablas.MONTO, TOPE_MONTO + D("0.01")),
    ],
)
def test_valor_no_cabe_lleva_la_tabla_y_la_columna_sin_el_valor(ruta, tipo, valor):
    with pytest.raises(ValorNoCabe) as error:
        _numeric(valor, tipo, ruta)
    assert f"{error.value.tabla}.{error.value.columna}" == ruta
    assert str(error.value) == f"{ruta}: no cabe en numeric(12,2)"
    assert "10000000000" not in str(error.value) and "9999999999" not in str(error.value)


# --- rechazar_al_evaluar (CMP-20) ---------------------------------------------------------


def _carga_terminada(repo) -> tuple[Any, UUID, UUID]:
    """Una carga terminada con dos observaciones cargadas (renglones 1 y 2)."""
    renglones = [_observacion(), _observacion(productUrl="https://example.com/p/2")]
    reporte = _cargar(
        repo, "o.jsonl", _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    )
    version = repo.version_configuracion(
        repo.leer_carga(reporte.id_carga).carga.id_version_configuracion
    )
    return version, reporte.id_carga, UUID(int=0x34_0000)


def _registro(version, id_carga: UUID, renglon: int, id_: UUID) -> RegistroRechazo:
    return RegistroRechazo(
        id=id_,
        evaluado_en=INSTANTE,
        id_version_configuracion=version.id,
        versiones_rn=CONTENIDO.general.rn_versions,
        motivo_rechazo=PRECIO_INVALIDO,
        id_carga=id_carga,
        renglon=renglon,
    )


def _contrato_rechazar_al_evaluar(repo) -> None:
    version, id_carga, id_registro = _carga_terminada(repo)
    rechazo = RechazoCarga(id_carga, 2, PRECIO_INVALIDO, None, None)
    repo.rechazar_al_evaluar(rechazo, _registro(version, id_carga, 2, id_registro))
    guardada = repo.leer_carga(id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (1, 1)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 1}
    assert [(r.renglon, r.motivo) for r in guardada.rechazos] == [(2, PRECIO_INVALIDO)]
    assert isinstance(repo.leer_evaluacion(id_registro), RegistroRechazo)
    # O todo o nada: el mismo renglón otra vez viola la clave y no corrige el reporte.
    with pytest.raises(ErrorDeIntegridad):
        repo.rechazar_al_evaluar(rechazo, _registro(version, id_carga, 2, UUID(int=0x34_0001)))
    otra = repo.leer_carga(id_carga)
    assert (otra.reporte.cargados, otra.reporte.rechazados) == (1, 1)
    assert repo.leer_evaluacion(UUID(int=0x34_0001)) is None
    # Un registro de otro renglón no se acepta.
    with pytest.raises(ValueError, match="misma carga y renglón"):
        repo.rechazar_al_evaluar(
            RechazoCarga(id_carga, 1, PRECIO_INVALIDO, None, None),
            _registro(version, id_carga, 2, UUID(int=0x34_0002)),
        )
    assert repo.leer_carga(id_carga).reporte.cargados == 1


def test_rechazar_al_evaluar_corrige_el_reporte_en_una_transaccion():
    _contrato_rechazar_al_evaluar(RepositorioMemoria())


def test_rechazar_al_evaluar_exige_una_carga_terminada_con_un_cargado():
    from oip.persistencia.repositorios import Carga

    repo = RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    id_carga = UUID(int=0x34_1000)
    repo.iniciar_carga(
        Carga(
            id=id_carga,
            archivo="o.jsonl",
            sha256_archivo="0" * 64,
            formato="jsonl",
            iniciada_en=INSTANTE,
            id_version_configuracion=version.id,
        )
    )
    rechazo = RechazoCarga(id_carga, 1, PRECIO_INVALIDO, None, None)
    with pytest.raises(ValueError, match="no ha terminado"):
        repo.rechazar_al_evaluar(rechazo)
    with pytest.raises(ValueError, match="no existe"):
        repo.rechazar_al_evaluar(RechazoCarga(UUID(int=0x34_1001), 1, PRECIO_INVALIDO, None, None))
    assert repo.leer_carga(id_carga).rechazos == ()


# =========================================================================================
# Integración contra PostgreSQL (DEC-233)
# =========================================================================================


@pytest.mark.integracion
def test_dec_317_y_318_contra_postgres(repo_postgres):  # noqa: F811
    """Desborde al evaluar y envío negativo contra PostgreSQL: el mismo reporte, sin filas a
    medias en ``evaluation`` ni ``evaluation_channel``."""
    otra = _observacion(productUrl="https://example.com/p/otra", brand="MarcaO", model="O-1")
    renglones = [
        otra,
        _oferta_al_tope(),
        _ficha_de_un_dolar(),
        _con_envio("0", productUrl="https://example.com/p/cero", brand="MarcaC", model="C-1"),
        _con_envio("-1.230", productUrl="https://example.com/p/negativo"),
    ]
    contenido = _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))
    reporte = _cargar(repo_postgres, "ofertas.jsonl", contenido)
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (3, 2)
    assert salida["rejections"] == [
        {"line": 2, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
        {"line": 5, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
    ]
    guardada = repo_postgres.leer_carga(reporte.id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (3, 2)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 2}
    assert [r.renglon for r in guardada.rechazos] == [2, 5]
    assert _evaluaciones_de(repo_postgres, _id_de(repo_postgres, renglones[1])) == []
    _sin_huerfanas(repo_postgres)
    assert len(reporte.evaluaciones) == 2  # la otra oferta y la del envío en cero
    leida = repo_postgres.leer_observacion(_id_de(repo_postgres, renglones[3])).observacion
    assert str(leida.shipping.to_me_cost) == "0.00"


@pytest.mark.integracion
def test_dec_317_desborde_al_reevaluar_contra_postgres(repo_postgres):  # noqa: F811
    esc = t22.Escenario(repo=repo_postgres)
    _afirmar_desborde_al_reevaluar(esc, _abrir_oportunidad(esc))


@pytest.mark.integracion
def test_rechazar_al_evaluar_contra_postgres(repo_postgres):  # noqa: F811
    _contrato_rechazar_al_evaluar(repo_postgres)
