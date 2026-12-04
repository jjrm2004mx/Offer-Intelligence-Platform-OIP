"""Pruebas independientes del tester para T35 (DEC-325 a DEC-328).

Escritas sin mirar las aserciones del developer, por comportamiento esperado de ``tasks.md``
(T35) y por los huecos que pide buscar el encargo:

- **DEC-326 por otra vía:** una oferta rechazada al evaluar (su propia evaluación no cabe)
  no entra como referencia en la **reevaluación** de una oportunidad abierta que otra
  observación del mismo archivo dispara (no es su precio de mercado hoy ni una observación
  usada), y la marca vale aunque se consulte a un instante anterior.
- **DEC-327, nada a medias y sin cortar las demás:** con dos oportunidades abiertas del
  mismo producto, la ficha que dispara las reevaluaciones hace que la de B1 (3 unidades) no
  quepa y la otra (1 unidad) sí: la de B1 se omite sin dejar filas, la otra se guarda y
  ningún renglón se rechaza.
- **DEC-328 con variantes:** signo, exponente con signo o cero, espacios y tabuladores,
  mayúsculas, guion bajo y ceros con exponente en los cinco montos dan ``PRECIO INVÁLIDO``
  en CSV; un texto con ``e`` en un campo que no es monto (modelo, título) no se rechaza.
- **CTR-05 coherente:** un CSV con un rechazo al leer (notación científica), un rechazo al
  evaluar y renglones válidos: rechazos en orden del archivo, suma de cargados, rechazados
  y duplicados igual a los renglones, ``rejectedByReason`` igual a los rechazos y el
  reporte guardado igual al devuelto.

Fixtures sintéticos (example.com y los dominios de prueba de ``config/``); ninguna prueba
abre una URL; instante explícito, ids deterministas, dinero con ``Decimal``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

import test_t22_reevaluacion as t22
from config_tienda_prueba import DOMINIO_PRUEBA_2, TIENDA_PRUEBA, TIENDA_PRUEBA_2
from oip.catalogos import Resultado
from oip.dinero import TOPE_MONTO
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import validar
from oip.evaluacion import motor
from oip.evaluacion.canales import costo_compra
from oip.persistencia import tablas
from oip.persistencia.ensamblador import armar_contexto
from oip.persistencia.repositorios import RepositorioMemoria, ValorNoCabe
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
from test_t34_montos_y_envio import _abrir_oportunidad, _ficha_al_tope_t22, _filas

D = Decimal
OBSERVATION = "observation"
RECHAZADA = Resultado.RECHAZADA_VALIDACION.value


def _id_de(repo, datos: dict[str, Any]) -> UUID:
    id_ = repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
    assert id_ is not None
    return id_


def _con_tipo(*renglones: dict[str, Any]) -> bytes:
    return _jsonl(*({"recordType": OBSERVATION, **r} for r in renglones))


def _sin_huerfanas(repo) -> None:
    evaluaciones = {f["id"] for f in _filas(repo, tablas.evaluation)}
    assert {f["evaluation_id"] for f in _filas(repo, tablas.evaluation_channel)} <= evaluaciones


# =========================================================================================
# DEC-326 por otra vía: la reevaluación de una oportunidad abierta no usa a la rechazada
# =========================================================================================


def _sierra_t22(**cambios: Any) -> dict[str, Any]:
    """Una observación de la sierra de T22 (B1), en el formato del archivo, hace 10 min."""
    datos: dict[str, Any] = {
        "retailerCode": TIENDA_PRUEBA,
        "productUrl": "https://example.com/dp/t35-tester-sierra",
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
    }
    datos.update(cambios)
    return datos


def _ficha_sierra_un_dolar() -> dict[str, Any]:
    """Ficha de Amazon de la sierra con el botón de compra hoy a $1.00: cambia el precio de
    venta en Amazon de B1 (dispara su reevaluación, que cabe)."""
    return _sierra_t22(
        amazonListing={
            "buyBoxPrice": "1.00",
            "rankMain": 6000,
            "sellersNew": 5,
            "boughtLastMonth": 200,
        }
    )


def _precio_al_tope(datos: dict[str, Any]) -> str:
    """El precio de ``datos`` con el que su costo de compra queda justo en ``TOPE_MONTO`` con
    la configuración de T22 (búsqueda por centavos, sin float)."""
    bajo, alto = D("1.00"), D("9999999999.99")
    while bajo < alto:
        medio = ((bajo + alto) / 2).quantize(D("0.01"))
        if medio == bajo:
            medio = alto
        prueba = {**datos, "price": {"current": str(medio), "currency": "USD"}}
        total = costo_compra(leer_observacion(prueba), t22.CONFIG.contenido).total
        if total <= TOPE_MONTO:
            if medio == alto:
                return str(medio)
            bajo = medio
        else:
            alto = medio - D("0.01")
    return str(bajo)


def _rechazada_t22() -> dict[str, Any]:
    """Oferta de otra cadena (``tienda-prueba-2``) de la sierra con el costo de compra en el
    tope: cabe al leer (DEC-304) y, con la venta de Amazon a $1.00, su margen no cabe."""
    base = _sierra_t22(
        retailerCode=TIENDA_PRUEBA_2,
        productUrl=f"https://{DOMINIO_PRUEBA_2}/p/t35-tester-tope",
        availability={"state": "in_stock_confirmed", "quantity": 1},
    )
    return {**base, "price": {"current": _precio_al_tope(base), "currency": "USD"}}


def test_premisa_la_rechazada_de_t22_cabe_al_leer():
    datos = _rechazada_t22()
    assert costo_compra(leer_observacion(datos), t22.CONFIG.contenido).total == TOPE_MONTO


@pytest.mark.parametrize("rechazada_primero", [True, False], ids=["rechazada-antes", "despues"])
def test_dec_326_la_reevaluacion_de_b1_no_usa_la_oferta_rechazada(rechazada_primero):
    """B1 abierta. Un archivo trae la ficha a $1.00 (dispara la reevaluación de B1, que cabe)
    y una oferta de otra cadena cuyo propio registro no cabe (se rechaza). La reevaluación de
    B1 se guarda sin la rechazada: no es su precio de mercado hoy ni una observación usada."""
    esc = t22.Escenario()
    anterior = _abrir_oportunidad(esc)
    rechazada, ficha = _rechazada_t22(), _ficha_sierra_un_dolar()
    renglones = [rechazada, ficha] if rechazada_primero else [ficha, rechazada]
    linea = 1 if rechazada_primero else 2

    reporte = cargar(
        "t35-tester.jsonl", _con_tipo(*renglones), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids
    )

    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (1, 1)
    assert salida["rejections"] == [
        {"line": linea, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    id_rechazada = _id_de(esc.repo, rechazada)
    assert esc.repo.leer_evaluacion(id_rechazada).motivo_rechazo == PRECIO_INVALIDO
    # B1 se reevaluó (la ficha cambió su venta en Amazon) y la reevaluación no la usa.
    (id_reev,) = reporte.reevaluaciones
    reevaluacion = esc.repo.leer_evaluacion(id_reev)
    assert reevaluacion.id_evaluacion_anterior == anterior.id
    assert reevaluacion.referencias.precio_venta_amazon == D("1.00")
    assert reevaluacion.referencias.precio_mercado_hoy == D("1.00")  # la ficha, no la rechazada
    assert id_rechazada not in {u.id for u in reevaluacion.observaciones_usadas}
    # La rechazada no es oferta de ninguna evaluación ni la usa ninguna.
    for fila in _filas(esc.repo, tablas.evaluation):
        if fila["result"] == RECHAZADA:
            continue
        registro = esc.repo.leer_evaluacion(fila["id"])
        assert registro.id_observacion_oferta != id_rechazada
        assert id_rechazada not in {u.id for u in registro.observaciones_usadas}
    _sin_huerfanas(esc.repo)
    # Sensibilidad: con la rechazada en el contexto de B1, sí sería una observación usada.
    contexto = armar_contexto(
        esc.repo, anterior.id_observacion_oferta, t22.T1, esc.version, id_evaluacion=UUID(int=35)
    )
    assert id_rechazada not in {o.id for o in contexto.historial}
    con = dataclasses.replace(
        contexto, historial=(*contexto.historial, esc.repo.leer_observacion(id_rechazada))
    )
    assert id_rechazada in {u.id for u in motor.evaluar(con).observaciones_usadas}


def test_dec_326_la_marca_vale_aunque_se_consulte_antes_del_rechazo():
    """La observación marcada no sale en ``observaciones_del_producto`` ni como pendiente,
    aunque el instante de la consulta sea anterior a la carga que la rechazó."""
    esc = t22.Escenario()
    _abrir_oportunidad(esc)
    rechazada = _rechazada_t22()
    cargar(
        "t35-tester.jsonl",
        _con_tipo(rechazada, _ficha_sierra_un_dolar()),
        esc.repo,
        esc.version,
        t22.T1,
        nuevo_id=esc.ids,
    )
    id_rechazada = _id_de(esc.repo, rechazada)
    extraida = dt.datetime.fromisoformat(rechazada["extractedAt"])
    for instante in (extraida, t22.T1, t22.T1 + dt.timedelta(days=30)):
        producto = esc.repo.observaciones_del_producto(t22.PRODUCTO, instante=instante)
        assert id_rechazada not in {o.id for o in producto}
        pendientes = esc.repo.observaciones_sin_evaluacion(instante=instante)
        assert id_rechazada not in {p.id for p in pendientes}
    assert esc.repo.leer_observacion(id_rechazada) is not None  # se queda guardada


# =========================================================================================
# DEC-327: una reevaluación que no cabe se omite sin dejar nada y no corta las demás
# =========================================================================================


def _oferta_un_unidad() -> dict[str, Any]:
    """Oferta de ``tienda-prueba-2`` de la sierra a $20.00, una unidad: con las fichas de B1
    (botón a $1,000,000,000.00) abre su propia oportunidad."""
    return _sierra_t22(
        retailerCode=TIENDA_PRUEBA_2,
        productUrl=f"https://{DOMINIO_PRUEBA_2}/p/t35-tester-20",
        price={"current": "20.00", "currency": "USD"},
        availability={"state": "in_stock_confirmed", "quantity": 1},
        extractedAt=t22._momento(minutos=10).isoformat(),
    )


def test_dec_327_la_reevaluacion_que_no_cabe_se_omite_y_la_otra_se_guarda():
    """Dos oportunidades abiertas del producto: B1 (3 unidades) y la oferta de $20 (1 unidad).
    Una ficha al tope dispara las dos reevaluaciones: la de B1 no cabe y se omite (B1 se queda
    como estaba, sin filas a medias); la de la oferta de $20 cabe y se guarda. La ficha se
    carga y nada se rechaza."""
    esc = t22.Escenario()
    anterior = _abrir_oportunidad(esc)
    oferta = _oferta_un_unidad()
    primera = cargar("o.jsonl", _con_tipo(oferta), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids)
    assert (primera.cargados, primera.rechazados) == (1, 0)
    (id_abierta,) = primera.evaluaciones
    abierta = esc.repo.leer_evaluacion(id_abierta)
    assert abierta.resultado is Resultado.NIVEL_ASIGNADO
    # La oferta de $20 es de otra cadena hoy: cambia el mercado hoy de B1, que se reevalúa.
    (id_b1,) = primera.reevaluaciones
    assert esc.repo.leer_evaluacion(id_b1).id_evaluacion_anterior == anterior.id
    anterior = esc.repo.leer_evaluacion(id_b1)
    abiertas = esc.repo.oportunidades_abiertas(instante=t22.T1, id_producto=t22.PRODUCTO)
    assert {a.id for a in abiertas} == {anterior.id, id_abierta}
    filas_antes = len(_filas(esc.repo, tablas.evaluation))
    canales_antes = len(_filas(esc.repo, tablas.evaluation_channel))

    ficha = {k: v for k, v in _ficha_al_tope_t22().items() if k != "recordType"}
    desbordes: list[str] = []
    original = esc.repo.guardar_evaluacion

    def guardar(registro):
        try:
            return original(registro)
        except ValorNoCabe as error:
            desbordes.append(error.tabla)
            raise

    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(esc.repo, "guardar_evaluacion", guardar)
        segunda = cargar(
            "f.jsonl", _con_tipo(ficha), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids
        )
    assert desbordes == ["evaluation_channel"]  # la reevaluación de B1 se intentó y no cupo

    salida = segunda.a_json()
    assert (salida["loaded"], salida["rejected"], salida["rejections"]) == (1, 0, [])
    assert salida["rejectedByReason"] == {}
    # Solo la reevaluación de la oferta de $20 se guardó; la de B1 se omitió.
    (id_reev,) = segunda.reevaluaciones
    reevaluacion = esc.repo.leer_evaluacion(id_reev)
    assert reevaluacion.id_evaluacion_anterior == id_abierta
    assert reevaluacion.referencias.precio_venta_amazon == D("9999999999.99")
    assert esc.repo.leer_evaluacion(anterior.id) == anterior
    abiertas = esc.repo.oportunidades_abiertas(instante=t22.T1, id_producto=t22.PRODUCTO)
    assert anterior.id in {a.id for a in abiertas}
    # Nada a medias: una fila de evaluation (la reevaluación guardada) y sus canales.
    filas = _filas(esc.repo, tablas.evaluation)
    assert len(filas) == filas_antes + 1
    assert all(f["result"] != RECHAZADA for f in filas)
    assert [f["id"] for f in filas if f["previous_evaluation_id"] == anterior.id] == []
    nuevos = len(_filas(esc.repo, tablas.evaluation_channel)) - canales_antes
    assert nuevos == len(reevaluacion.canales)
    _sin_huerfanas(esc.repo)


# =========================================================================================
# DEC-328: variantes de notación científica en CSV
# =========================================================================================

VARIANTES = ["+5e1", "5e-0", "5e+01", "1E2", "1e-2", "\t5e1", "5_0e0", "0e0", "0E-5"]
CAMPOS = {
    "price.current": ("price", "current"),
    "price.was": ("price", "was"),
    "shipping.toMeCost": ("shipping", "toMeCost"),
    "msrp.value": ("msrp", "value"),
    "amazonListing.buyBoxPrice": ("amazonListing", "buyBoxPrice"),
}


def _con_monto(campo: str, texto: str) -> dict[str, Any]:
    grupo, hoja = CAMPOS[campo]
    datos = _ficha("40.00") if grupo == "amazonListing" else _observacion()
    datos = {**datos, grupo: {**datos.get(grupo, {}), hoja: texto}}
    if grupo == "price":
        datos[grupo].setdefault("currency", "USD")
    return datos


@pytest.mark.parametrize("campo", list(CAMPOS))
@pytest.mark.parametrize("texto", VARIANTES)
def test_dec_328_variantes_de_exponente_en_csv_dan_precio_invalido(campo, texto):
    validacion = validar(_con_monto(campo, texto), CONTENIDO, desde_csv=True)
    assert (validacion.motivo_rechazo, validacion.campo) == (PRECIO_INVALIDO, None)


@pytest.mark.parametrize("campo", ["model", "title"])
@pytest.mark.parametrize("texto", ["5E1", "1e0 Pro"])
def test_dec_328_un_campo_que_no_es_monto_con_exponente_no_se_rechaza(campo, texto):
    validacion = validar({**_observacion(), campo: texto}, CONTENIDO, desde_csv=True)
    assert validacion.motivo_rechazo is None


_ENCABEZADO = (
    "retailerCode,productUrl,title,brand,model,category,gtin,taxLocation,price.current,"
    "price.was,seller,availability.state,purchaseMode,extractedAt,blocked,"
    "amazonListing.buyBoxPrice\n"
)
#: Con ``chula_vista`` (8.75%), el costo de compra queda justo en el tope (caso de T34).
_AL_TOPE = "9195402298.84"
_GTIN = "036000291452"


def _csv(n: int, *, tienda=TIENDA_PRUEBA, url=None, actual="50.00", antes="", boton=""):
    url = url or f"https://example.com/p/t35-tester-{n}"
    return (
        f"{tienda},{url},Taladro de prueba,MarcaT,T-35,tools,{_GTIN},chula_vista,{actual},"
        f"{antes},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,{boton}\n"
    )


def test_ctr_05_reporte_coherente_con_rechazos_al_leer_y_al_evaluar():
    """CSV de 6 renglones: 1 válido, 2 al tope (se rechaza al evaluar), 3 con ``5e1`` (al
    leer), 4 la ficha de $1.00, 5 duplicado del 1, 6 válido con ``price.was`` normal."""
    repo = RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    renglones = [
        _csv(1),
        _csv(2, tienda=TIENDA_PRUEBA_2, url=f"https://{DOMINIO_PRUEBA_2}/p/t35", actual=_AL_TOPE),
        _csv(3, actual="5e1"),
        _csv(4, url="https://example.com/dp/t35-tester", actual="40.00", boton="1.00"),
        _csv(1),
        _csv(6, actual="60.00", antes="80.00"),
    ]
    contenido = (_ENCABEZADO + "".join(renglones)).encode()

    reporte = cargar("observation__t35.csv", contenido, repo, version, INSTANTE, nuevo_id=Ids())

    salida = reporte.a_json()
    assert salida["loaded"] + salida["rejected"] + salida["duplicates"] == len(renglones)
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (3, 2, 1)
    # Renglón de archivo = renglón de datos + 1 (encabezado), en orden del archivo.
    assert salida["rejections"] == [
        {"line": 3, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
        {"line": 4, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO},
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 2}
    assert "5e1" not in str(salida) and _AL_TOPE not in str(salida)
    guardada = repo.leer_carga(reporte.id_carga)
    assert (guardada.reporte.cargados, guardada.reporte.rechazados) == (3, 2)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 2}
    assert [(r.renglon, r.motivo, r.campo) for r in guardada.rechazos] == [
        (3, PRECIO_INVALIDO, None),
        (4, PRECIO_INVALIDO, None),
    ]
    # Dos ofertas evaluadas (la ficha no se evalúa) y una RECHAZADA_VALIDACION por rechazo.
    assert len(reporte.evaluaciones) == 2
    rechazadas = [f for f in _filas(repo, tablas.evaluation) if f["result"] == RECHAZADA]
    assert sorted(f["line_number"] for f in rechazadas) == [3, 4]
    _sin_huerfanas(repo)


@pytest.mark.parametrize("cantidad", [None, 3], ids=["sin-cantidad", "tres"])
def test_t34_2_literal_la_oferta_de_20_cuya_propia_evaluacion_no_cabe(cantidad):
    """La reproducción de T34-2 tal como la cita tasks.md (sin fijar la cantidad de la oferta
    de $20): con 3 unidades (o sin cantidad), la ganancia total de la propia oferta con la
    ficha al tope no cabe y **ese** renglón se rechaza (DEC-326); la ficha se carga, la
    reevaluación de B1 no se guarda (DEC-327) y ninguna evaluación guardada usa la oferta."""
    esc = t22.Escenario()
    anterior = _abrir_oportunidad(esc)
    oferta = _sierra_t22(
        retailerCode=TIENDA_PRUEBA_2,
        productUrl=f"https://{DOMINIO_PRUEBA_2}/p/t35-tester-literal",
        price={"current": "20.00", "currency": "USD"},
        availability={"state": "in_stock_confirmed"}
        if cantidad is None
        else {"state": "in_stock_confirmed", "quantity": cantidad},
    )
    ficha = {k: v for k, v in _ficha_al_tope_t22().items() if k != "recordType"}

    reporte = cargar(
        "t34-2.jsonl", _con_tipo(oferta, ficha), esc.repo, esc.version, t22.T1, nuevo_id=esc.ids
    )

    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (1, 1)
    assert salida["rejections"] == [
        {"line": 1, "recordType": OBSERVATION, "reason": PRECIO_INVALIDO}
    ]
    assert (reporte.evaluaciones, reporte.reevaluaciones) == ((), ())
    id_oferta = _id_de(esc.repo, oferta)
    assert esc.repo.leer_evaluacion(id_oferta).motivo_rechazo == PRECIO_INVALIDO
    id_ficha = _id_de(esc.repo, ficha)
    assert esc.repo.leer_evaluacion(id_ficha) is None  # la ficha no queda rechazada
    assert esc.repo.leer_evaluacion(anterior.id) == anterior
    filas = _filas(esc.repo, tablas.evaluation)
    assert sorted(f["result"] for f in filas) == ["NIVEL_ASIGNADO", RECHAZADA]
    assert all(f["previous_evaluation_id"] is None for f in filas)
    _sin_huerfanas(esc.repo)
