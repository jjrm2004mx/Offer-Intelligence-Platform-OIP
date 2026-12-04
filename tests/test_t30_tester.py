"""Pruebas del tester de T30: montos y códigos del reporte de carga (DEC-303, DEC-304).

Escritas desde tasks.md (T30), DEC-303, DEC-304, design.md (CTR-02, CTR-05, CMP-20) y el REQ
(§3.2.6 punto 1: "un registro inválido no detiene la carga"; R-20: el reporte sin contenido de
los renglones), sin partir de las pruebas del developer. T30 no tiene escenarios propios; B34
(a), (b) y (c) siguen en ``test_t08b_tester.py``.

Bordes que cubre: ceros finales (``0.000``, ``-0.000``, ``0.010``, muchos ceros), JSON Lines
y CSV con el mismo valor guardado; el costo de compra justo en el tope y un centavo arriba,
con el desborde provocado por el impuesto, por el envío y por la recogida de un particular;
y los códigos de DEC-303 con ``_`` y ``-`` en los bordes, unicode, mayúsculas y 64 contra 65
caracteres.

Fixtures sintéticos (example.com), sin red; el instante es explícito y los ids deterministas.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

import pytest

import test_t08b_cargador as t08b
from config_tienda_prueba import TIENDA_PRUEBA
from oip.catalogos import TipoRegistro
from oip.dinero import TOPE_MONTO
from oip.entradas.cargador import cargar, clave_idempotencia
from oip.entradas.contrato import leer_observacion
from oip.evaluacion.canales import costo_compra
from oip.persistencia.repositorios import RepositorioMemoria
from test_t28_entradas_y_cadena import (
    CONFIG,
    CONFIG_EN,
    CONTENIDO,
    INSTANTE,
    Ids,
    _cli,
    _ficha,
    _jsonl,
    _observacion,
    _yaml,
)

D = Decimal
PRECIO_INVALIDO = "PRECIO INVÁLIDO"
CIUDAD_NO_CONFIGURADA = "CIUDAD NO CONFIGURADA"

#: Con ``chula_vista`` (8.75 % en la configuración de prueba) y envío por defecto 0.00: el
#: mayor precio cuyo costo de compra cabe en ``numeric(12,2)`` (precio + impuesto = tope) y
#: el siguiente centavo, que ya no cabe.
_PRECIO_JUSTO = "9195402298.84"
_PRECIO_DE_MAS = "9195402298.85"

_ENCABEZADO_CSV = (
    "retailerCode,productUrl,title,category,price.current,shipping.toMeCost,seller,"
    "availability.state,purchaseMode,extractedAt,blocked,taxLocation\n"
)


def _repo_y_cargar(nombre: str, contenido: bytes, repo: RepositorioMemoria | None = None):
    repo = repo or RepositorioMemoria()
    version, _ = repo.guardar_version_configuracion(CONFIG, cargada_en=CONFIG_EN)
    reporte = cargar(nombre, contenido, repo, version, INSTANTE, nuevo_id=Ids())
    return repo, reporte


def _renglones(*datos: dict[str, Any]) -> bytes:
    return _jsonl(*({"recordType": "observation", **d} for d in datos))


def _csv(*filas: tuple[str, str, str, str]) -> bytes:
    """Renglones CSV de observación: (url, precio, envío, taxLocation)."""
    cuerpo = "".join(
        f"{TIENDA_PRUEBA},https://example.com/p/{url},Producto sintetico,tools,{precio},"
        f"{envio},comercio,in_stock_confirmed,envio,2026-11-18T08:00:00-08:00,false,{ubic}\n"
        for url, precio, envio, ubic in filas
    )
    return (_ENCABEZADO_CSV + cuerpo).encode()


def _leida(repo, datos: dict[str, Any]):
    id_ = repo.observacion_por_clave(clave_idempotencia(leer_observacion(datos)))
    assert id_ is not None
    return repo.leer_observacion(id_).observacion


# =========================================================================================
# DEC-304: ceros finales (validar y cargar leen igual)
# =========================================================================================

_CEROS = [
    ("1.230", "1.23"),
    ("10.000", "10.00"),
    ("0.010", "0.01"),
    ("1.2300000000", "1.23"),
]


@pytest.mark.parametrize(("texto", "esperado"), _CEROS)
def test_t30_ceros_finales_json_lines_y_csv_guardan_el_mismo_valor(texto, esperado):
    """El valor guardado es el mismo por JSON Lines que por CSV, con 2 decimales exactos."""
    oferta = _observacion(
        price={"current": texto, "currency": "USD"},
        shipping={"toMeCost": texto},
        productUrl="https://example.com/p/ceros",
    )
    repo_j, rep_j = _repo_y_cargar("o.jsonl", _renglones(oferta))
    repo_c, rep_c = _repo_y_cargar("observation__t30.csv", _csv(("ceros", texto, texto, "")))
    for repo, reporte in ((repo_j, rep_j), (repo_c, rep_c)):
        assert (reporte.cargados, reporte.rechazados) == (1, 0)
        leida = _leida(repo, oferta)
        assert str(leida.price.current) == esperado
        assert str(leida.shipping.to_me_cost) == esperado
        assert len(reporte.evaluaciones) == 1


@pytest.mark.parametrize(("texto", "esperado"), _CEROS)
def test_t30_ceros_finales_en_la_ficha_y_en_el_comparable(texto, esperado):
    ficha = _ficha(texto, productUrl="https://example.com/dp/ceros")
    repo, reporte = _repo_y_cargar("f.jsonl", _renglones(ficha))
    assert (reporte.cargados, reporte.rechazados) == (1, 0)
    assert str(_leida(repo, ficha).amazon_listing.buy_box_price) == esperado

    comparables = (
        "brand,model,condition,askingPrice,currency,city,date,sold\n"
        f"M,X,new,{texto},USD,tijuana,2026-11-10,false\n"
    ).encode()
    repo, reporte = _repo_y_cargar("local_comparable__t30.csv", comparables)
    assert (reporte.cargados, reporte.rechazados) == (1, 0)
    (guardada,) = repo.capturas(TipoRegistro.LOCAL_COMPARABLE, instante=INSTANTE)
    assert str(guardada.captura.asking_price) == esperado


@pytest.mark.parametrize("texto", ["0.000", "-0.000", "-1.230"])
def test_t30_precio_cero_o_negativo_con_ceros_sigue_siendo_precio_invalido(texto):
    """``0.000`` vale 0: "precio > 0" (REQ §3.2 paso 1) lo rechaza en los dos formatos, sin
    excepción."""
    oferta = _observacion(price={"current": texto, "currency": "USD"})
    for nombre, contenido in (
        ("o.jsonl", _renglones(oferta)),
        ("observation__t30.csv", _csv(("cero", texto, "", ""))),
    ):
        _, reporte = _repo_y_cargar(nombre, contenido)
        assert (reporte.cargados, reporte.rechazados) == (0, 1)
        assert reporte.a_json()["rejectedByReason"] == {PRECIO_INVALIDO: 1}


def test_t30_envio_menos_cero_con_ceros_se_guarda_como_cero():
    oferta = _observacion(shipping={"toMeCost": "-0.000"})
    repo, reporte = _repo_y_cargar("o.jsonl", _renglones(oferta))
    assert reporte.cargados == 1
    assert str(_leida(repo, oferta).shipping.to_me_cost) == "0.00"


@pytest.mark.parametrize("texto", ["1.231", "10.0001"])
def test_t30_un_decimal_de_mas_no_cero_se_rechaza_sin_tumbar_la_carga(texto):
    """DEC-207: no se redondea; el renglón se rechaza y la carga sigue (REQ §3.2.6)."""
    renglones = [
        _observacion(price={"current": texto, "currency": "USD"}),
        _observacion(productUrl="https://example.com/p/sigue"),
    ]
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(*renglones))
    assert (reporte.cargados, reporte.rechazados) == (1, 1)
    assert reporte.a_json()["rejections"][0]["line"] == 1


# =========================================================================================
# DEC-304: costo de compra que no cabe en numeric(12,2)
# =========================================================================================


def _oferta_tope(precio: str, envio: str | None = None, url: str = "tope") -> dict[str, Any]:
    datos = _observacion(
        price={"current": precio, "currency": "USD"},
        taxLocation="chula_vista",
        productUrl=f"https://example.com/p/{url}",
    )
    if envio is not None:
        datos["shipping"] = {"toMeCost": envio}
    return datos


def test_t30_premisa_del_borde_del_tope():
    """Los datos de borde: justo en el tope y un centavo arriba (impuesto 8.75 %)."""
    justo = costo_compra(leer_observacion(_oferta_tope(_PRECIO_JUSTO)), CONTENIDO)
    de_mas = costo_compra(leer_observacion(_oferta_tope(_PRECIO_DE_MAS)), CONTENIDO)
    assert justo.total == TOPE_MONTO == D("9999999999.99")
    assert de_mas.total == D("10000000000.00")


@pytest.mark.parametrize("formato", ["jsonl", "csv"])
def test_t30_costo_justo_en_el_tope_se_carga_y_un_centavo_arriba_se_rechaza(formato):
    if formato == "jsonl":
        contenido = _renglones(
            _oferta_tope(_PRECIO_JUSTO, url="justo"), _oferta_tope(_PRECIO_DE_MAS, url="mas")
        )
        nombre = "o.jsonl"
    else:
        contenido = _csv(
            ("justo", _PRECIO_JUSTO, "", "chula_vista"),
            ("mas", _PRECIO_DE_MAS, "", "chula_vista"),
        )
        nombre = "observation__t30.csv"
    linea = 2 if formato == "jsonl" else 3
    repo, reporte = _repo_y_cargar(nombre, contenido)
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"]) == (1, 1)
    assert salida["rejections"] == [
        {"line": linea, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]
    assert len(reporte.evaluaciones) == 1
    assert repo.buscar_publicacion(TIENDA_PRUEBA, "https://example.com/p/mas", None) is None


def test_t30_el_envio_provoca_el_desborde():
    """Precio + impuesto = tope; un centavo de envío (escrito ``0.010``) ya no cabe."""
    renglones = [
        _oferta_tope(_PRECIO_JUSTO, "0.00", "a"),
        _oferta_tope(_PRECIO_JUSTO, "0.010", "b"),
    ]
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(*renglones))
    assert reporte.a_json()["rejections"] == [
        {"line": 2, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]
    _, reporte = _repo_y_cargar(
        "observation__t30.csv",
        _csv(
            ("a", _PRECIO_JUSTO, "0.00", "chula_vista"), ("b", _PRECIO_JUSTO, "0.01", "chula_vista")
        ),
    )
    assert [(r["line"], r["reason"]) for r in reporte.a_json()["rejections"]] == [
        (3, PRECIO_INVALIDO)
    ]


@pytest.mark.parametrize(("precio", "cabe"), [("9999999990.49", True), ("9999999990.50", False)])
def test_t30_la_recogida_de_un_particular_provoca_el_desborde(precio, cabe):
    """Particular exento (S-14) en ``san_diego``: recogida $9.50 (B18); precio + 9.50."""
    datos = t08b._b18()
    datos["price"] = {**datos["price"], "current": precio}
    _, reporte = _repo_y_cargar("o.jsonl", t08b._jsonl(t08b._obs(datos)))
    if cabe:
        assert (reporte.cargados, reporte.rechazados) == (1, 0)
    else:
        assert reporte.a_json()["rejections"] == [
            {"line": 1, "recordType": "observation", "reason": PRECIO_INVALIDO}
        ]


def test_t30_desborde_deja_registro_de_rechazo_reporte_y_no_filtra_el_valor(caplog):
    """El renglón deja su rechazo (TAB-02) y la carga su reporte; ni el reporte, ni lo
    guardado, ni los logs llevan el monto (R-20)."""
    caplog.set_level(logging.DEBUG)
    renglones = [
        _oferta_tope("9999999999.99", url="d1"),
        _observacion(productUrl="https://example.com/p/ok"),
        _oferta_tope("9999999999.99", url="d1"),  # el mismo renglón: no es duplicado
    ]
    repo, reporte = _repo_y_cargar("o.jsonl", _renglones(*renglones))
    salida = reporte.a_json()
    assert (salida["loaded"], salida["rejected"], salida["duplicates"]) == (1, 2, 0)
    assert [r["line"] for r in salida["rejections"]] == [1, 3]
    guardada = repo.leer_carga(reporte.id_carga)
    assert guardada.reporte.rechazados_por_motivo == {PRECIO_INVALIDO: 2}
    assert [(r.renglon, r.motivo) for r in guardada.rechazos] == [
        (1, PRECIO_INVALIDO),
        (3, PRECIO_INVALIDO),
    ]
    texto = json.dumps(salida) + repr(guardada) + caplog.text
    assert "9999999999" not in texto


def test_t30_desborde_por_la_cli_imprime_el_reporte(tmp_path):
    repo = RepositorioMemoria()
    assert (
        _cli(["config", "cargar", _yaml(tmp_path), "--instante", "2026-11-01T00:00:00Z"], repo)[0]
        == 0
    )
    archivo = tmp_path / "observation__t30.csv"
    archivo.write_bytes(_csv(("d", "9999999999.99", "", "chula_vista"), ("ok", "40.00", "", "")))
    codigo, salida, errores = _cli(
        ["cargar", str(archivo), "--instante", "2026-11-18T10:00:00-08:00"], repo
    )
    assert (codigo, errores) == (0, "")
    reporte = json.loads(salida)
    assert (reporte["loaded"], reporte["rejected"]) == (1, 1)
    assert reporte["rejections"] == [
        {"line": 2, "recordType": "observation", "reason": PRECIO_INVALIDO}
    ]


def test_t30_ficha_de_amazon_en_el_tope_se_guarda():
    """DEC-203: la ficha no se evalúa como oferta; precio y botón en el tope caben."""
    ficha = _ficha(
        "9999999999.99",
        price={"current": "9999999999.99", "currency": "USD"},
        taxLocation="chula_vista",
    )
    repo, reporte = _repo_y_cargar("f.jsonl", _renglones(ficha))
    assert (reporte.cargados, reporte.rechazados) == (1, 0)
    assert _leida(repo, ficha).amazon_listing.buy_box_price == TOPE_MONTO


# =========================================================================================
# DEC-303: solo códigos válidos en el reporte
# =========================================================================================

_VALIDOS = ["a" * 64, "a-b_c", "123", "1-2-3", "z9"]
_NO_VALIDOS = [
    "a" * 65,
    "Zona",
    "ZONA_X",
    "zona x",
    "zona\tx",
    "a--b",
    "a_-b",
    "_a",
    "a-",
    "-a",
    "zoná",  # acento
    "ｚｏｎａ",  # letras de ancho completo
    "аб",  # cirílico
    "K",  # signo Kelvin
    "zona.x",
    "zona/x",
    "<b>x</b>",
]


@pytest.mark.parametrize("codigo", _VALIDOS)
def test_t30_taxlocation_valido_va_en_el_aviso(codigo):
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(_observacion(taxLocation=codigo)))
    assert reporte.a_json()["unknownTaxLocations"] == [{"line": 1, "taxLocation": codigo}]


@pytest.mark.parametrize("codigo", _NO_VALIDOS)
def test_t30_taxlocation_no_valido_avisa_el_renglon_sin_el_codigo(codigo, caplog):
    caplog.set_level(logging.DEBUG)
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(_observacion(taxLocation=codigo)))
    salida = reporte.a_json()
    assert reporte.cargados == 1
    assert salida["unknownTaxLocations"] == [{"line": 1, "taxLocation": None}]
    for texto in (json.dumps(salida, ensure_ascii=False), json.dumps(salida), caplog.text):
        assert codigo not in texto


def test_t30_avisos_en_el_orden_del_archivo_con_y_sin_codigo():
    codigos = ["zona_a", "Zona B", "chula_vista", "a" * 65, "zona_c"]
    renglones = [
        _observacion(taxLocation=c, productUrl=f"https://example.com/p/{i}")
        for i, c in enumerate(codigos)
    ]
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(*renglones))
    assert reporte.a_json()["unknownTaxLocations"] == [
        {"line": 1, "taxLocation": "zona_a"},
        {"line": 2, "taxLocation": None},
        {"line": 4, "taxLocation": None},
        {"line": 5, "taxLocation": "zona_c"},
    ]


def test_t30_espacios_de_los_bordes_los_quita_el_contrato():
    """El contrato quita los espacios del inicio y del final (como DEC-275): lo que queda es
    un código válido y se avisa; los espacios de en medio no (arriba)."""
    _, reporte = _repo_y_cargar("o.jsonl", _renglones(_observacion(taxLocation="  zona_x\t")))
    assert reporte.a_json()["unknownTaxLocations"] == [{"line": 1, "taxLocation": "zona_x"}]


@pytest.mark.parametrize("codigo", _VALIDOS)
def test_t30_ciudad_valida_entra_en_cities_to_register(codigo):
    comparables = (
        "brand,model,condition,askingPrice,currency,city,date,sold\n"
        f"M,X,new,10.00,USD,{codigo},2026-11-10,false\n"
    ).encode()
    _, reporte = _repo_y_cargar("local_comparable__t30.csv", comparables)
    assert reporte.a_json()["citiesToRegister"] == [codigo]

    datos = {**t08b._b18(), "pickupLocation": codigo}
    _, reporte = _repo_y_cargar("o.jsonl", t08b._jsonl(t08b._obs(datos)))
    assert reporte.a_json()["citiesToRegister"] == [codigo]


@pytest.mark.parametrize("codigo", [c for c in _NO_VALIDOS if "\t" not in c])
def test_t30_ciudad_no_valida_no_entra_y_su_renglon_sigue_rechazado(codigo, caplog):
    caplog.set_level(logging.DEBUG)
    comparables = (
        "brand,model,condition,askingPrice,currency,city,date,sold\n"
        f"M,X,new,10.00,USD,{codigo},2026-11-10,false\n"
    ).encode()
    _, rep_csv = _repo_y_cargar("local_comparable__t30.csv", comparables)
    datos = {**t08b._b18(), "pickupLocation": codigo}
    _, rep_part = _repo_y_cargar("o.jsonl", t08b._jsonl(t08b._obs(datos)))
    for reporte, linea in ((rep_csv, 2), (rep_part, 1)):
        salida = reporte.a_json()
        assert [(r["line"], r["reason"]) for r in salida["rejections"]] == [
            (linea, CIUDAD_NO_CONFIGURADA)
        ]
        assert salida["citiesToRegister"] == []
        assert codigo not in json.dumps(salida, ensure_ascii=False)
    assert codigo not in caplog.text


def test_t30_cities_to_register_sin_repetidos_y_solo_validas():
    comparables = (
        b"brand,model,condition,askingPrice,currency,city,date,sold\n"
        b"M,X,new,10.00,USD,lima,2026-11-10,false\n"
        b"M,X,new,10.00,USD,Lima,2026-11-10,false\n"
        b"M,X,new,10.00,USD,lima,2026-11-10,false\n"
        b"M,X,new,10.00,USD,bogota,2026-11-10,false\n"
    )
    _, reporte = _repo_y_cargar("local_comparable__t30.csv", comparables)
    salida = reporte.a_json()
    assert salida["rejected"] == 4
    assert salida["citiesToRegister"] == ["bogota", "lima"]
