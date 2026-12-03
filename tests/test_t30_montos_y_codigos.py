"""Pruebas de T30: montos y códigos del reporte de carga (DEC-303, DEC-304).

Una prueba (o un grupo parametrizado) por punto, como pide ``tasks.md`` (T30):

- DEC-304 (ceros finales): ``1.230`` y ``10.000`` pasan ``validar`` y ``cargar``, por JSON
  Lines y por CSV; el repositorio (CMP-20) los guarda como ``1.23`` y ``10.00``, igual que
  los lee ``validar`` (DEC-257). Un decimal de más que no es cero sigue sin redondearse.
- DEC-304 (desborde): ``price.current = 9999999999.99`` con impuesto da un costo de compra
  que no cabe en ``numeric(12,2)``: rechazo controlado del renglón (``PRECIO INVÁLIDO``,
  como DEC-274) y la carga deja su reporte CTR-05.
- DEC-303: ``taxLocation`` y ``citiesToRegister`` se exponen solo si son un código válido
  (``^[a-z0-9]+([_-][a-z0-9]+)*$``, a lo más 64 caracteres); si no, el aviso dice el
  renglón sin el código.

Sin escenarios propios: B34 (a), (b) y (c) siguen en sus pruebas. Fixtures sintéticos (URL de
example.com); ninguna prueba abre una URL; el instante es explícito y los ids deterministas.
Las pruebas ``integracion`` corren contra PostgreSQL y se saltan sin
``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

import test_t08b_cargador as t08b
from config_tienda_prueba import TIENDA_PRUEBA
from oip.dinero import TOPE_MONTO, cabe_en_monto
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.entradas.validacion import validar
from oip.evaluacion.canales import costo_compra
from oip.persistencia import tablas
from oip.persistencia.repositorios import RepositorioMemoria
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
CIUDAD_NO_CONFIGURADA = "CIUDAD NO CONFIGURADA"


def _cargar(repo, nombre: str, contenido: bytes):
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    return cargar(nombre, contenido, repo, version, INSTANTE, nuevo_id=Ids())


def _leida(repo, datos: dict[str, Any]):
    """La observación guardada de ``datos``, como la devuelve el repositorio."""
    id_ = repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
    assert id_ is not None
    return repo.leer_observacion(id_).observacion


# =========================================================================================
# DEC-304: ceros finales
# =========================================================================================

#: Montos con ceros finales de más y su lectura (``validar`` compara el valor, DEC-257).
_CEROS = [("1.230", D("1.23")), ("10.000", D("10.00"))]


def _con_montos(texto: str) -> dict[str, Any]:
    return _observacion(
        price={"current": texto, "was": texto, "currency": "USD"},
        shipping={"toMeCost": texto},
        msrp={"value": texto, "source": "fabricante", "date": "2026-11-01"},
    )


@pytest.mark.parametrize(("texto", "valor"), _CEROS)
def test_dec_304_ceros_finales_pasan_validar(texto, valor):
    for datos in (_con_montos(texto), _ficha(texto)):
        validacion = validar(datos, CONTENIDO)
        assert validacion.motivo_rechazo is None, datos
    observacion = validar(_con_montos(texto), CONTENIDO).observacion
    assert observacion.price.current == valor and not observacion.precio_invalido


@pytest.mark.parametrize(("texto", "valor"), _CEROS)
def test_dec_304_ceros_finales_pasan_cargar_por_json_lines(texto, valor):
    repo = RepositorioMemoria()
    oferta = _con_montos(texto)
    ficha = _ficha(texto, productUrl="https://example.com/dp/t30")
    contenido = _jsonl(*({"recordType": "observation", **r} for r in (oferta, ficha)))
    reporte = _cargar(repo, "ofertas.jsonl", contenido)
    assert (reporte.cargados, reporte.rechazados) == (2, 0)
    assert reporte.a_json()["rejectedByReason"] == {}
    leida = _leida(repo, oferta)
    montos = (leida.price.current, leida.price.was, leida.shipping.to_me_cost, leida.msrp.value)
    assert montos == (valor,) * 4
    assert all(str(m) == str(valor) for m in montos)  # dos decimales, como numeric(12,2)
    assert _leida(repo, ficha).amazon_listing.buy_box_price == valor
    assert len(reporte.evaluaciones) == 1  # la oferta se evalúa; la ficha no (DEC-203)


@pytest.mark.parametrize(("texto", "valor"), _CEROS)
def test_dec_304_ceros_finales_pasan_cargar_por_csv(texto, valor):
    repo = RepositorioMemoria()
    observaciones = (
        "retailerCode,productUrl,title,category,price.current,price.was,shipping.toMeCost,"
        "seller,availability.state,purchaseMode,extractedAt,blocked,amazonListing.buyBoxPrice\n"
        f"{TIENDA_PRUEBA},https://example.com/p/t30,Taladro de prueba,tools,{texto},{texto},"
        f"{texto},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,\n"
        f"{TIENDA_PRUEBA},https://example.com/dp/t30,Taladro de prueba,tools,50.00,,,"
        f"comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,{texto}\n"
    )
    reporte = _cargar(repo, "observation__t30.csv", observaciones.encode())
    assert (reporte.cargados, reporte.rechazados) == (2, 0)
    comparables = (
        "brand,model,condition,askingPrice,currency,city,date,sold\n"
        f"M,X,new,{texto},USD,tijuana,2026-11-10,false\n"
    )
    capturas = _cargar(RepositorioMemoria(), "local_comparable__t30.csv", comparables.encode())
    assert (capturas.cargados, capturas.rechazados) == (1, 0)


@pytest.mark.parametrize(("texto", "esperado"), [*_CEROS, ("-0.000", "0.00"), ("7", "7.00")])
def test_dec_304_el_repositorio_quita_los_ceros_finales_sin_redondear(texto, esperado):
    valor = _numeric(D(texto), tablas.MONTO, "local_comparable.asking_price")
    assert str(valor) == str(esperado)


@pytest.mark.parametrize("texto", ["1.231", "10.0001", "0.005"])
def test_dec_304_un_decimal_de_mas_que_no_es_cero_sigue_sin_redondearse(texto):
    with pytest.raises(ValueError, match="no redondea") as error:
        _numeric(D(texto), tablas.MONTO, "local_comparable.asking_price")
    assert texto not in str(error.value)


# =========================================================================================
# DEC-304: costo de compra que no cabe en numeric(12,2)
# =========================================================================================


def test_tope_monto_es_el_de_las_columnas_de_monto():
    assert (tablas.MONTO.precision, tablas.MONTO.scale) == (12, 2)
    assert TOPE_MONTO == D("9999999999.99")
    assert cabe_en_monto(TOPE_MONTO) and cabe_en_monto(-TOPE_MONTO)
    assert not cabe_en_monto(TOPE_MONTO + D("0.01"))
    with pytest.raises(TypeError):
        cabe_en_monto(1.0)  # type: ignore[arg-type]


def _desborde(**cambios: Any) -> dict[str, Any]:
    return _observacion(
        price={"current": "9999999999.99", "currency": "USD"},
        taxLocation="chula_vista",
        productUrl="https://example.com/p/desborde",
        **cambios,
    )


def test_dec_304_el_costo_de_compra_del_renglon_no_cabe():
    """La premisa: el precio cabe en su columna, pero precio + impuesto no."""
    observacion = leer_observacion(_desborde())
    assert cabe_en_monto(observacion.price.current)
    assert not cabe_en_monto(costo_compra(observacion, CONTENIDO).total)


def _afirmar_desborde(repo, reporte, renglon: int, cargados: int) -> None:
    assert (reporte.cargados, reporte.rechazados) == (cargados, 1)
    salida = reporte.a_json()
    assert salida["rejections"] == [
        {"line": renglon, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]
    assert salida["rejectedByReason"] == {PRECIO_INVALIDO: 1}
    assert "9999999999" not in json.dumps(salida)  # el motivo no lleva el valor (R-20)
    # La carga quedó terminada con su reporte (TAB-02) y la observación no se guardó.
    guardada = repo.leer_carga(reporte.id_carga)
    assert guardada is not None and guardada.reporte is not None
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 1}
    assert repo.buscar_publicacion(TIENDA_PRUEBA, "https://example.com/p/desborde", None) is None


def test_dec_304_desborde_da_rechazo_controlado_y_la_carga_deja_su_reporte():
    repo = RepositorioMemoria()
    renglones = [_observacion(), _desborde(), _observacion(productUrl="https://example.com/p/3")]
    contenido = _jsonl(*({"recordType": "observation", **r} for r in renglones))
    reporte = _cargar(repo, "ofertas.jsonl", contenido)  # no levanta ValueError
    _afirmar_desborde(repo, reporte, 2, 2)
    assert len(reporte.evaluaciones) == 2  # las otras dos se evalúan


def test_dec_304_desborde_por_csv():
    repo = RepositorioMemoria()
    texto = (
        "retailerCode,productUrl,title,category,price.current,seller,availability.state,"
        "purchaseMode,extractedAt,blocked,taxLocation\n"
        f"{TIENDA_PRUEBA},https://example.com/p/desborde,Taladro de prueba,tools,9999999999.99,"
        "comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,chula_vista\n"
    )
    reporte = _cargar(repo, "observation__t30.csv", texto.encode())
    _afirmar_desborde(repo, reporte, 2, 0)


def test_dec_304_una_ficha_de_amazon_no_pasa_por_el_tope():
    """Una ficha no se evalúa como oferta (DEC-203): su precio cabe en su columna y se guarda."""
    repo = RepositorioMemoria()
    ficha = _ficha("119.00", price={"current": "9999999999.99", "currency": "USD"})
    reporte = _cargar(repo, "fichas.jsonl", _jsonl({"recordType": "observation", **ficha}))
    assert (reporte.cargados, reporte.rechazados) == (1, 0)


# =========================================================================================
# DEC-303: códigos del reporte
# =========================================================================================

_LARGO = "a" * 65
_NO_VALIDOS = ["Zona X", "zona x", "ZONA_X", "zona__x", "-zona", "zona_", _LARGO]


def test_dec_303_taxlocation_valido_aparece_en_el_aviso():
    repo = RepositorioMemoria()
    renglones = [_observacion(taxLocation="zona_x"), _observacion(taxLocation="a" * 64)]
    renglones[1]["productUrl"] = "https://example.com/p/2"
    reporte = _cargar(
        repo, "o.jsonl", _jsonl(*({"recordType": "observation", **r} for r in renglones))
    )
    assert reporte.a_json()["unknownTaxLocations"] == [
        {"line": 1, "taxLocation": "zona_x"},
        {"line": 2, "taxLocation": "a" * 64},
    ]


@pytest.mark.parametrize("codigo", _NO_VALIDOS)
def test_dec_303_taxlocation_no_valido_avisa_sin_el_codigo(codigo):
    repo = RepositorioMemoria()
    renglon = {"recordType": "observation", **_observacion(taxLocation=codigo)}
    reporte = _cargar(repo, "o.jsonl", _jsonl(renglon))
    assert reporte.cargados == 1
    salida = reporte.a_json()
    assert salida["unknownTaxLocations"] == [{"line": 1, "taxLocation": None}]
    assert codigo not in json.dumps(salida, ensure_ascii=False)


@pytest.mark.parametrize("codigo", _NO_VALIDOS)
def test_dec_303_ciudad_no_valida_no_entra_en_cities_to_register(codigo):
    repo = RepositorioMemoria()
    comparables = (
        "brand,model,condition,askingPrice,currency,city,date,sold\n"
        "M,X,new,10.00,USD,lima,2026-11-10,false\n"
        f"M,X,new,10.00,USD,{codigo},2026-11-10,false\n"
    )
    reporte = _cargar(repo, "local_comparable__t30.csv", comparables.encode())
    salida = reporte.a_json()
    # El renglón sigue en el reporte con su motivo; solo el código válido se pide dar de alta.
    assert [(r["line"], r["reason"]) for r in salida["rejections"]] == [
        (2, CIUDAD_NO_CONFIGURADA),
        (3, CIUDAD_NO_CONFIGURADA),
    ]
    assert salida["citiesToRegister"] == ["lima"]
    assert codigo not in json.dumps(salida, ensure_ascii=False)


@pytest.mark.parametrize("codigo", ["Ciudad X", "CIUDAD_X", _LARGO])
def test_dec_303_ciudad_de_un_particular_no_valida(codigo):
    repo = RepositorioMemoria()
    renglon = t08b._obs({**t08b._b18(), "pickupLocation": codigo})
    reporte = _cargar(repo, "o.jsonl", t08b._jsonl(renglon))
    salida = reporte.a_json()
    assert [(r["line"], r["reason"]) for r in salida["rejections"]] == [(1, CIUDAD_NO_CONFIGURADA)]
    assert salida["citiesToRegister"] == []


# =========================================================================================
# Integración contra PostgreSQL (DEC-233)
# =========================================================================================


@pytest.mark.integracion
def test_dec_303_y_304_contra_postgres(repo_postgres):  # noqa: F811
    """Ceros finales, desborde y códigos del reporte contra PostgreSQL: el mismo reporte y los
    montos leídos como ``numeric(12,2)``."""
    oferta = _con_montos("1.230")
    renglones = [
        oferta,
        _ficha("10.000", productUrl="https://example.com/dp/t30"),
        _desborde(),
        _observacion(taxLocation="Zona X", productUrl="https://example.com/p/4"),
        _observacion(taxLocation="zona_x", productUrl="https://example.com/p/5"),
    ]
    contenido = _jsonl(*({"recordType": "observation", **r} for r in renglones))
    reporte = _cargar(repo_postgres, "ofertas.jsonl", contenido)
    salida = reporte.a_json()
    assert (reporte.cargados, reporte.rechazados) == (4, 1)
    assert salida["rejections"] == [
        {"line": 3, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]
    assert salida["unknownTaxLocations"] == [
        {"line": 4, "taxLocation": None},
        {"line": 5, "taxLocation": "zona_x"},
    ]
    assert repo_postgres.leer_carga(reporte.id_carga).reporte.rechazados_por_motivo == {
        PRECIO_INVALIDO: 1
    }
    leida = _leida(repo_postgres, oferta)
    assert str(leida.price.current) == "1.23" and str(leida.shipping.to_me_cost) == "1.23"
    assert len(reporte.evaluaciones) == 3
